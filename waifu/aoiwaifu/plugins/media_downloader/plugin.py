"""Interactive, size-bounded media downloads through yt-dlp."""
from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.errors import BadRequest
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    reply_media_panel,
    reply_panel,
    rich_card,
)
from fiona_shared.replies import fetch_replied_message

logger = logging.getLogger(__name__)

_MAX_URL_CHARS = 2048
# Leave a safety margin below the cloud Bot API's per-file upload ceiling.
_MAX_FILE_BYTES = 45 * 1024 * 1024
_MAX_DOWNLOAD_SECONDS = 180
_MAX_INSPECTION_SECONDS = 45
_URL_VALIDATION_TIMEOUT_SECONDS = 8
_SOCKET_TIMEOUT_SECONDS = 12
_RATE_LIMIT_SECONDS = 30
_WIZARD_TTL_SECONDS = 10 * 60
_MAX_CONCURRENT_DOWNLOADS = 2
_SUPPORTED_EXTENSIONS = frozenset(
    {
        ".3g2", ".3gp", ".aac", ".aiff", ".asf", ".avif", ".avi", ".bmp", ".flac", ".flv",
        ".gif", ".heic", ".jpeg", ".jpg", ".m2ts", ".m4a", ".m4v", ".mka", ".mkv",
        ".mov", ".mp2", ".mp3", ".mp4", ".mpeg", ".mpg", ".mxf", ".oga", ".ogg",
        ".opus", ".png", ".tif", ".tiff", ".ts", ".wav", ".webm", ".webp", ".wma", ".wmv",
    }
)
_IMAGE_EXTENSIONS = frozenset({".avif", ".gif", ".heic", ".jpeg", ".jpg", ".png", ".webp"})
_VIDEO_QUALITIES = ("best", "2160", "1440", "1080", "720", "480", "360", "240", "144")
_VIDEO_CONTAINERS = ("original", "mp4", "mkv", "webm")
_AUDIO_CONTAINERS = ("original", "mp3", "m4a", "opus")
_ALL_CONTAINERS = tuple(dict.fromkeys((*_VIDEO_CONTAINERS, *_AUDIO_CONTAINERS)))
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TRAILING_URL_PUNCTUATION = ".,;:!?)]}"
_RATE_LIMITED: TTLCache[tuple[int, int], bool] = TTLCache(maxsize=8192, ttl=_RATE_LIMIT_SECONDS)
_SETTINGS_CACHE: TTLCache[str, dict] = TTLCache(maxsize=8192, ttl=60)
_WIZARDS: TTLCache[str, dict] = TTLCache(maxsize=2048, ttl=_WIZARD_TTL_SECONDS)
_WIZARD_BY_KEY: TTLCache[tuple[int, int], str] = TTLCache(maxsize=2048, ttl=_WIZARD_TTL_SECONDS)
_BUSY: set[tuple[int, int]] = set()
_ACTIVE_BY_KEY: dict[tuple[int, int], asyncio.Task] = {}
_ACTIVE_HANDLERS: set[asyncio.Task] = set()
_ACTIVE_CANCEL_EVENTS: set[threading.Event] = set()
_BACKGROUND_WORKERS: set[asyncio.Task] = set()
_BACKGROUND_INSPECTIONS: set[asyncio.Task] = set()
_SHUTTING_DOWN = False
_DOWNLOAD_SEMAPHORE: asyncio.Semaphore | None = None
_SETTINGS_COLLECTION = None
_DEFAULT_SETTINGS = {
    "auto_links": False,
    "media_type": "video",
    "quality": "best",
    "container": "original",
    "include_metadata": True,
}


_SMALL_CAPS = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ" * 2,
)


def _downloader_card(title: str, body: str, emoji: str = "✨") -> str:
    """Style only downloader headings; preserve user-provided content verbatim."""
    return rich_card(title.translate(_SMALL_CAPS), body, emoji)


class MediaDownloadError(ValueError):
    """A safe, user-facing download rejection or unsupported-media error."""


def _extract_url(text: str | None) -> str | None:
    """Return the first plain HTTP(S) URL, trimming sentence punctuation."""
    if not text:
        return None
    match = _URL_RE.search(str(text)[: _MAX_URL_CHARS + 1])
    if not match or len(match.group(0)) > _MAX_URL_CHARS:
        return None
    url = match.group(0).rstrip(_TRAILING_URL_PUNCTUATION)
    return url if len(url) <= _MAX_URL_CHARS else None


def _hidden_link(message) -> str | None:
    """Resolve a Telegram text-link entity when the visible text hides its URL."""
    for entity_group in (
        getattr(message, "entities", None),
        getattr(message, "caption_entities", None),
    ):
        for entity in entity_group or ():
            entity_type = getattr(entity, "type", None)
            entity_type = getattr(entity_type, "value", entity_type)
            if str(entity_type).casefold() in {"text_link", "messageentitytype.text_link"}:
                link = getattr(entity, "url", None)
                if link and len(str(link)) <= _MAX_URL_CHARS:
                    return str(link)
    return None


def _request_from_message(message: Message, replied=None) -> tuple[str | None, str]:
    """Read a URL and optional media-type word from command/reply content."""
    command = list(getattr(message, "command", None) or ())
    command_args = command[1:] if command else []
    source = " ".join(str(part) for part in command_args).strip()
    if replied is None:
        replied = getattr(message, "reply_to_message", None)

    url = _extract_url(source)
    if url is None and replied is not None:
        replied_text = str(getattr(replied, "text", None) or getattr(replied, "caption", None) or "")
        source = f"{source} {replied_text}".strip()
        url = _extract_url(replied_text) or _hidden_link(replied)
    if url is None:
        url = _hidden_link(message)

    kind = "auto"
    words = [str(word).casefold().lstrip("-") for word in command_args]
    for word in words:
        if word in {"video", "audio", "image"}:
            kind = word
            break
        if word in {"mp3", "m4a", "opus"}:
            kind = "audio"
            break
    return url, kind


async def _request_from_update(client, message: Message) -> tuple[str | None, str]:
    """Fetch a replied-to message too when cbgram exposes only its message ID."""
    replied = await fetch_replied_message(client, message)
    return _request_from_message(message, replied)


def _validate_public_url(url: str) -> tuple[bool, str]:
    """Allow only public HTTP(S) hosts on the standard web ports.

    DNS is checked before handing the URL to an extractor, preventing common
    localhost/private-network SSRF inputs. yt-dlp follows public site redirects
    and platform-specific media hosts itself; do not treat this as a sandbox.
    """
    if not url or len(url) > _MAX_URL_CHARS:
        return False, "That link is empty or too long."
    try:
        parsed = urlsplit(url)
        scheme = parsed.scheme.casefold()
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False, "That link is malformed."

    if scheme not in {"http", "https"} or not hostname:
        return False, "Only public HTTP or HTTPS media links are supported."
    if parsed.username is not None or parsed.password is not None:
        return False, "Links with embedded usernames or passwords are not accepted."
    if port is not None and port != (443 if scheme == "https" else 80):
        return False, "Only standard HTTP and HTTPS ports are supported."

    host = hostname.rstrip(".").casefold()
    if not host or any(char.isspace() for char in host):
        return False, "That link is malformed."
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home")):
        return False, "Only public internet links are supported."

    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        if "." not in host:
            return False, "Only public internet links are supported."
        try:
            host.encode("idna")
            answers = socket.getaddrinfo(
                host,
                port or (443 if scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
            addresses = list(
                {
                    ipaddress.ip_address(item[4][0].split("%", 1)[0])
                    for item in answers
                }
            )
        except (OSError, UnicodeError, ValueError):
            return False, "I couldn't verify that link as a public internet address."

    if not addresses or any(not address.is_global for address in addresses):
        return False, "Only public internet links are supported."
    return True, ""


def _clean_title(value, limit: int = 120) -> str:
    title = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or "Downloaded media"))
    title = re.sub(r"\s+", " ", title).strip()
    return title[: max(1, int(limit))] or "Downloaded media"


def _safe_number(value) -> int | None:
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number >= 0 else None


def _thumbnail_from_info(info: dict) -> str | None:
    """Choose a validated public HTTPS thumbnail for the preview card."""
    candidates = []
    direct = info.get("thumbnail")
    if isinstance(direct, str):
        candidates.append(direct)

    ranked = []
    thumbnails = info.get("thumbnails")
    if isinstance(thumbnails, (list, tuple)):
        for item in thumbnails[:20]:
            if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                continue
            preference = _safe_number(item.get("preference")) or 0
            width = _safe_number(item.get("width")) or 0
            height = _safe_number(item.get("height")) or 0
            ranked.append((preference, width * height, item["url"]))
    ranked.sort(reverse=True)
    candidates.extend(url for _preference, _area, url in ranked)

    seen = set()
    checked = 0
    for thumbnail in candidates:
        if thumbnail in seen:
            continue
        seen.add(thumbnail)
        if not thumbnail or len(thumbnail) > _MAX_URL_CHARS:
            continue
        if any(
            char.isspace() or ord(char) < 32 or 0x7F <= ord(char) <= 0x9F
            for char in thumbnail
        ):
            continue
        try:
            parsed = urlsplit(thumbnail)
        except ValueError:
            continue
        if (
            parsed.scheme.casefold() != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            continue
        valid, _reason = _validate_public_url(thumbnail)
        checked += 1
        if valid:
            return thumbnail
        if checked >= 4:
            break
    return None


def _metadata_from_info(info: dict, url: str) -> dict:
    """Keep only bounded, display-safe metadata and available video heights."""
    formats = info.get("formats") or []
    heights = set()
    has_video = False
    has_audio = False
    for item in formats:
        if not isinstance(item, dict):
            continue
        video_codec = item.get("vcodec")
        audio_codec = item.get("acodec")
        if video_codec and str(video_codec).casefold() != "none":
            has_video = True
            height = _safe_number(item.get("height"))
            if height and height <= 16384:
                heights.add(height)
        if audio_codec and str(audio_codec).casefold() != "none":
            has_audio = True
    ext = str(info.get("ext") or "").casefold().lstrip(".")[:12]
    if has_video:
        media_kind = "video"
    elif has_audio:
        media_kind = "audio"
    elif f".{ext}" in {".3g2", ".3gp", ".asf", ".avi", ".flv", ".m2ts", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".mxf", ".ts", ".webm", ".wmv"}:
        media_kind = "video"
    elif f".{ext}" in {".aac", ".aiff", ".flac", ".m4a", ".mka", ".mp2", ".mp3", ".oga", ".ogg", ".opus", ".wav", ".wma"}:
        media_kind = "audio"
    elif f".{ext}" in _IMAGE_EXTENSIONS or f".{ext}" in {".bmp", ".tif", ".tiff"}:
        media_kind = "image"
    else:
        media_kind = "video"

    try:
        source_host = (urlsplit(str(info.get("webpage_url") or url)).hostname or "").casefold()
    except ValueError:
        source_host = ""
    width = _safe_number(info.get("width"))
    height = _safe_number(info.get("height"))
    duration = _safe_number(info.get("duration"))
    file_size = _safe_number(info.get("filesize") or info.get("filesize_approx"))
    views = _safe_number(info.get("view_count"))
    likes = _safe_number(info.get("like_count"))
    fps = _safe_number(info.get("fps"))
    upload_date = str(info.get("upload_date") or "")[:8]
    description = _clean_title(info.get("description"), 280) if info.get("description") else ""
    video_codec = _clean_title(info.get("vcodec"), 48) if info.get("vcodec") else ""
    audio_codec = _clean_title(info.get("acodec"), 48) if info.get("acodec") else ""
    language = _clean_title(info.get("language"), 32) if info.get("language") else ""
    return {
        "title": _clean_title(info.get("title") or info.get("id")),
        "uploader": _clean_title(
            info.get("uploader") or info.get("channel") or info.get("creator") or "",
            80,
        ) if (info.get("uploader") or info.get("channel") or info.get("creator")) else "",
        "duration": duration,
        "width": width,
        "height": height,
        "ext": ext or "unknown",
        "format": _clean_title(info.get("format") or ext or "Source format", 100),
        "filesize": file_size,
        "view_count": views,
        "like_count": likes,
        "fps": fps,
        "video_codec": video_codec,
        "audio_codec": audio_codec,
        "language": language,
        "format_id": _clean_title(info.get("format_id"), 32) if info.get("format_id") else "",
        "upload_date": upload_date,
        "description": description,
        "source_host": source_host[:120],
        "thumbnail": _thumbnail_from_info(info),
        "media_kind": media_kind,
        "available_heights": sorted(heights, reverse=True),
    }


def _inspect_media_sync(url: str) -> dict:
    """Ask yt-dlp for one public item's metadata without downloading its media."""
    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        raise MediaDownloadError("The media downloader is unavailable because yt-dlp is not installed.") from exc

    options = {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "noplaylist": True,
        "playlistend": 1,
        "skip_download": True,
        "cachedir": False,
        "socket_timeout": _SOCKET_TIMEOUT_SECONDS,
        "retries": 0,
        "fragment_retries": 0,
        "extractor_retries": 0,
        "writethumbnail": False,
        "writeinfojson": False,
        "writesubtitles": False,
        "writeautomaticsub": False,
    }
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=False)
    except Exception as exc:
        message = str(exc).casefold()
        if any(token in message for token in ("playlist", "album", "entries")):
            raise MediaDownloadError("Playlists and albums aren't downloaded; send one media link at a time.") from exc
        raise
    if not isinstance(info, dict):
        raise MediaDownloadError("The source didn't return a media item I can inspect.")
    if info.get("_type") in {"playlist", "multi_video"} or info.get("entries") is not None:
        raise MediaDownloadError("Playlists and albums aren't downloaded; send one media link at a time.")
    return _metadata_from_info(info, url)


def _format_selector(kind: str, quality: str) -> str:
    quality = str(quality or "best").casefold().removesuffix("p")
    if quality not in _VIDEO_QUALITIES:
        quality = "best"
    if kind == "audio":
        return "bestaudio/best"
    if kind == "image":
        return "best"
    if quality == "best":
        return "bestvideo+bestaudio/best"
    return f"bestvideo[height<={quality}]+bestaudio/best[height<={quality}]/best"


def _normalize_container(kind: str, container: str) -> str:
    container = str(container or "original").casefold().lstrip(".")
    if kind == "audio":
        return container if container in _AUDIO_CONTAINERS else "original"
    if kind == "video":
        return container if container in _VIDEO_CONTAINERS else "original"
    return "original"


def _download_options(
    directory: Path,
    kind: str,
    cancel_event: threading.Event,
    on_progress=None,
    quality: str = "best",
    container: str = "original",
) -> dict:
    """Return a per-request yt-dlp configuration with format and size guards."""
    kind = kind if kind in {"video", "audio", "image"} else "video"
    container = _normalize_container(kind, container)

    def progress_hook(progress: dict) -> None:
        if cancel_event.is_set():
            raise InterruptedError("Media download cancelled")
        downloaded = _safe_number(progress.get("downloaded_bytes")) or 0
        if downloaded > _MAX_FILE_BYTES:
            raise MediaDownloadError("This media is larger than the 45 MiB upload limit.")
        if on_progress is not None:
            on_progress(
                {
                    field: progress.get(field)
                    for field in (
                        "status",
                        "downloaded_bytes",
                        "total_bytes",
                        "total_bytes_estimate",
                        "speed",
                        "eta",
                    )
                }
            )

    postprocessors = []
    if kind == "audio" and container != "original":
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": container,
                "preferredquality": "192",
            }
        )
    elif kind == "video" and container != "original":
        postprocessors.append(
            {"key": "FFmpegVideoRemuxer", "preferedformat": container}
        )

    options = {
        "format": _format_selector(kind, quality),
        "outtmpl": os.fspath(directory / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "playlistend": 1,
        "max_filesize": _MAX_FILE_BYTES,
        "socket_timeout": _SOCKET_TIMEOUT_SECONDS,
        "retries": 1,
        "fragment_retries": 1,
        "extractor_retries": 1,
        "continuedl": False,
        "overwrites": True,
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "noprogress": True,
        "cachedir": False,
        "writethumbnail": False,
        "writeinfojson": False,
        "writesubtitles": False,
        "writeautomaticsub": False,
        "progress_hooks": [progress_hook],
    }
    if postprocessors:
        options["postprocessors"] = postprocessors
        if kind == "video":
            options["merge_output_format"] = container
    return options


def _aoi_youtube_id(url: str) -> str | None:
    """Extract only single-video IDs from exact YouTube hostnames."""
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").casefold().rstrip(".")
        parts = [part for part in parsed.path.split("/") if part]
        if host in {"youtu.be", "www.youtu.be"}:
            candidate = parts[0] if len(parts) == 1 else ""
        elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
            if parsed.path == "/watch":
                candidate = (parse_qs(parsed.query).get("v") or [""])[0]
            elif len(parts) == 2 and parts[0] in {"shorts", "live", "embed"}:
                candidate = parts[1]
            else:
                return None
        else:
            return None
        return candidate if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate) else None
    except ValueError:
        return None


class _NoAoiRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_aoi_response(url: str, params: dict | None):
    """Open without automatic redirects, proxies, or HTTP-client URL logging."""
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    request = Request(url, headers={"Accept-Encoding": "identity"})
    try:
        return build_opener(ProxyHandler({}), _NoAoiRedirect()).open(request, timeout=12)
    except HTTPError as exc:
        return exc


def _try_aoi_download(url: str, directory: Path, kind: str, cancel_event: threading.Event,
                      quality: str, container: str) -> Path | None:
    """Use the documented Aoi endpoint only when it can honor the selection.

    Never forward the Music API key to a media host. All redirects and returned
    URLs are checked, response bytes are bounded, and partial files are removed.
    """
    video_id = _aoi_youtube_id(url)
    key = os.getenv("MEDIA_API_KEY", "").strip()
    base = (os.getenv("MEDIA_API_URL") or os.getenv("MEDIA_API_BASE") or "https://www.aoinetwork.in").strip().rstrip("/")
    if not video_id or not key or quality != "best" or (kind, container) not in {("video", "mp4"), ("audio", "mp3")}:
        return None
    if not base.startswith("https://") or not _validate_public_url(base)[0]:
        return None
    target = directory / ("aoi-media.mp4" if kind == "video" else "aoi-media.mp3")
    partial = target.with_suffix(target.suffix + ".part")
    try:
        endpoint = f"{base}/api/{kind}/{video_id}"
        params = {"key": key, "redirect": "1"}
        for _ in range(4):
            if cancel_event.is_set():
                raise MediaDownloadError("Download cancelled.")
            parsed_endpoint = urlsplit(endpoint)
            if parsed_endpoint.scheme.casefold() != "https" or not _validate_public_url(endpoint)[0]:
                return None
            if parsed_endpoint.netloc.casefold() != urlsplit(base).netloc.casefold() and key in unquote(endpoint):
                return None
            with _open_aoi_response(endpoint, params) as response:
                params = None
                if response.status in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        return None
                    endpoint = urljoin(endpoint, location)
                    continue
                if response.status != 200:
                    return None
                content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
                if content_type == "application/json" or content_type.endswith("+json"):
                    content = response.read(65537)
                    if len(content) > 65536:
                        return None
                    payload = json.loads(content)
                    if not isinstance(payload, dict) or payload.get("ok") is False:
                        return None
                    endpoint = str(payload.get("stream_url") or payload.get("url") or "")
                    continue
                if not (content_type.startswith(("video/", "audio/")) or content_type == "application/octet-stream"):
                    return None
                written = 0
                with partial.open("wb") as output:
                    while True:
                        if cancel_event.is_set():
                            raise MediaDownloadError("Download cancelled.")
                        chunk = response.read(65536)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > _MAX_FILE_BYTES:
                            raise MediaDownloadError("This media is larger than the 45 MiB upload limit.")
                        output.write(chunk)
                if written:
                    os.replace(partial, target)
                    return target
                return None
    except MediaDownloadError:
        raise
    except Exception as exc:
        # Exceptions can include signed URLs or the API key; never log them.
        logger.info("Aoi downloader unavailable (%s); using yt-dlp", type(exc).__name__)
    finally:
        partial.unlink(missing_ok=True)
    return None


def _download_with_aoi_fallback_sync(url, directory, kind, cancel_event, on_progress, quality, container, title):
    media_path = _try_aoi_download(url, directory, kind, cancel_event, quality, container)
    if media_path is not None:
        return media_path, _clean_title(title)
    return _download_media_sync(url, directory, kind, cancel_event, on_progress, quality, container)


def _download_media_sync(
    url: str,
    directory: Path,
    kind: str,
    cancel_event: threading.Event,
    on_progress=None,
    quality: str = "best",
    container: str = "original",
) -> tuple[Path, str]:
    """Run yt-dlp off the event loop and return one verified media file."""
    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        raise MediaDownloadError("The media downloader is unavailable because yt-dlp is not installed.") from exc

    options = _download_options(directory, kind, cancel_event, on_progress, quality, container)
    with YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=True)
    if not isinstance(info, dict):
        raise MediaDownloadError("The source did not return a downloadable media item.")
    if info.get("_type") in {"playlist", "multi_video"} or info.get("entries") is not None:
        raise MediaDownloadError("Playlists and albums aren't downloaded; send one media link at a time.")
    candidates = [
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.casefold() in _SUPPORTED_EXTENSIONS
    ]
    if not candidates:
        raise MediaDownloadError("The link didn't produce a supported audio, video, or image file.")
    if len(candidates) != 1:
        raise MediaDownloadError("The link produced more than one file; send a link to a single media item.")

    media_path = candidates[0]
    try:
        size = media_path.stat().st_size
    except OSError as exc:
        raise MediaDownloadError("I couldn't read the downloaded media file.") from exc
    if size <= 0:
        raise MediaDownloadError("The source returned an empty file.")
    if size > _MAX_FILE_BYTES:
        raise MediaDownloadError("This media is larger than the 45 MiB upload limit.")
    return media_path, _clean_title(info.get("title") or info.get("id"))


def _format_duration(seconds) -> str | None:
    number = _safe_number(seconds)
    if number is None:
        return None
    hours, remainder = divmod(number, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _size_label(size) -> str | None:
    number = _safe_number(size)
    return f"{number / (1024 * 1024):.1f} MiB" if number is not None and number > 0 else None


def _metadata_card(metadata: dict, settings: dict) -> str:
    """Build a bounded, rich preview caption that also fits Telegram photos."""
    title_limit = 100
    fields = [f"<b>{html.escape(_clean_title(metadata.get('title'), title_limit))}</b>"]
    optional_fields = []

    if metadata.get("uploader"):
        fields.append(f"👤 {html.escape(_clean_title(metadata['uploader'], 52))}")
    duration = _format_duration(metadata.get("duration"))
    if duration:
        fields.append(f"⏱ <code>{duration}</code>")

    width = _safe_number(metadata.get("width"))
    height = _safe_number(metadata.get("height"))
    if width and height and width <= 16384 and height <= 16384:
        fields.append(f"📐 <code>{width}×{height}</code>")
    else:
        heights = [
            value
            for value in (_safe_number(item) for item in metadata.get("available_heights") or ())
            if value and value <= 16384
        ]
        if heights:
            fields.append(f"📐 Up to <code>{max(heights)}p</code>")

    fps = _safe_number(metadata.get("fps"))
    if fps:
        fields.append(f"🎞 <code>{fps} fps</code>")
    codecs = [
        html.escape(_clean_title(metadata.get(key), 24))
        for key in ("video_codec", "audio_codec")
        if metadata.get(key)
    ]
    if codecs:
        fields.append(f"🧩 <code>{' · '.join(codecs)}</code>")

    format_parts = [html.escape(_clean_title(metadata.get("ext") or "source", 12).upper())]
    format_detail = _clean_title(metadata.get("format"), 48) if metadata.get("format") else ""
    format_id = _clean_title(metadata.get("format_id"), 20) if metadata.get("format_id") else ""
    if format_detail:
        format_parts.append(html.escape(format_detail))
    source_format = f"<code>{' · '.join(format_parts)}</code>"
    if format_id:
        source_format += f" · <code>{html.escape(format_id)}</code>"
    fields.append(f"📦 {source_format}")

    size = _size_label(metadata.get("filesize"))
    if size:
        fields.append(f"💾 Approx. <code>{size}</code>")
    views = _safe_number(metadata.get("view_count"))
    if views is not None:
        optional_fields.append(f"👁 <code>{views:,} views</code>")
    likes = _safe_number(metadata.get("like_count"))
    if likes is not None:
        optional_fields.append(f"👍 <code>{likes:,} likes</code>")
    if metadata.get("language"):
        optional_fields.append(
            f"🌐 <code>{html.escape(_clean_title(metadata['language'], 24))}</code>"
        )
    upload_date = str(metadata.get("upload_date") or "")
    if len(upload_date) == 8 and upload_date.isdigit():
        optional_fields.append(
            f"📅 <code>{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}</code>"
        )
    if metadata.get("source_host"):
        optional_fields.append(
            f"🔗 <code>{html.escape(_clean_title(metadata['source_host'], 52))}</code>"
        )
    if metadata.get("description"):
        optional_fields.append(
            f"📝 {html.escape(_clean_title(metadata['description'], 100))}"
        )
    fields.extend(optional_fields)

    quality = str(settings.get("quality", "best")).casefold()
    quality_label = "Best" if quality == "best" else f"{html.escape(quality)}p"
    container_value = str(settings.get("container", "original")).upper()
    container = "Source" if container_value == "ORIGINAL" else html.escape(container_value)
    raw_media_type = str(metadata.get("media_kind") or "video").casefold()
    media_type = html.escape(raw_media_type.title())
    if raw_media_type == "image":
        prompt = "Download the original image below."
    elif raw_media_type == "audio":
        prompt = "Choose an audio format below."
    else:
        prompt = "Choose a video quality or audio format below."
    default_type = html.escape(
        str(settings.get("media_type", _DEFAULT_SETTINGS["media_type"])).title()
    )
    fields.append(
        f"⚙️ Default · <code>{default_type} · {quality_label} · {container}</code>"
    )

    def render() -> str:
        body = (
            "<blockquote>" + "\n".join(fields) + "</blockquote>\n"
            f"<i>Detected · {media_type} · max 45 MiB</i>\n"
            f"<i>{html.escape(prompt)}</i>"
        )
        return _downloader_card("Media preview", body, "🎞️")

    def exceeds_photo_caption_limit(value: str) -> bool:
        # Telegram measures media captions in UTF-16 units; count the markup too
        # so the native fallback stays safely below its 1024-unit ceiling.
        units = len(value.encode("utf-16-le", errors="replace")) // 2
        return units > 940

    card = render()
    while exceeds_photo_caption_limit(card) and optional_fields:
        fields.remove(optional_fields.pop())
        card = render()
    # Unusually verbose or malformed source metadata can still make core
    # fields enormous; trim less essential rows before shrinking the title.
    while exceeds_photo_caption_limit(card) and len(fields) > 2:
        fields.pop(-2)  # Keep the title and the saved output defaults.
        card = render()
    while exceeds_photo_caption_limit(card) and title_limit > 20:
        title_limit = max(20, title_limit // 2)
        fields[0] = f"<b>{html.escape(_clean_title(metadata.get('title'), title_limit))}</b>"
        card = render()
    return card


def _quality_choices(metadata: dict) -> list[str]:
    heights = metadata.get("available_heights") or []
    max_height = max((int(height) for height in heights if _safe_number(height)), default=0)
    choices = ["best"]
    choices.extend(quality for quality in _VIDEO_QUALITIES[1:] if max_height >= int(quality))
    return choices


def _wizard_keyboard(token: str, metadata: dict, settings: dict) -> InlineKeyboardMarkup:
    media_kind = str(metadata.get("media_kind") or "video")
    rows = []
    if media_kind == "image":
        rows.append(
            [
                premium_button(
                    "Download image · original",
                    emoji="IMAGE",
                    style="SUCCESS",
                    callback_data=f"md:{token}:image:best:original",
                )
            ]
        )
    else:
        if media_kind == "video":
            container = _normalize_container("video", settings.get("container", "original"))
            video_buttons = [
                premium_button(
                    f"Video · {'Best' if quality == 'best' else f'{quality}p'} · {container.upper() if container != 'original' else 'source'}",
                    emoji="VIDEO",
                    style="SUCCESS" if quality == settings.get("quality") else "PRIMARY",
                    callback_data=f"md:{token}:video:{quality}:{container}",
                )
                for quality in _quality_choices(metadata)
            ]
            rows.extend(video_buttons[index : index + 2] for index in range(0, len(video_buttons), 2))

        audio_container = _normalize_container("audio", settings.get("container", "original"))
        audio_options = ["original", "mp3", "m4a", "opus"]
        audio_buttons = [
            premium_button(
                f"Audio · {container.upper() if container != 'original' else 'source'}",
                emoji="MUSIC_NOTE",
                style="SUCCESS" if container == audio_container else "PRIMARY",
                callback_data=f"md:{token}:audio:best:{container}",
            )
            for container in audio_options
        ]
        rows.extend(audio_buttons[index : index + 2] for index in range(0, len(audio_buttons), 2))

    rows.append(
        [
            premium_button(
                "Close",
                emoji="CLOSE",
                style="DANGER",
                callback_data=f"md:{token}:close",
            )
        ]
    )
    return InlineKeyboardMarkup(rows)


def _progress_bar(percent: int, width: int = 12) -> str:
    """Build a compact visual meter from a clamped percentage."""
    percent = min(100, max(0, int(percent)))
    width = min(24, max(6, int(width)))
    filled = min(width, max(0, round(percent * width / 100)))
    return "█" * filled + "░" * (width - filled)


def _progress_summary(progress: dict) -> str:
    """Build a safe, multi-line progress card from numeric yt-dlp counters."""
    if str(progress.get("status") or "").casefold() == "finished":
        return "Download complete · preparing your file for Telegram…"

    downloaded = _safe_number(progress.get("downloaded_bytes")) or 0
    total = _safe_number(progress.get("total_bytes") or progress.get("total_bytes_estimate")) or 0
    downloaded_label = f"{downloaded / (1024 * 1024):.1f} MiB"
    if total:
        percent = min(100, max(0, (downloaded * 100) // total))
        total_label = f"{total / (1024 * 1024):.1f} MiB"
        lines = [
            f"Downloading · {percent}%",
            f"<code>{_progress_bar(percent)}</code>",
            f"{downloaded_label} / {total_label}",
        ]
    else:
        lines = [f"Downloading · {downloaded_label} received"]

    try:
        speed = float(progress.get("speed") or 0)
    except (TypeError, ValueError, OverflowError):
        speed = 0.0
    if not math.isfinite(speed) or speed <= 0:
        speed = 0.0
    details = []
    if speed:
        details.append(f"{speed / (1024 * 1024):.1f} MiB/s")
    try:
        eta = int(float(progress.get("eta") or 0))
    except (TypeError, ValueError, OverflowError):
        eta = 0
    if eta > 0:
        details.append(f"{eta}s left")
    if details:
        lines.append(" · ".join(details))
    return "\n".join(lines)


def _publish_progress(queue: asyncio.Queue, progress: dict) -> None:
    """Keep only the newest progress snapshot in a thread-safe event-loop callback."""
    while queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            break
    try:
        queue.put_nowait(progress)
    except asyncio.QueueFull:
        pass


async def _wait_for_download(worker: asyncio.Task, queue: asyncio.Queue, status):
    """Wait with a hard deadline while throttling progress edits to the status card."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _MAX_DOWNLOAD_SECONDS
    last_edit = loop.time()
    progress_task = asyncio.create_task(queue.get())
    try:
        while not worker.done():
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise asyncio.TimeoutError
            done, _pending = await asyncio.wait(
                {worker, progress_task},
                timeout=min(5.0, remaining),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if worker in done:
                break
            if progress_task in done:
                progress = progress_task.result()
                progress_task = asyncio.create_task(queue.get())
                now = loop.time()
                finished = str(progress.get("status") or "").casefold() == "finished"
                if finished or now - last_edit >= 4:
                    await _update_status(
                        status,
                        _downloader_card("Download · Step 2/3", _progress_summary(progress), "📥"),
                    )
                    last_edit = now
                continue
            now = loop.time()
            if now - last_edit >= 15:
                await _update_status(
                    status,
                    _downloader_card(
                        "Download · Step 2/3",
                        "The source is preparing your media. Progress will appear here…",
                        "📥",
                    ),
                )
                last_edit = now
        return await asyncio.shield(worker)
    finally:
        if not progress_task.done():
            progress_task.cancel()
            await asyncio.gather(progress_task, return_exceptions=True)


def _semaphore() -> asyncio.Semaphore:
    global _DOWNLOAD_SEMAPHORE
    if _DOWNLOAD_SEMAPHORE is None:
        _DOWNLOAD_SEMAPHORE = asyncio.Semaphore(_MAX_CONCURRENT_DOWNLOADS)
    return _DOWNLOAD_SEMAPHORE


def _settings_collection():
    global _SETTINGS_COLLECTION
    if _SETTINGS_COLLECTION is None:
        from aoiwaifu import db

        _SETTINGS_COLLECTION = db["media_downloader_settings"]
    return _SETTINGS_COLLECTION


def _settings_id(key: tuple[int, int]) -> str:
    return f"{int(key[0])}:{int(key[1])}"


def _normalize_settings(values: dict | None) -> dict:
    values = values or {}
    settings = dict(_DEFAULT_SETTINGS)
    settings["auto_links"] = bool(values.get("auto_links", settings["auto_links"]))
    kind = str(values.get("media_type", settings["media_type"])).casefold()
    settings["media_type"] = (
        kind if kind in {"auto", "video", "audio", "image"} else _DEFAULT_SETTINGS["media_type"]
    )
    quality = str(values.get("quality", settings["quality"])).casefold().removesuffix("p")
    settings["quality"] = quality if quality in _VIDEO_QUALITIES else "best"
    container = str(values.get("container", settings["container"])).casefold().lstrip(".")
    settings["container"] = container if container in _ALL_CONTAINERS else "original"
    settings["include_metadata"] = bool(values.get("include_metadata", settings["include_metadata"]))
    return settings


async def _get_user_settings(key: tuple[int, int]) -> dict:
    cache_key = _settings_id(key)
    cached = _SETTINGS_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)
    try:
        document = await _settings_collection().find_one({"_id": cache_key})
    except Exception as exc:
        logger.warning("Could not read media-download settings (%s)", type(exc).__name__)
        document = None
    settings = _normalize_settings(document)
    _SETTINGS_CACHE[cache_key] = dict(settings)
    return settings


async def _save_user_settings(key: tuple[int, int], **updates) -> dict:
    cache_key = _settings_id(key)
    settings = await _get_user_settings(key)
    settings.update(updates)
    settings = _normalize_settings(settings)
    try:
        await _settings_collection().update_one(
            {"_id": cache_key},
            {"$set": {**settings, "updated_at": int(time.time())}},
            upsert=True,
        )
    except Exception as exc:
        logger.warning("Could not save media-download settings (%s)", type(exc).__name__)
        raise MediaDownloadError("I couldn't save that setting. Please try again later.") from exc
    _SETTINGS_CACHE[cache_key] = dict(settings)
    return settings


def _settings_card(settings: dict) -> str:
    auto = "ON" if settings["auto_links"] else "OFF"
    media_type = settings["media_type"].title()
    quality = "Best" if settings["quality"] == "best" else f"{settings['quality']}p"
    container = settings["container"].upper()
    metadata = "Full details" if settings["include_metadata"] else "Title and file size only"
    body = (
        "<blockquote><b>Automatic link detection</b>\n"
        f"Auto-download · <b>{auto}</b> (only links you post in this chat)\n"
        f"Media type · <code>{html.escape(media_type)}</code>\n"
        f"Quality · <code>{html.escape(quality)}</code>\n"
        f"Output format · <code>{html.escape(container)}</code>\n"
        f"Caption metadata · <code>{html.escape(metadata)}</code></blockquote>\n"
        "<i>Auto-download is off until you turn it on. Settings are saved per chat and account.</i>"
    )
    return _downloader_card("Download settings", body, "⚙️")


def _settings_keyboard(chat_id: int, user_id: int, settings: dict) -> InlineKeyboardMarkup:
    prefix = f"mds:{int(chat_id)}:{int(user_id)}:"
    auto_label = "Auto links · ON" if settings["auto_links"] else "Auto links · OFF"
    rows = [
        [
            premium_button(
                auto_label,
                emoji="LINK",
                style="SUCCESS" if settings["auto_links"] else "DANGER",
                callback_data=prefix + "auto",
            )
        ]
    ]
    type_buttons = [
        premium_button(
            f"{'✓ ' if settings['media_type'] == value else ''}{label}",
            emoji=icon,
            style="SUCCESS" if settings["media_type"] == value else "PRIMARY",
            callback_data=prefix + f"kind:{value}",
        )
        for value, label, icon in (
            ("auto", "Auto", "AUTOMATIC"),
            ("video", "Video", "VIDEO"),
            ("audio", "Audio", "MUSIC_NOTE"),
            ("image", "Image", "IMAGE"),
        )
    ]
    rows.extend(type_buttons[index : index + 2] for index in range(0, len(type_buttons), 2))

    quality_buttons = [
        premium_button(
            f"{'✓ ' if settings['quality'] == quality else ''}{'Best' if quality == 'best' else f'{quality}p'}",
            emoji="STAR" if quality == "best" else "VIDEO",
            style="SUCCESS" if settings["quality"] == quality else "PRIMARY",
            callback_data=prefix + f"quality:{quality}",
        )
        for quality in _VIDEO_QUALITIES
    ]
    rows.extend(quality_buttons[index : index + 4] for index in range(0, len(quality_buttons), 4))

    media_type = settings["media_type"]
    if media_type == "audio":
        formats = _AUDIO_CONTAINERS
    elif media_type in {"video", "image"}:
        formats = _VIDEO_CONTAINERS if media_type == "video" else ("original",)
    else:
        formats = _ALL_CONTAINERS
    format_buttons = [
        premium_button(
            f"{'✓ ' if settings['container'] == value else ''}{value.upper()}",
            emoji="FILE" if value == "original" else "MUSIC_NOTE" if value in _AUDIO_CONTAINERS else "VIDEO",
            style="SUCCESS" if settings["container"] == value else "PRIMARY",
            callback_data=prefix + f"format:{value}",
        )
        for value in formats
    ]
    rows.extend(format_buttons[index : index + 4] for index in range(0, len(format_buttons), 4))
    rows.append(
        [
            premium_button(
                "Metadata · ON" if settings["include_metadata"] else "Metadata · OFF",
                emoji="DOCUMENT_RULES",
                style="SUCCESS" if settings["include_metadata"] else "PRIMARY",
                callback_data=prefix + "metadata",
            ),
            premium_button("Done", emoji="CHECK_CIRCLE", style="SUCCESS", callback_data=prefix + "close"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _selection_from_args(args: list[str], settings: dict, detected_kind: str = "auto"):
    selection = {
        "kind": detected_kind if detected_kind != "auto" else settings["media_type"],
        "quality": settings["quality"],
        "container": settings["container"],
        "include_metadata": settings["include_metadata"],
    }
    explicit = False
    force_wizard = False
    for raw in args:
        word = str(raw).casefold().lstrip("-")
        if "=" in word:
            key, value = word.split("=", 1)
            if key in {"quality", "q"}:
                word = value
            elif key in {"format", "container", "type"}:
                word = value
        if word in {"settings", "auto", "cancel", "now", "choose", "options"}:
            if word == "now":
                explicit = True
            elif word in {"choose", "options"}:
                force_wizard = True
            continue
        if word in {"video", "audio", "image"}:
            selection["kind"] = word
            explicit = True
            continue
        quality = word.removesuffix("p")
        if quality in _VIDEO_QUALITIES:
            selection["quality"] = quality
            explicit = True
            continue
        container = word.lstrip(".")
        if container in _ALL_CONTAINERS:
            selection["container"] = container
            if container in _AUDIO_CONTAINERS and container != "original":
                selection["kind"] = "audio"
            explicit = True
    selection["kind"] = selection["kind"] if selection["kind"] in {"auto", "video", "audio", "image"} else "auto"
    return selection, explicit, force_wizard


def _resolve_selection(selection: dict, metadata: dict) -> dict:
    resolved = dict(selection)
    if resolved["kind"] == "auto":
        resolved["kind"] = metadata.get("media_kind") or "video"
    if resolved["kind"] not in {"video", "audio", "image"}:
        resolved["kind"] = "video"
    resolved["quality"] = str(resolved.get("quality") or "best").casefold().removesuffix("p")
    if resolved["quality"] not in _VIDEO_QUALITIES:
        resolved["quality"] = "best"
    resolved["container"] = _normalize_container(resolved["kind"], resolved.get("container", "original"))
    return resolved


def _download_caption(title: str, metadata: dict, kind: str, quality: str, container: str, size: int, include_metadata: bool) -> str:
    lines = [f"<b>{html.escape(_clean_title(title))}</b>"]
    details = []
    if include_metadata:
        if metadata.get("uploader"):
            details.append(f"👤 {html.escape(_clean_title(metadata['uploader'], 80))}")
        duration = _format_duration(metadata.get("duration"))
        if duration:
            details.append(f"⏱ {duration}")
        if metadata.get("width") and metadata.get("height"):
            details.append(f"📐 {int(metadata['width'])}×{int(metadata['height'])}")
        elif kind == "video" and quality != "best":
            details.append(f"📐 up to {html.escape(quality)}p")
        if metadata.get("fps"):
            details.append(f"🎞 {int(metadata['fps'])} fps")
        if metadata.get("view_count") is not None:
            views = _safe_number(metadata.get("view_count"))
            if views is not None:
                details.append(f"👁 {views:,} views")
        if metadata.get("source_host"):
            details.append(f"🔗 {html.escape(str(metadata['source_host']))}")
        if metadata.get("upload_date") and len(str(metadata["upload_date"])) == 8:
            date = str(metadata["upload_date"])
            if date.isdigit():
                details.append(f"📅 {date[:4]}-{date[4:6]}-{date[6:]}")
    if details:
        lines.append(" · ".join(details))
    format_label = container.upper() if container != "original" else "source format"
    quality_label = "best available" if quality == "best" else f"up to {quality}p"
    lines.append(
        f"<code>{size / (1024 * 1024):.1f} MiB</code> · "
        f"{html.escape(kind.title())} · {html.escape(quality_label)} · {html.escape(format_label)}"
    )
    return "\n".join(lines)


def _defer_workspace_cleanup(
    worker: asyncio.Task,
    workspace: tempfile.TemporaryDirectory,
    cancel_event: threading.Event,
    key: tuple[int, int],
    semaphore: asyncio.Semaphore | None = None,
) -> None:
    """Keep the private workspace until a timed-out/cancelled worker exits."""
    _BACKGROUND_WORKERS.add(worker)

    def cleanup(completed: asyncio.Task) -> None:
        try:
            completed.result()
        except Exception as exc:
            logger.debug("Stopped media worker ended (%s)", type(exc).__name__)
        finally:
            try:
                workspace.cleanup()
            except Exception as exc:
                logger.warning("Temporary media cleanup failed (%s)", type(exc).__name__)
            finally:
                _BACKGROUND_WORKERS.discard(completed)
                _ACTIVE_CANCEL_EVENTS.discard(cancel_event)
                _BUSY.discard(key)
                if semaphore is not None:
                    semaphore.release()

    worker.add_done_callback(cleanup)


async def _update_status(status, text: str, reply_markup=None) -> bool:
    if status is None:
        return False
    try:
        return bool(await edit_panel(status, text, reply_markup=reply_markup))
    except Exception:
        return False


def _inspection_error_message(exc: Exception) -> str:
    """Map extractor failures to useful, safe next steps without leaking internals."""
    detail = str(exc).casefold()[:1000]
    if any(
        token in detail
        for token in (
            "private",
            "sign in",
            "sign-in",
            "log in",
            "login",
            "authentication",
            "members-only",
            "members only",
            "age-restricted",
            "age restricted",
            "http error 401",
            "http error 403",
            "forbidden",
        )
    ):
        return "This link may be private or require sign-in. I can inspect public media links only."
    if any(
        token in detail
        for token in ("429", "too many requests", "rate limit", "503", "service unavailable")
    ):
        return "The site is temporarily limiting or unavailable. Wait a little and try again."
    if any(
        token in detail
        for token in (
            "404",
            "not found",
            "removed",
            "no longer available",
            "does not exist",
            "video unavailable",
        )
    ):
        return "This media appears to be unavailable or removed. Check the link and try again."
    if any(
        token in detail
        for token in (
            "unsupported url",
            "unsupported site",
            "no suitable extractor",
            "no video formats found",
            "no formats found",
            "not supported",
            "unsupported",
        )
    ):
        return "This site or link format isn't supported. Try a public media page URL."
    return "I couldn't read this link's media details. It may be private, unsupported, or temporarily unavailable."


async def _inspect_request(url: str, status):
    """Validate then inspect one link, keeping extractor work off the event loop."""
    try:
        valid, reason = await asyncio.wait_for(
            asyncio.to_thread(_validate_public_url, url),
            timeout=_URL_VALIDATION_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        valid, reason = False, "I couldn't verify that link quickly enough. Try again later."
    if not valid:
        await _update_status(status, _downloader_card("Media downloader", html.escape(reason), "🔒"))
        return None

    semaphore = _semaphore()
    await semaphore.acquire()
    worker = asyncio.create_task(asyncio.to_thread(_inspect_media_sync, url))
    _BACKGROUND_INSPECTIONS.add(worker)

    def inspection_finished(task: asyncio.Task) -> None:
        _BACKGROUND_INSPECTIONS.discard(task)
        if not semaphore_released_ref[0]:
            semaphore_released_ref[0] = True
            try:
                task.exception()
            except (asyncio.CancelledError, Exception):
                pass
            semaphore.release()

    semaphore_released_ref = [False]
    worker.add_done_callback(inspection_finished)
    try:
        return await asyncio.wait_for(asyncio.shield(worker), timeout=_MAX_INSPECTION_SECONDS)
    except asyncio.TimeoutError:
        await _update_status(
            status,
            _downloader_card("Media downloader", "That site took too long to inspect. Try a different public link.", "⏳"),
        )
        return None
    except MediaDownloadError as exc:
        await _update_status(status, _downloader_card("Media downloader", html.escape(str(exc)), "⚠️"))
        return None
    except Exception as exc:
        logger.warning("Media inspection failed (%s)", type(exc).__name__)
        await _update_status(
            status,
            _downloader_card(
                "Media downloader",
                html.escape(_inspection_error_message(exc)),
                "⚠️",
            ),
        )
        return None
    finally:
        if worker.done() and not semaphore_released_ref[0]:
            semaphore_released_ref[0] = True
            semaphore.release()


def _probe_video(media_path: Path) -> dict:
    """Read the final file, not the extractor's potentially different format."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe",
                "-show_entries", "stream=codec_type,width,height:format=duration", "-of", "json", os.fspath(media_path),
            ],
            capture_output=True, text=True, timeout=5, check=True,
        )
        data = json.loads(result.stdout)
        streams = data["streams"]
        if not isinstance(streams, list) or not all(
            isinstance(stream, dict) and isinstance(stream.get("codec_type"), str)
            for stream in streams
        ):
            return {}
        types = {stream["codec_type"] for stream in streams}
        video = next((stream for stream in streams if stream["codec_type"] == "video"), None)
        if video is None:
            return {}
        result = {"silent": "audio" not in types}
        for name in ("width", "height"):
            value = _safe_number(video.get(name))
            if value and value <= 16384:
                result[name] = value
        format_data = data.get("format")
        if isinstance(format_data, dict):
            duration = _safe_number(format_data.get("duration"))
            if duration and duration <= 86400:
                result["duration"] = duration
        return result
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return {}


def _video_is_silent(media_path: Path) -> bool | None:
    return _probe_video(media_path).get("silent")


def _make_video_thumbnail(media_path: Path) -> Path | None:
    """Generate a small JPEG locally, without fetching untrusted thumbnail URLs."""
    target = media_path.parent / "telegram-preview.jpg"
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
             "-i", os.fspath(media_path), "-frames:v", "1", "-vf",
             "scale=320:320:force_original_aspect_ratio=decrease", "-q:v", "5",
             "-y", os.fspath(target)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=True,
        )
        if 0 < target.stat().st_size <= 200_000:
            return target
    except (OSError, subprocess.SubprocessError):
        pass
    return None


async def _send_downloaded_media(
    client,
    message: Message,
    media_path: Path,
    filename: str,
    caption: str,
    kind: str,
    *,
    video_info: dict | None = None,
    thumbnail: Path | None = None,
) -> str:
    """Send MP4 video as a playable message, falling back to a document."""
    chat_id = message.chat.id
    reply_to_message_id = getattr(message, "id", None)
    if kind == "video" and media_path.suffix.casefold() == ".mp4":
        silent = video_info.get("silent") if video_info is not None else await asyncio.to_thread(_video_is_silent, media_path)
        video_options = {"no_sound": True} if silent is True else {}
        if video_info:
            video_options.update({key: video_info[key] for key in ("width", "height", "duration") if video_info.get(key)})
        if thumbnail:
            video_options["thumb"] = os.fspath(thumbnail)
        while True:
            try:
                await client.send_video(
                    chat_id=chat_id,
                    video=os.fspath(media_path),
                    caption=caption,
                    parse_mode="html",
                    supports_streaming=True,
                    reply_to_message_id=reply_to_message_id,
                    **video_options,
                )
                return "video"
            except BadRequest as exc:
                if video_options.pop("thumb", None):
                    logger.info("Telegram rejected the thumbnail; retrying video without it")
                    continue
                logger.info(
                    "Telegram rejected a video upload; retrying as a document (%s)",
                    type(exc).__name__,
                )
                break

    await client.send_document(
        chat_id=chat_id,
        document=os.fspath(media_path),
        file_name=filename,
        caption=caption,
        parse_mode="html",
        reply_to_message_id=reply_to_message_id,
    )
    return "document"


async def _download_and_send(
    client,
    message: Message,
    url: str,
    selection: dict,
    key: tuple[int, int],
    *,
    metadata: dict,
    status_message=None,
) -> None:
    status = status_message
    workspace = None
    directory = None
    cancel_event = threading.Event()
    progress_queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    loop = asyncio.get_running_loop()

    def on_progress(progress: dict) -> None:
        try:
            loop.call_soon_threadsafe(_publish_progress, progress_queue, progress)
        except RuntimeError:
            pass

    worker: asyncio.Task | None = None
    deferred_cleanup = False
    semaphore = _semaphore()
    semaphore_acquired = False
    handler_task = asyncio.current_task()
    _ACTIVE_CANCEL_EVENTS.add(cancel_event)
    if handler_task is not None:
        _ACTIVE_HANDLERS.add(handler_task)

    try:
        try:
            workspace = tempfile.TemporaryDirectory(prefix="fiona-media-")
        except OSError as exc:
            logger.warning("Media workspace setup failed (%s)", type(exc).__name__)
            await _update_status(
                status,
                _downloader_card("Media downloader", "I couldn't create a private download workspace. Please try again later.", "⚠️"),
            )
            return
        directory = Path(workspace.name).resolve()
        if status is None:
            status = await reply_panel(
                message,
                _downloader_card(
                    "Download · Step 2/3",
                    "Rechecking the public link and preparing a private workspace…",
                    "📥",
                ),
            )
        else:
            await _update_status(
                status,
                _downloader_card(
                    "Download · Step 2/3",
                    "Preparing your selected format in a private workspace…",
                    "📥",
                ),
            )

        try:
            valid, reason = await asyncio.wait_for(
                asyncio.to_thread(_validate_public_url, url),
                timeout=_URL_VALIDATION_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            valid, reason = False, "I couldn't verify that link quickly enough. Try again later."
        if not valid:
            await _update_status(status, _downloader_card("Media downloader", html.escape(reason), "🔒"))
            return

        await semaphore.acquire()
        semaphore_acquired = True
        worker = asyncio.create_task(
            asyncio.to_thread(
                _download_with_aoi_fallback_sync,
                url,
                directory,
                selection["kind"],
                cancel_event,
                on_progress,
                selection["quality"],
                selection["container"],
                metadata.get("title"),
            ),
            name=f"media-download-{key[0]}-{key[1]}",
        )
        try:
            media_path, title = await _wait_for_download(worker, progress_queue, status)
        except asyncio.TimeoutError:
            cancel_event.set()
            deferred_cleanup = True
            _defer_workspace_cleanup(worker, workspace, cancel_event, key, semaphore)
            semaphore_acquired = False
            workspace = None
            await _update_status(status, _downloader_card("Media downloader", "That download took too long. Try a shorter or smaller public link.", "⏳"))
            return

        size = media_path.stat().st_size
        downloaded_metadata = dict(metadata or {})
        video_info = {}
        thumbnail = None
        if selection["kind"] == "video" and media_path.suffix.casefold() == ".mp4":
            video_info = await asyncio.to_thread(_probe_video, media_path)
            thumbnail = await asyncio.to_thread(_make_video_thumbnail, media_path)
            for field in ("width", "height", "duration"):
                if video_info.get(field):
                    downloaded_metadata[field] = video_info[field]
        downloaded_metadata["ext"] = media_path.suffix.casefold().lstrip(".") or downloaded_metadata.get("ext", "unknown")
        caption = _download_caption(
            title,
            downloaded_metadata,
            selection["kind"],
            selection["quality"],
            selection["container"],
            size,
            selection["include_metadata"],
        )
        filename = re.sub(r"[^A-Za-z0-9._-]+", "_", media_path.name)[:120] or "media.bin"
        kind_label = html.escape(str(selection["kind"]).title())
        quality = str(selection["quality"] or "best").casefold()
        quality_label = "Best" if quality == "best" else f"{html.escape(quality)}p"
        container = str(selection["container"] or "original").upper()
        container_label = "Source" if container == "ORIGINAL" else html.escape(container)
        size_label = _size_label(size) or "Unknown size"
        expected_delivery = (
            "a playable video"
            if selection["kind"] == "video" and media_path.suffix.casefold() == ".mp4"
            else "a downloadable file"
        )
        await _update_status(
            status,
            _downloader_card(
                "Upload · Step 3/3",
                "<blockquote>"
                f"✅ Download prepared · <code>{html.escape(size_label)}</code>\n"
                f"📦 {kind_label} · {quality_label} · {container_label}\n"
                f"📤 Sending as {expected_delivery}…</blockquote>",
                "📤",
            ),
        )
        delivery = await _send_downloaded_media(
            client,
            message,
            media_path,
            filename,
            caption,
            selection["kind"],
            video_info=video_info,
            thumbnail=thumbnail,
        )
        delivery_label = "Telegram video" if delivery == "video" else "document"
        result = (
            "<blockquote>"
            f"<b>{html.escape(filename)}</b>\n"
            f"📦 <code>{html.escape(size_label)}</code> · {kind_label}\n"
            f"⚙️ {quality_label} · {container_label}\n"
            f"📤 Sent as <b>{delivery_label}</b></blockquote>\n"
            "<i>Temporary workspace cleaned up.</i>"
        )
        await _update_status(
            status,
            _downloader_card("Download complete", result, "✅"),
        )
    except asyncio.CancelledError:
        cancel_event.set()
        if worker is not None and not worker.done() and workspace is not None:
            deferred_cleanup = True
            _defer_workspace_cleanup(
                worker,
                workspace,
                cancel_event,
                key,
                semaphore if semaphore_acquired else None,
            )
            semaphore_acquired = False
            workspace = None
        if not _SHUTTING_DOWN:
            await _update_status(
                status,
                _downloader_card("Media downloader", "Cancellation requested. The private workspace will be removed when it is safe.", "🛑"),
            )
        raise
    except MediaDownloadError as exc:
        await _update_status(status, _downloader_card("Media downloader", html.escape(str(exc)), "⚠️"))
    except Exception as exc:
        logger.warning("Media download failed (%s)", type(exc).__name__)
        await _update_status(
            status,
            _downloader_card("Media downloader", "I couldn't fetch or upload that media. It may be unsupported, blocked, or too large.", "⚠️"),
        )
    finally:
        try:
            if not deferred_cleanup:
                cancel_event.set()
                try:
                    if semaphore_acquired:
                        semaphore.release()
                    if workspace is not None:
                        try:
                            workspace.cleanup()
                        except Exception as exc:
                            logger.warning("Temporary media cleanup failed (%s)", type(exc).__name__)
                finally:
                    _ACTIVE_CANCEL_EVENTS.discard(cancel_event)
                    _BUSY.discard(key)
        finally:
            if handler_task is not None:
                _ACTIVE_HANDLERS.discard(handler_task)


async def _start_download_request(
    client,
    message: Message,
    url: str,
    selection: dict,
    key: tuple[int, int],
    *,
    show_wizard: bool,
) -> None:
    if key in _BUSY:
        return await reply_panel(message, _downloader_card("Media downloader", "Your previous download is still running.", "⏳"))
    if key in _RATE_LIMITED:
        return await reply_panel(message, _downloader_card("Media downloader", "Please wait a few seconds before starting another request.", "⏳"))

    _BUSY.add(key)
    _RATE_LIMITED[key] = True
    task = asyncio.current_task()
    if task is not None:
        _ACTIVE_BY_KEY[key] = task
        _ACTIVE_HANDLERS.add(task)
    download_started = False
    status = None
    try:
        status = await reply_panel(
            message,
            _downloader_card(
                "Download · Step 1/3",
                "Verifying your link and loading the media preview…",
                "🔎",
            ),
        )
        metadata = await _inspect_request(url, status)
        if metadata is None:
            return

        resolved = _resolve_selection(selection, metadata)
        if show_wizard:
            token = secrets.token_hex(6)
            previous_token = _WIZARD_BY_KEY.get(key)
            if previous_token:
                previous = _WIZARDS.pop(previous_token, None)
                if previous and previous.get("message") is not None:
                    await _update_status(
                        previous["message"],
                        _downloader_card("Media preview", "Replaced by a newer download request.", "ℹ️"),
                    )
            _WIZARD_BY_KEY[key] = token
            settings = selection.get("settings", _DEFAULT_SETTINGS)
            preview_caption = _metadata_card(metadata, settings)
            preview_markup = _wizard_keyboard(token, metadata, settings)
            preview_message = None
            thumbnail = metadata.get("thumbnail")
            if thumbnail:
                try:
                    preview_message = await reply_media_panel(
                        message,
                        thumbnail,
                        preview_caption,
                        media_type="photo",
                    )
                except Exception as exc:
                    logger.info(
                        "Media thumbnail preview unavailable (%s)",
                        type(exc).__name__,
                    )
                    preview_message = None
                if not getattr(preview_message, "id", None):
                    preview_message = None

            wizard_message = preview_message or status
            session = {
                "chat_id": int(message.chat.id),
                "user_id": int(message.from_user.id),
                "message_id": int(getattr(wizard_message, "id", 0) or 0),
                "message": wizard_message,
                "request_message": message,
                "url": url,
                "metadata": metadata,
                "selection": resolved,
            }
            _WIZARDS[token] = session

            if preview_message is not None:
                await _update_status(
                    status,
                    _downloader_card(
                        "Media downloader",
                        "Thumbnail and details are ready below. Choose a format on the preview card.",
                        "🎞️",
                    ),
                )
                updated = await _update_status(
                    preview_message,
                    preview_caption,
                    reply_markup=preview_markup,
                )
                if not updated:
                    fallback_message = await reply_panel(
                        message,
                        preview_caption,
                        reply_markup=preview_markup,
                    )
                    if fallback_message is not None:
                        session["message"] = fallback_message
                        session["message_id"] = int(
                            getattr(fallback_message, "id", 0) or 0
                        )
            else:
                await _update_status(
                    status,
                    preview_caption,
                    reply_markup=preview_markup,
                )
            return

        download_started = True
        await _download_and_send(
            client,
            message,
            url,
            resolved,
            key,
            metadata=metadata,
            status_message=status,
        )
    except asyncio.CancelledError:
        if not download_started and not _SHUTTING_DOWN:
            await _update_status(
                status,
                _downloader_card("Media downloader", "Link inspection cancelled. No media file was downloaded.", "🛑"),
            )
        raise
    except MediaDownloadError as exc:
        await _update_status(status, _downloader_card("Media downloader", html.escape(str(exc)), "⚠️"))
    except Exception as exc:
        logger.warning("Media request setup failed (%s)", type(exc).__name__)
        await _update_status(
            status,
            _downloader_card("Media downloader", "I couldn't prepare that request. Please try again later.", "⚠️"),
        )
    finally:
        if not download_started:
            _BUSY.discard(key)
        if task is not None:
            _ACTIVE_HANDLERS.discard(task)
            if _ACTIVE_BY_KEY.get(key) is task:
                _ACTIVE_BY_KEY.pop(key, None)


def _settings_callback_data(chat_id: int, user_id: int, action: str, value: str | None = None) -> str:
    data = f"mds:{int(chat_id)}:{int(user_id)}:{action}"
    return f"{data}:{value}" if value is not None else data


async def _show_settings(message, key: tuple[int, int]) -> None:
    settings = await _get_user_settings(key)
    await reply_panel(
        message,
        _settings_card(settings),
        reply_markup=_settings_keyboard(key[0], key[1], settings),
    )


@Client.on_callback_query(filters.regex(r"^mds:-?\d+:\d+:"))
async def download_settings_callback(_client, query: CallbackQuery) -> None:
    match = re.fullmatch(r"mds:(-?\d+):(\d+):(auto|metadata|kind|quality|format|close)(?::([a-z0-9]+))?", str(getattr(query, "data", "")))
    message = getattr(query, "message", None)
    if match is None or message is None:
        return await query.answer("These download settings are no longer available.", show_alert=True)
    chat_id, user_id = int(match.group(1)), int(match.group(2))
    if int(getattr(getattr(query, "from_user", None), "id", 0) or 0) != user_id:
        return await query.answer("Open your own /download settings panel to change these options.", show_alert=True)
    if int(getattr(getattr(message, "chat", None), "id", 0) or 0) != chat_id:
        return await query.answer("These settings belong to another chat.", show_alert=True)

    action, value = match.group(3), match.group(4)
    key = (chat_id, user_id)
    if action == "close":
        await _update_status(message, _downloader_card("Download settings", "Settings saved for this chat.", "✅"))
        return await query.answer("Done")
    settings = await _get_user_settings(key)
    try:
        if action == "auto":
            settings["auto_links"] = not settings["auto_links"]
        elif action == "metadata":
            settings["include_metadata"] = not settings["include_metadata"]
        elif action == "kind" and value in {"auto", "video", "audio", "image"}:
            settings["media_type"] = value
            if value in {"video", "audio", "image"} and _normalize_container(value, settings["container"]) != settings["container"]:
                settings["container"] = "original"
        elif action == "quality" and value in _VIDEO_QUALITIES:
            settings["quality"] = value
        elif action == "format" and value in _ALL_CONTAINERS:
            media_type = settings["media_type"]
            if media_type == "video" and value not in _VIDEO_CONTAINERS:
                return await query.answer("Choose a video container for this media type.", show_alert=True)
            if media_type == "audio" and value not in _AUDIO_CONTAINERS:
                return await query.answer("Choose an audio format for this media type.", show_alert=True)
            if media_type == "image" and value != "original":
                return await query.answer("Images are kept in their source format.", show_alert=True)
            settings["container"] = value
        else:
            return await query.answer("That setting isn't supported.", show_alert=True)
        settings = await _save_user_settings(key, **settings)
    except MediaDownloadError as exc:
        return await query.answer(str(exc), show_alert=True)
    await _update_status(
        message,
        _settings_card(settings),
        reply_markup=_settings_keyboard(chat_id, user_id, settings),
    )
    await query.answer("Saved")


@Client.on_callback_query(filters.regex(r"^md:"))
async def download_choice_callback(client, query: CallbackQuery) -> None:
    data = str(getattr(query, "data", ""))
    message = getattr(query, "message", None)
    if message is None:
        return await query.answer("This download choice is no longer available.", show_alert=True)
    close_match = re.fullmatch(r"md:([a-f0-9]{12}):close", data)
    token = close_match.group(1) if close_match else None
    choice_match = re.fullmatch(
        r"md:([a-f0-9]{12}):(video|audio|image):(best|2160|1440|1080|720|480|360|240|144):(original|mp4|mkv|webm|mp3|m4a|opus)",
        data,
    )
    if choice_match:
        token = choice_match.group(1)
    session = _WIZARDS.get(token) if token else None
    if session is None:
        return await query.answer("This media preview expired. Send the link again.", show_alert=True)
    user_id = int(getattr(getattr(query, "from_user", None), "id", 0) or 0)
    chat_id = int(getattr(getattr(message, "chat", None), "id", 0) or 0)
    if user_id != session["user_id"] or chat_id != session["chat_id"]:
        return await query.answer("Only the person who requested this preview can choose its format.", show_alert=True)
    if int(getattr(message, "id", 0) or 0) != session["message_id"]:
        return await query.answer("This preview message doesn't match the request.", show_alert=True)
    if close_match:
        _WIZARDS.pop(token, None)
        key = (session["chat_id"], session["user_id"])
        if _WIZARD_BY_KEY.get(key) == token:
            _WIZARD_BY_KEY.pop(key, None)
        await _update_status(message, _downloader_card("Media preview", "Preview closed. No file was downloaded.", "ℹ️"))
        return await query.answer("Closed")

    match = choice_match
    kind, quality, container = match.group(2), match.group(3), match.group(4)
    key = (session["chat_id"], session["user_id"])
    if key in _BUSY:
        return await query.answer("Another download is already running for you here.", show_alert=True)
    _WIZARDS.pop(token, None)
    if _WIZARD_BY_KEY.get(key) == token:
        _WIZARD_BY_KEY.pop(key, None)
    _BUSY.add(key)
    task = asyncio.current_task()
    if task is not None:
        _ACTIVE_BY_KEY[key] = task
        _ACTIVE_HANDLERS.add(task)
    selection = _resolve_selection(
        {
            "kind": kind,
            "quality": quality,
            "container": container,
            "include_metadata": session["selection"].get("include_metadata", True),
        },
        session["metadata"],
    )
    await query.answer("Starting your selected download…")
    try:
        await _download_and_send(
            client,
            session.get("request_message", message),
            session["url"],
            selection,
            key,
            metadata=session["metadata"],
            status_message=message,
        )
    finally:
        if task is not None:
            _ACTIVE_HANDLERS.discard(task)
            if _ACTIVE_BY_KEY.get(key) is task:
                _ACTIVE_BY_KEY.pop(key, None)


def _quick_usage() -> str:
    return (
        "<b>Download controls</b>\n"
        "• <code>/download &lt;URL&gt;</code> — inspect metadata, then choose video quality or audio format\n"
        "• <code>/download &lt;URL&gt; video 720 mp4</code> or <code>/download &lt;URL&gt; audio mp3</code> — download directly\n"
        "• Reply to a message or hidden link with <code>/download</code>; <code>/download now</code> uses saved defaults\n"
        "• <code>/download settings</code> — quality, file type, output format, metadata, and opt-in auto-links\n"
        "• <code>/download auto on|off</code> — toggle link detection for links you post in this chat\n"
        "• <code>/download cancel</code> — cancel your active request\n\n"
        "One public media item per request · 45 MiB upload cap · site support depends on yt-dlp and the source."
    )


@Client.on_message(filters.command(["download", "dl"]) & (filters.group | filters.private))
async def media_download_command(client, message: Message) -> None:
    """Inspect, configure, or download one public yt-dlp-supported media link."""
    if _SHUTTING_DOWN:
        return
    user = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    if user is None or chat is None or getattr(user, "is_bot", False):
        return

    key = (int(chat.id), int(user.id))
    command = list(getattr(message, "command", None) or ())
    subcommand = str(command[1]).casefold() if len(command) > 1 else ""

    if subcommand in {"settings", "prefs", "options"}:
        return await _show_settings(message, key)
    if subcommand == "auto":
        if len(command) < 3 or str(command[2]).casefold() not in {"on", "off"}:
            return await _show_settings(message, key)
        try:
            settings = await _save_user_settings(key, auto_links=str(command[2]).casefold() == "on")
        except MediaDownloadError as exc:
            return await reply_panel(
                message,
                _downloader_card("Download settings", html.escape(str(exc)), "⚠️"),
            )
        state = "on" if settings["auto_links"] else "off"
        return await reply_panel(
            message,
            _downloader_card(
                "Automatic link downloads",
                f"Auto-download is now <b>{state}</b> for links you post in this chat. Change the quality and file type with <code>/download settings</code>.",
                "🔗",
            ),
        )
    if subcommand == "cancel":
        active = _ACTIVE_BY_KEY.get(key)
        if active is None or active.done() or active is asyncio.current_task():
            return await reply_panel(message, _downloader_card("Media downloader", "You don't have an active download to cancel.", "ℹ️"))
        active.cancel()
        _ACTIVE_BY_KEY.pop(key, None)
        return await reply_panel(message, _downloader_card("Media downloader", "Cancellation requested. I’ll remove the temporary file when it is safe to do so.", "🛑"))

    url, detected_kind = await _request_from_update(client, message)
    if not url:
        return await reply_panel(message, _downloader_card("Media downloader", _quick_usage(), "📥"))
    settings = await _get_user_settings(key)
    args = command[1:]
    selection, direct, force_wizard = _selection_from_args(args, settings, detected_kind)
    show_wizard = force_wizard or not direct
    selection["settings"] = settings
    await _start_download_request(client, message, url, selection, key, show_wizard=show_wizard)


@Client.on_message((filters.group | filters.private) & (filters.text | filters.caption), group=25)
async def auto_link_download_command(client, message: Message) -> None:
    """Opt-in listener that downloads one detected link from the sender's message."""
    if _SHUTTING_DOWN:
        return
    user = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    if user is None or chat is None or getattr(user, "is_bot", False):
        return
    text = str(getattr(message, "text", None) or getattr(message, "caption", None) or "")
    if not text or text.lstrip().startswith("/"):
        return
    url = _extract_url(text) or _hidden_link(message)
    if not url:
        return
    key = (int(chat.id), int(user.id))
    settings = await _get_user_settings(key)
    if not settings["auto_links"]:
        return
    selection = {
        "kind": settings["media_type"],
        "quality": settings["quality"],
        "container": settings["container"],
        "include_metadata": settings["include_metadata"],
        "settings": settings,
    }
    await _start_download_request(client, message, url, selection, key, show_wizard=False)


async def startup(_client=None) -> None:
    """Reopen request handling after the owner enables/reloads this plugin."""
    global _SHUTTING_DOWN
    _SHUTTING_DOWN = False


async def shutdown(_client=None) -> None:
    """Stop in-flight jobs; workers clean private directories after they exit."""
    global _SHUTTING_DOWN
    _SHUTTING_DOWN = True
    current = asyncio.current_task()
    for event in tuple(_ACTIVE_CANCEL_EVENTS):
        event.set()
    handlers = [task for task in tuple(_ACTIVE_HANDLERS) if task is not current and not task.done()]
    for task in handlers:
        task.cancel()
    if handlers:
        await asyncio.gather(*handlers, return_exceptions=True)
    _RATE_LIMITED.clear()
    _WIZARDS.clear()
    _WIZARD_BY_KEY.clear()
    _SETTINGS_CACHE.clear()
    _ACTIVE_BY_KEY.clear()
    _ACTIVE_HANDLERS.clear()

"""General-purpose, size-bounded media downloads through yt-dlp."""
from __future__ import annotations

import asyncio
import html
import ipaddress
import logging
import os
import re
import socket
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.types import Message

from aoiwaifu.unit.rich_ui import edit_panel, reply_panel, rich_card

logger = logging.getLogger(__name__)

_MAX_URL_CHARS = 2048
_MAX_FILE_BYTES = 45 * 1024 * 1024
_MAX_DOWNLOAD_SECONDS = 180
_URL_VALIDATION_TIMEOUT_SECONDS = 8
_SOCKET_TIMEOUT_SECONDS = 12
_RATE_LIMIT_SECONDS = 30
_MAX_CONCURRENT_DOWNLOADS = 2
_SUPPORTED_EXTENSIONS = frozenset(
    {
        ".3gp", ".aac", ".aiff", ".avif", ".avi", ".flac", ".gif", ".heic",
        ".jpeg", ".jpg", ".m4a", ".m4v", ".mkv", ".mov", ".mp3", ".mp4",
        ".mpeg", ".mpg", ".oga", ".ogg", ".opus", ".png", ".ts", ".wav",
        ".webm", ".webp", ".wma",
    }
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TRAILING_URL_PUNCTUATION = ".,;:!?)]}"
_RATE_LIMITED: TTLCache[tuple[int, int], bool] = TTLCache(maxsize=8192, ttl=_RATE_LIMIT_SECONDS)
_BUSY: set[tuple[int, int]] = set()
_ACTIVE_BY_KEY: dict[tuple[int, int], asyncio.Task] = {}
_ACTIVE_HANDLERS: set[asyncio.Task] = set()
_ACTIVE_CANCEL_EVENTS: set[threading.Event] = set()
_BACKGROUND_WORKERS: set[asyncio.Task] = set()
_SHUTTING_DOWN = False
_DOWNLOAD_SEMAPHORE: asyncio.Semaphore | None = None


class MediaDownloadError(ValueError):
    """A safe, user-facing download rejection or unsupported-media error."""


def _extract_url(text: str | None) -> str | None:
    """Return the first plain HTTP(S) URL, trimming sentence punctuation."""
    if not text:
        return None
    match = _URL_RE.search(str(text)[:_MAX_URL_CHARS + 1])
    if not match or len(match.group(0)) > _MAX_URL_CHARS:
        return None
    return match.group(0).rstrip(_TRAILING_URL_PUNCTUATION)


def _hidden_link(message) -> str | None:
    """Resolve a Telegram text-link entity when the replied-to link is hidden."""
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


def _request_from_message(message: Message) -> tuple[str | None, str]:
    """Read a URL from command arguments or the message being replied to."""
    command = list(getattr(message, "command", None) or ())
    command_args = command[1:] if command else []
    source = " ".join(str(part) for part in command_args).strip()
    replied = getattr(message, "reply_to_message", None)
    url = _extract_url(source)
    if url is None and replied is not None:
        replied_text = str(getattr(replied, "text", None) or getattr(replied, "caption", None) or "")
        source = f"{source} {replied_text}".strip()
        url = _extract_url(replied_text) or _hidden_link(replied)
    if url is None:
        url = _hidden_link(message)

    kind = "video"
    words = source.split()
    for index, word in enumerate(words):
        if word.casefold() in {"audio", "video"}:
            kind = word.casefold()
            del words[index]
            if url is None:
                url = _extract_url(" ".join(words))
            break
    return url, kind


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
        # A single-label name is commonly a host on a private network, not a
        # public media site. Requiring a dotted hostname fails closed.
        if "." not in host:
            return False, "Only public internet links are supported."
        try:
            host.encode("idna")
            answers = socket.getaddrinfo(host, port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
            addresses = list({ipaddress.ip_address(item[4][0].split("%", 1)[0]) for item in answers})
        except (OSError, UnicodeError, ValueError):
            return False, "I couldn't verify that link as a public internet address."

    if not addresses or any(not address.is_global for address in addresses):
        return False, "Only public internet links are supported."
    return True, ""


def _clean_title(value) -> str:
    title = re.sub(r"[\x00-\x1f\x7f]", " ", str(value or "Downloaded media"))
    title = re.sub(r"\s+", " ", title).strip()
    return title[:120] or "Downloaded media"


def _download_options(
    directory: Path,
    kind: str,
    cancel_event: threading.Event,
    on_progress=None,
) -> dict:
    """Return isolated yt-dlp options with conservative resource limits."""
    def progress_hook(progress: dict) -> None:
        if cancel_event.is_set():
            raise InterruptedError("Media download cancelled")
        downloaded = int(progress.get("downloaded_bytes") or 0)
        if downloaded > _MAX_FILE_BYTES:
            raise MediaDownloadError("This media is larger than the 45 MiB upload limit.")
        if on_progress is not None:
            on_progress(
                {
                    field: progress.get(field)
                    for field in (
                        "status", "downloaded_bytes", "total_bytes",
                        "total_bytes_estimate", "speed", "eta",
                    )
                }
            )

    return {
        "format": "bestaudio" if kind == "audio" else "best[ext=mp4]/best",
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
        "writethumbnail": False,
        "writeinfojson": False,
        "writesubtitles": False,
        "writeautomaticsub": False,
        "progress_hooks": [progress_hook],
    }


def _download_media_sync(
    url: str,
    directory: Path,
    kind: str,
    cancel_event: threading.Event,
    on_progress=None,
) -> tuple[Path, str]:
    """Run yt-dlp off the event loop and return exactly one verified media file."""
    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        raise MediaDownloadError("The media downloader is unavailable because yt-dlp is not installed.") from exc

    options = _download_options(directory, kind, cancel_event, on_progress)
    with YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=True)
    if not isinstance(info, dict):
        raise MediaDownloadError("The source did not return a downloadable media item.")

    if info.get("_type") in {"playlist", "multi_video"} or info.get("entries") is not None:
        raise MediaDownloadError("Playlists and albums aren't downloaded; send one media link at a time.")
    candidates = [
        path for path in directory.iterdir()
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


def _progress_summary(progress: dict) -> str:
    """Build a concise, safe progress line from numeric yt-dlp counters."""
    if str(progress.get("status") or "").casefold() == "finished":
        return "Download complete; preparing the file for upload…"
    try:
        downloaded = max(0, int(float(progress.get("downloaded_bytes") or 0)))
    except (TypeError, ValueError, OverflowError):
        downloaded = 0
    try:
        total = max(
            0,
            int(float(progress.get("total_bytes") or progress.get("total_bytes_estimate") or 0)),
        )
    except (TypeError, ValueError, OverflowError):
        total = 0
    line = f"Downloading · {downloaded / (1024 * 1024):.1f} MiB"
    if total:
        percent = min(100, max(0, int(downloaded * 100 / total)))
        line += f" of {total / (1024 * 1024):.1f} MiB ({percent}%)"
    try:
        speed = float(progress.get("speed") or 0)
    except (TypeError, ValueError, OverflowError):
        speed = 0
    if speed > 0:
        line += f" · {speed / (1024 * 1024):.1f} MiB/s"
    try:
        eta = int(float(progress.get("eta") or 0))
    except (TypeError, ValueError, OverflowError):
        eta = 0
    if eta > 0:
        line += f" · about {eta}s left"
    return line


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
                        rich_card("Media downloader", html.escape(_progress_summary(progress)), "📥"),
                    )
                    last_edit = now
                continue
            now = loop.time()
            if now - last_edit >= 15:
                await _update_status(
                    status,
                    rich_card("Media downloader", "The source is still preparing your file…", "📥"),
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


async def _update_status(status, text: str) -> None:
    if status is None:
        return
    try:
        await edit_panel(status, text)
    except Exception:
        pass


async def _download_and_send(client, message: Message, url: str, kind: str, key: tuple[int, int]) -> None:
    status = None
    workspace = tempfile.TemporaryDirectory(prefix="fiona-media-")
    directory = Path(workspace.name).resolve()
    cancel_event = threading.Event()
    progress_queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    loop = asyncio.get_running_loop()

    def on_progress(progress: dict) -> None:
        try:
            loop.call_soon_threadsafe(_publish_progress, progress_queue, progress)
        except RuntimeError:
            # The plugin may be shutting down while a socket read is finishing.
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
        status = await reply_panel(message, rich_card("Media downloader", "Checking the link and preparing a private download workspace…", "📥"))
        try:
            valid, reason = await asyncio.wait_for(
                asyncio.to_thread(_validate_public_url, url),
                timeout=_URL_VALIDATION_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            valid, reason = False, "I couldn't verify that link quickly enough. Try again later."
        if not valid:
            await _update_status(status, rich_card("Media downloader", html.escape(reason), "🔒"))
            return

        await semaphore.acquire()
        semaphore_acquired = True
        worker = asyncio.create_task(
            asyncio.to_thread(
                _download_media_sync,
                url,
                directory,
                kind,
                cancel_event,
                on_progress,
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
            await _update_status(status, rich_card("Media downloader", "That download took too long. Try a shorter or smaller public link.", "⏳"))
            return

        size = media_path.stat().st_size
        escaped_title = html.escape(title)
        caption = f"<b>{escaped_title}</b>\n<code>{size / (1024 * 1024):.1f} MiB</code> · {kind} download"
        filename = re.sub(r"[^A-Za-z0-9._-]+", "_", media_path.name)[:120] or "media.bin"
        await client.send_document(
            chat_id=message.chat.id,
            document=os.fspath(media_path),
            file_name=filename,
            caption=caption,
            parse_mode="html",
            reply_to_message_id=getattr(message, "id", None),
        )
        await _update_status(status, rich_card("Media downloader", "Your media file is ready above. Temporary files were removed.", "✅"))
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
                rich_card("Media downloader", "Cancellation requested. The private workspace will be removed when the worker exits.", "🛑"),
            )
        raise
    except MediaDownloadError as exc:
        await _update_status(status, rich_card("Media downloader", html.escape(str(exc)), "⚠️"))
    except Exception as exc:
        logger.warning("Media download failed (%s)", type(exc).__name__)
        await _update_status(status, rich_card("Media downloader", "I couldn't fetch that media. The link may be private, unsupported, blocked by its source, or too large.", "⚠️"))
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


@Client.on_message(filters.command(["download", "dl"]) & (filters.group | filters.private))
async def media_download_command(client, message: Message) -> None:
    """Download one public audio, video, or image link via yt-dlp."""
    if _SHUTTING_DOWN:
        return
    user = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    if user is None or chat is None or getattr(user, "is_bot", False):
        return

    key = (int(chat.id), int(user.id))
    command = list(getattr(message, "command", None) or ())
    if len(command) > 1 and str(command[1]).casefold() == "cancel":
        active = _ACTIVE_BY_KEY.get(key)
        if active is None or active.done() or active is asyncio.current_task():
            return await reply_panel(message, rich_card("Media downloader", "You don't have an active download to cancel.", "ℹ️"))
        active.cancel()
        _ACTIVE_BY_KEY.pop(key, None)
        return await reply_panel(message, rich_card("Media downloader", "Cancellation requested. I’ll remove the temporary file when it is safe to do so.", "🛑"))

    url, kind = _request_from_message(message)
    if not url:
        return await reply_panel(
            message,
            rich_card(
                "Media downloader",
                "Use <code>/download &lt;public link&gt; [video|audio]</code>, <code>/dl</code> as an alias, or reply to a message containing a link. Downloads are limited to 45 MiB per file.",
                "📥",
            ),
        )

    if key in _BUSY:
        return await reply_panel(message, rich_card("Media downloader", "Your previous download is still running.", "⏳"))
    if key in _RATE_LIMITED:
        return await reply_panel(message, rich_card("Media downloader", "Please wait a few seconds before starting another download.", "⏳"))

    _BUSY.add(key)
    _RATE_LIMITED[key] = True
    handler_task = asyncio.current_task()
    if handler_task is not None:
        _ACTIVE_BY_KEY[key] = handler_task
    try:
        await _download_and_send(client, message, url, kind, key)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _BUSY.discard(key)
        _RATE_LIMITED.pop(key, None)
        logger.warning("Media download setup failed (%s)", type(exc).__name__)
        await reply_panel(
            message,
            rich_card("Media downloader", "I couldn't start that download. Please try again later.", "⚠️"),
        )
    finally:
        if handler_task is not None and _ACTIVE_BY_KEY.get(key) is handler_task:
            _ACTIVE_BY_KEY.pop(key, None)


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
    _ACTIVE_BY_KEY.clear()
    _ACTIVE_HANDLERS.clear()

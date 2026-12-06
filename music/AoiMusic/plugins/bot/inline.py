"""Music search inline results, leaving waifu/collection routes to their bridge."""

import asyncio
import hashlib
import html
import re
from urllib.parse import urlsplit

from py_yt import VideosSearch
from pyrogram import enums
from pyrogram.types import InlineKeyboardMarkup, InlineQueryResultPhoto

from config import BANNED_USERS
from AoiMusic import LOGGER, app
from AoiMusic.utils.inlinequery import answer
from AoiMusic.utils.premium import link_btn

_PAGE_SIZE = 15
_MAX_RESULTS = 75
_SEARCH_TIMEOUT = 15
_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {"youtube.com", "youtu.be"}


def _youtube_video_id(item: dict) -> str:
    video_id = str(item.get("id") or "").strip()
    return video_id if _YOUTUBE_ID_RE.fullmatch(video_id) else ""


def _https_url(value: str, *, youtube_only: bool = False, limit: int = 2048) -> str:
    """Return a bounded, well-formed HTTPS URL or an empty string."""
    url = str(value or "").strip()
    if not url or len(url) > limit or any(char.isspace() for char in url):
        return ""
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").casefold()
        # Accessing .port can raise for malformed ports.
        _ = parsed.port
    except ValueError:
        return ""
    if parsed.scheme.casefold() != "https" or not host:
        return ""
    if youtube_only and not any(host == domain or host.endswith("." + domain) for domain in _YOUTUBE_HOSTS):
        return ""
    return url


def _inline_result_id(item: dict, query_text: str, index: int) -> str:
    """Return a short deterministic ID accepted by Telegram's inline API."""
    identity = str(item.get("id") or item.get("link") or item.get("title") or "")
    source = f"{query_text.casefold()}\0{identity}\0{index}"
    digest = hashlib.sha256(source.encode("utf-8", "replace")).hexdigest()[:24]
    return f"yt_{index}_{digest}"


def _result_thumbnail(item: dict) -> str:
    thumbnails = item.get("thumbnails") or []
    if isinstance(thumbnails, list):
        for thumb in reversed(thumbnails):
            if isinstance(thumb, dict):
                url = _https_url(thumb.get("url"))
                if url:
                    return url
    video_id = _youtube_video_id(item)
    if video_id:
        return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    return ""


def _parse_offset(raw) -> int:
    try:
        return min(max(0, int(raw or 0)), _MAX_RESULTS - _PAGE_SIZE)
    except (TypeError, ValueError):
        return 0


def _display_text(value, limit: int, default: str = "Unknown") -> str:
    """Bound untrusted search metadata before it reaches Telegram fields."""
    return str(value or default).strip()[:limit]


def _result_presentation(item: dict):
    """Build concise, escaped display text for a sparse YouTube result."""
    title = _display_text(item.get("title"), 64, "")
    channel_data = item.get("channel") or {}
    channel = _display_text(
        channel_data.get("name") if isinstance(channel_data, dict) else None,
        48,
        "Unknown channel",
    )
    channel_url = (
        _https_url(channel_data.get("link"), youtube_only=True)
        if isinstance(channel_data, dict)
        else ""
    )
    view_data = item.get("viewCount")
    views = _display_text(view_data.get("short") if isinstance(view_data, dict) else None, 24)
    duration = _display_text(item.get("duration"), 16)
    published = _display_text(item.get("publishedTime"), 32)
    description = f"{views} | {duration} | {channel} | {published}"[:240]

    def esc(value):
        return html.escape(str(value), quote=False)

    caption = (
        f"<b>{esc(title[:40])}</b>\n"
        f"{esc(duration)} · {esc(views)} views\n"
        f"{esc(channel[:24])} · {esc(published[:16])}\n\n"
        f"<i>Use <code>/play {esc(title[:24])}</code> in this chat to stream it.</i>"
    )
    return title, description, caption, channel_url


@app.on_inline_query(~BANNED_USERS)
async def inline_query_handler(client, query):
    raw_text = str(getattr(query, "query", "") or "").strip()
    folded = raw_text.casefold()
    # The waifu bridge owns these syntaxes; never race it with YouTube results.
    if folded.startswith(("collection.", "see.", "waifu ", "w ")):
        return

    if not raw_text:
        try:
            return await client.answer_inline_query(query.id, results=answer, cache_time=10)
        except Exception as exc:
            LOGGER(__name__).warning("empty inline menu answer failed: %s", exc)
            return

    offset = _parse_offset(getattr(query, "offset", ""))
    requested_limit = min(offset + _PAGE_SIZE + 1, _MAX_RESULTS)
    try:
        response = await asyncio.wait_for(
            VideosSearch(raw_text, limit=requested_limit).next(),
            timeout=_SEARCH_TIMEOUT,
        )
    except Exception as exc:
        LOGGER(__name__).warning("inline YouTube search failed for %r: %s", raw_text[:60], exc)
        try:
            return await client.answer_inline_query(query.id, results=[], cache_time=3)
        except Exception:
            return

    response = response if isinstance(response, dict) else {}
    raw_results = response.get("result")
    if not isinstance(raw_results, list):
        raw_results = []
    page = raw_results[offset : offset + _PAGE_SIZE]
    results = []

    for index, item in enumerate(page, start=offset):
        if not isinstance(item, dict):
            continue
        video_id = _youtube_video_id(item)
        if not video_id:
            continue
        link = _https_url(item.get("link"), youtube_only=True)
        if not link:
            link = f"https://www.youtube.com/watch?v={video_id}"
        thumbnail = _result_thumbnail(item)
        if not thumbnail:
            continue

        title, description, caption, channel_url = _result_presentation(item)
        if not title:
            continue
        buttons = [link_btn("🎥 ᴡᴀᴛᴄʜ ᴏɴ ʏᴏᴜᴛᴜʙᴇ", url=link, emoji="🎥")]
        if channel_url:
            try:
                buttons.append(link_btn("ᴄʜᴀɴɴᴇʟ", url=channel_url, emoji="👤"))
            except Exception:
                pass

        try:
            result = InlineQueryResultPhoto(
                id=_inline_result_id(item, raw_text, index),
                photo_url=thumbnail,
                title=title,
                thumb_url=thumbnail,
                description=description,
                caption=caption,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([buttons]),
            )
            results.append(result)
        except Exception as exc:
            LOGGER(__name__).warning("could not build inline result %s: %s", index, exc)

    next_offset = ""
    next_index = offset + len(page)
    if len(raw_results) > next_index and next_index < _MAX_RESULTS:
        next_offset = str(next_index)

    try:
        return await client.answer_inline_query(
            query.id,
            results=results,
            next_offset=next_offset,
            cache_time=5,
        )
    except Exception as exc:
        LOGGER(__name__).warning("inline YouTube results could not be delivered: %s", exc)
        return

"""Music search inline results, with collection queries left to Nyxa's bridge."""

import asyncio
import hashlib
import html
import re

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


def _inline_result_id(item: dict, query_text: str, index: int) -> str:
    """Return a short, deterministic ID accepted by Telegram's inline API."""
    identity = str(item.get("id") or item.get("link") or item.get("title") or query_text)
    digest = hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()[:24]
    return f"yt_{index}_{digest}"


def _result_thumbnail(item: dict) -> str:
    thumbnails = item.get("thumbnails") or []
    for thumb in reversed(thumbnails):
        if isinstance(thumb, dict):
            url = str(thumb.get("url") or "").strip()
            if len(url) <= 2048 and url.startswith(("https://", "http://")):
                return url
    video_id = str(item.get("id") or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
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
    channel_link = (
        str(channel_data.get("link") or "").strip()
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
    return title, description, caption, channel_link


@app.on_inline_query(~BANNED_USERS)
async def inline_query_handler(client, query):
    raw_text = str(getattr(query, "query", "") or "").strip()
    folded = raw_text.casefold()
    # Character searches are handled by the collection inline bridge; don't
    # race it with YouTube results or take ownership of its query syntax.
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
    raw_results = response.get("result") or []
    if not isinstance(raw_results, list):
        raw_results = []
    page = raw_results[offset : offset + _PAGE_SIZE]
    results = []
    for index, item in enumerate(page, start=offset):
        if not isinstance(item, dict):
            continue
        link = str(item.get("link") or "").strip()
        thumbnail = _result_thumbnail(item)
        if (
            len(link) > 2048
            or not link.startswith(("https://", "http://"))
            or not thumbnail
            or len(thumbnail) > 2048
        ):
            continue

        title, description, caption, channel_link = _result_presentation(item)
        if not title:
            continue

        try:
            buttons = [link_btn("🎥 ᴡᴀᴛᴄʜ ᴏɴ ʏᴏᴜᴛᴜʙ", url=link, emoji="🎥")]
            if len(channel_link) <= 2048 and channel_link.startswith(("https://", "http://")):
                try:
                    buttons.append(link_btn("ᴄʜᴀɴɴᴇʟ", url=channel_link, emoji="👤"))
                except Exception:
                    pass
            reply_markup = InlineKeyboardMarkup([buttons])
            result = InlineQueryResultPhoto(
                id=_inline_result_id(item, raw_text, index),
                photo_url=thumbnail,
                title=title,
                thumb_url=thumbnail,
                description=description,
                caption=caption,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=reply_markup,
            )
            results.append(result)
        except Exception as exc:
            LOGGER(__name__).warning("could not build inline result %s: %s", index, exc)

    next_offset = ""
    if len(raw_results) > offset + len(page) and offset + len(page) < _MAX_RESULTS:
        next_offset = str(offset + len(page))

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

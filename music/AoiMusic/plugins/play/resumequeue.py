"""Explicitly resume a safe, persisted YouTube queue after a process restart."""

from __future__ import annotations

import asyncio
import logging
import re
from functools import partial

from pyrogram import filters
from pyrogram.types import Message

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.core.call import AoiCall
from AoiMusic.misc import db
from AoiMusic.utils.database import get_instant_play
from AoiMusic.utils.rich_msg import RichMystic, reply_note, send_rich, rich_heading
from AoiMusic.utils.rich_panels import spawn_now_playing
from aoiwaifu.unit.rich_ui import rich_quote
from AoiMusic.utils.stream.persistence import schedule_queue_persist
from AoiMusic.utils.stream.stream import play_youtube_source

logger = logging.getLogger(__name__)
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_resume_locks: dict[int, asyncio.Lock] = {}


def _safe_track(item) -> bool:
    return (
        isinstance(item, dict)
        and str(item.get("file") or "").startswith("vid_")
        and bool(_VIDEO_ID.fullmatch(str(item.get("vidid") or "")))
    )


@app.on_message(filters.command("resumequeue") & filters.group & ~BANNED_USERS)
async def resume_saved_queue(client, message: Message):
    chat_id = int(message.chat.id)
    resume_lock = _resume_locks.setdefault(chat_id, asyncio.Lock())
    if resume_lock.locked():
        return await reply_note(message, "⏳ Nyxa is already restoring this group's saved queue.")

    async with resume_lock:
        queue = db.get(chat_id) or []
        if not queue:
            return await reply_note(message, "📭 There is no saved queue to resume. Start a voice chat and use /play to add tracks.")
        try:
            if await AoiCall.is_live_chat(chat_id):
                return await reply_note(message, "🎵 Playback is already active. Use /queue to view it.")
        except Exception as exc:
            logger.warning("Could not verify voice state before resuming %s (%s).", chat_id, type(exc).__name__)
            return await reply_note(message, "⚠️ Nyxa could not verify the voice-chat connection. Check the group call and retry /resumequeue.")

        # Persisted entries contain only stable YouTube IDs, never temporary
        # media files or expiring stream URLs. Drop any malformed legacy rows.
        queue[:] = [item for item in queue if _safe_track(item)]
        if not queue:
            db.pop(chat_id, None)
            return await reply_note(message, "⚠️ The saved queue had no safe, playable tracks. Add a fresh track with /play.")
        queue_snapshot = [dict(item) for item in queue]
        first = queue[0]
        video_id = str(first["vidid"])
        title = str(first.get("title") or "Unknown")[:160]
        duration = str(first.get("dur") or "00:00")[:32]
        video = str(first.get("streamtype") or "audio").lower() == "video"
        original_chat_id = int(first.get("chat_id") or chat_id)

        mid = await send_rich(
            chat_id,
            rich_heading("🔄 Resuming saved queue", level=4)
            + rich_quote(f"Starting <b>{title}</b>. Your interrupted track was skipped; the remaining tracks stay queued."),
            reply_to=getattr(message, "id", None),
        )
        mystic = RichMystic(chat_id, mid)
        try:
            await play_youtube_source(
                video_id,
                video,
                mystic,
                partial(
                    AoiCall.join_call,
                    chat_id,
                    original_chat_id,
                    video=video,
                    image=None,
                ),
                instant=await get_instant_play(chat_id),
                title=title,
            )
        except Exception as exc:
            logger.warning("Saved queue playback failed in %s (%s).", chat_id, type(exc).__name__)
            # join_call's rollback clears volatile queue state on a failed
            # voice join; restore the snapshot so /resumequeue can be retried.
            db.restore_silently(chat_id, queue_snapshot)
            schedule_queue_persist(chat_id)
            await mystic.edit_text(
                "❌ Playback could not resume. Start a Telegram voice chat, confirm Nyxa and its assistant can join, then retry /resumequeue. Your saved tracks were kept."
            )
            return

        schedule_queue_persist(chat_id)
        try:
            await spawn_now_playing(
                None,
                chat_id,
                video_id,
                title,
                duration,
                str(first.get("by") or "Saved queue"),
            )
        except Exception as exc:
            logger.warning("Now-playing panel could not be restored in %s (%s).", chat_id, type(exc).__name__)
        return

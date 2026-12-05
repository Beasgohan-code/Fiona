"""Durable, per-chat snapshots for resumable YouTube playback queues.

Only stable video IDs are stored. Temporary file paths, signed stream URLs, and
Telegram media links are intentionally excluded. On boot, the interrupted
current track is skipped and the remaining queue is offered through
``/resumequeue`` rather than silently joining voice chats.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone

from AoiMusic.core.mongo import mongodb

logger = logging.getLogger(__name__)
queue_state = mongodb.music_queue_state
MAX_SAVED_TRACKS = 100
MAX_RESTORE_CHATS = 5000
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,128}$")

_tasks: dict[int, asyncio.Task] = {}
_locks: dict[int, asyncio.Lock] = {}
_revisions: dict[int, int] = {}
_suspended = False


def _persistable(item: object) -> dict | None:
    if not isinstance(item, dict):
        return None
    file = str(item.get("file") or "")
    video_id = str(item.get("vidid") or "")
    if not file.startswith("vid_") or not _VIDEO_ID_RE.fullmatch(video_id):
        return None
    stream_type = "video" if str(item.get("streamtype") or "").lower() == "video" else "audio"
    try:
        seconds = max(0, min(int(item.get("seconds") or 0), 24 * 60 * 60))
    except (TypeError, ValueError):
        seconds = 0
    return {
        "vidid": video_id,
        "title": str(item.get("title") or "Unknown")[:160],
        "dur": str(item.get("dur") or "00:00")[:32],
        "streamtype": stream_type,
        "seconds": seconds,
    }


def _restore_item(item: dict, chat_id: int) -> dict:
    video_id = str(item["vidid"])
    return {
        "file": f"vid_{video_id}",
        "title": str(item.get("title") or "Unknown")[:160],
        "dur": str(item.get("dur") or "00:00")[:32],
        "streamtype": "video" if item.get("streamtype") == "video" else "audio",
        "by": "Saved queue",
        "chat_id": chat_id,
        "vidid": video_id,
        "seconds": max(0, int(item.get("seconds") or 0)),
        "played": 0,
        "url": None,
        "recovered": True,
    }


def _lock_for(chat_id: int) -> asyncio.Lock:
    return _locks.setdefault(int(chat_id), asyncio.Lock())


def schedule_queue_persist(chat_id: int) -> None:
    """Coalesce list mutations so a slow Mongo write can't reorder snapshots."""
    if _suspended:
        return
    try:
        chat_id = int(chat_id)
        loop = asyncio.get_running_loop()
    except (TypeError, ValueError, RuntimeError):
        return
    _revisions[chat_id] = _revisions.get(chat_id, 0) + 1
    task = _tasks.get(chat_id)
    if task is not None and not task.done():
        return
    task = loop.create_task(_persist_worker(chat_id), name=f"nyxa-queue-save-{chat_id}")
    _tasks[chat_id] = task


async def _write_snapshot(chat_id: int, items=None, playing: bool | None = None) -> None:
    from AoiMusic.misc import db

    current = list(db.get(chat_id, [])) if items is None else list(items)
    tracks = [track for item in current if (track := _persistable(item)) is not None]
    if not tracks:
        await queue_state.delete_one({"_id": int(chat_id)})
        return
    if playing is None:
        try:
            from AoiMusic.utils.database.memorydatabase import active

            playing = int(chat_id) in active
        except Exception:
            playing = False
    await queue_state.update_one(
        {"_id": int(chat_id)},
        {
            "$set": {
                "tracks": tracks[:MAX_SAVED_TRACKS],
                "playing": bool(playing),
                "updated_at": datetime.now(timezone.utc),
            }
        },
        upsert=True,
    )


async def _persist_worker(chat_id: int) -> None:
    try:
        async with _lock_for(chat_id):
            for attempt in range(3):
                revision = _revisions.get(chat_id, 0)
                try:
                    await _write_snapshot(chat_id)
                except Exception as exc:
                    if attempt == 2:
                        logger.warning(
                            "Could not persist music queue for chat %s (%s)",
                            chat_id,
                            type(exc).__name__,
                        )
                        return
                    await asyncio.sleep(0.15 * (attempt + 1))
                    continue
                if revision == _revisions.get(chat_id, 0):
                    return
    finally:
        if _tasks.get(chat_id) is asyncio.current_task():
            _tasks.pop(chat_id, None)


async def restore_chat_queue(chat_id: int) -> int:
    """Restore one saved chat queue, dropping its interrupted current track."""
    from AoiMusic.misc import db

    doc = await queue_state.find_one({"_id": int(chat_id)})
    if not doc:
        return 0
    saved = doc.get("tracks") or []
    if doc.get("playing") and saved:
        saved = saved[1:]
    restored = []
    for item in saved[:MAX_SAVED_TRACKS]:
        safe = _persistable({
            "file": f"vid_{item.get('vidid', '')}",
            **item,
        })
        if safe:
            restored.append(_restore_item(safe, int(chat_id)))
    if restored:
        db.restore_silently(int(chat_id), restored)
        await _write_snapshot(int(chat_id), restored, playing=False)
        return len(restored)
    await queue_state.delete_one({"_id": int(chat_id)})
    return 0


async def restore_saved_queues() -> dict[str, int]:
    """Load queues from previous runs without joining calls during startup."""
    cursor = queue_state.find({"tracks.0": {"$exists": True}}).limit(MAX_RESTORE_CHATS)
    docs = await cursor.to_list(length=MAX_RESTORE_CHATS)
    restored_chats = 0
    restored_tracks = 0
    for doc in docs:
        try:
            chat_id = int(doc.get("_id"))
            count = await restore_chat_queue(chat_id)
        except Exception as exc:
            logger.warning("Could not restore a saved music queue (%s)", type(exc).__name__)
            continue
        if count:
            restored_chats += 1
            restored_tracks += count
    return {"chats": restored_chats, "tracks": restored_tracks}


async def persist_queue_now(chat_id: int) -> None:
    async with _lock_for(int(chat_id)):
        await _write_snapshot(int(chat_id))


async def flush_queue_state() -> None:
    """Persist all live queues before graceful shutdown clears voice state."""
    from AoiMusic.misc import db

    pending = [task for task in _tasks.values() if not task.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    await asyncio.gather(
        *(persist_queue_now(chat_id) for chat_id in list(db)),
        return_exceptions=True,
    )


def suspend_queue_persistence() -> None:
    """Prevent shutdown cleanup from replacing recovery snapshots with empties."""
    global _suspended
    _suspended = True


def resume_queue_persistence() -> None:
    global _suspended
    _suspended = False


__all__ = [
    "MAX_SAVED_TRACKS",
    "flush_queue_state",
    "persist_queue_now",
    "restore_chat_queue",
    "restore_saved_queues",
    "resume_queue_persistence",
    "suspend_queue_persistence",
]

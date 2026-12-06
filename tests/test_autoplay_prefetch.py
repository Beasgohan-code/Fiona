"""Autoplay must prepare a related next track before the active song ends."""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
AUTOPLAY_FILE = ROOT / "music/AoiMusic/utils/autoplay.py"


def _seconds_to_min(seconds):
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


async def _put_queue(db, chat_id, original_chat_id, file, title, duration, user, vidid, user_id, stream):
    db.setdefault(chat_id, []).append({
        "chat_id": original_chat_id,
        "file": file,
        "title": title,
        "dur": duration,
        "by": user,
        "vidid": vidid,
        "user_id": user_id,
        "streamtype": stream,
    })


def _load_autoplay():
    db = {}
    enabled = {"value": True}
    modules = {}

    py_yt = types.ModuleType("py_yt")
    py_yt.VideosSearch = object
    modules["py_yt"] = py_yt

    config = types.ModuleType("config")
    modules["config"] = config

    music = types.ModuleType("AoiMusic")
    music.__path__ = []
    modules["AoiMusic"] = music
    misc = types.ModuleType("AoiMusic.misc")
    misc.db = db
    modules["AoiMusic.misc"] = misc

    utils = types.ModuleType("AoiMusic.utils")
    utils.__path__ = []
    modules["AoiMusic.utils"] = utils
    database = types.ModuleType("AoiMusic.utils.database")

    async def is_autoplay(_chat_id):
        return enabled["value"]

    database.is_autoplay = is_autoplay
    modules["AoiMusic.utils.database"] = database
    formatters = types.ModuleType("AoiMusic.utils.formatters")
    formatters.seconds_to_min = _seconds_to_min
    modules["AoiMusic.utils.formatters"] = formatters
    stream = types.ModuleType("AoiMusic.utils.stream")
    stream.__path__ = []
    modules["AoiMusic.utils.stream"] = stream
    queue = types.ModuleType("AoiMusic.utils.stream.queue")
    queue.put_queue = lambda *args: _put_queue(db, *args)
    modules["AoiMusic.utils.stream.queue"] = queue

    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location("autoplay_prefetch_under_test", AUTOPLAY_FILE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, db, enabled


class AutoplayPrefetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_suggestion_is_queued_in_background_while_current_track_remains(self):
        module, db, _enabled = _load_autoplay()
        chat_id = -100123
        current = {
            "chat_id": chat_id,
            "file": "vid_current1234",
            "title": "Current Song - Artist",
            "vidid": "current1234",
            "streamtype": "audio",
            "user_id": 17,
        }
        db[chat_id] = [current]
        suggestion = {
            "vidid": "related12345",
            "title": "Related Song - Artist",
            "duration_min": "03:20",
        }
        module.get_next_suggested_track = AsyncMock(return_value=suggestion)

        module.schedule_autoplay_prefetch(chat_id)
        task = module._autoplay_prefetch_tasks[chat_id]
        await asyncio.wait_for(task, timeout=1)

        self.assertEqual(len(db[chat_id]), 2)
        self.assertIs(db[chat_id][0], current)
        self.assertEqual(db[chat_id][1]["vidid"], suggestion["vidid"])
        self.assertEqual(db[chat_id][1]["file"], "vid_related12345")
        module.get_next_suggested_track.assert_awaited_once_with(
            chat_id, current["title"], current["vidid"]
        )
        self.assertNotIn(chat_id, module._autoplay_prefetch_tasks)

    async def test_stale_suggestion_is_discarded_if_user_changes_queue(self):
        module, db, _enabled = _load_autoplay()
        chat_id = -100456
        current = {"chat_id": chat_id, "title": "Current Song", "vidid": "current1234", "streamtype": "audio"}
        db[chat_id] = [current]
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_suggestion(*_args):
            started.set()
            await release.wait()
            return {"vidid": "related12345", "title": "Related Song", "duration_min": "03:20"}

        module.get_next_suggested_track = slow_suggestion
        module.schedule_autoplay_prefetch(chat_id)
        task = module._autoplay_prefetch_tasks[chat_id]
        await asyncio.wait_for(started.wait(), timeout=1)
        db[chat_id].append({"title": "User queued track", "vidid": "manual12345"})
        release.set()
        await asyncio.wait_for(task, timeout=1)

        self.assertEqual([item["vidid"] for item in db[chat_id]], ["current1234", "manual12345"])

    async def test_autoplay_off_during_discovery_discards_recommendation(self):
        module, db, enabled = _load_autoplay()
        chat_id = -100789
        current = {"chat_id": chat_id, "title": "Current Song", "vidid": "current1234", "streamtype": "audio"}
        db[chat_id] = [current]
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_suggestion(*_args):
            started.set()
            await release.wait()
            return {"vidid": "related12345", "title": "Related Song", "duration_min": "03:20"}

        module.get_next_suggested_track = slow_suggestion
        module.schedule_autoplay_prefetch(chat_id)
        task = module._autoplay_prefetch_tasks[chat_id]
        await asyncio.wait_for(started.wait(), timeout=1)
        enabled["value"] = False
        release.set()
        await asyncio.wait_for(task, timeout=1)

        self.assertEqual(db[chat_id], [current])

    async def test_turning_autoplay_off_cancels_pending_discovery(self):
        module, db, _enabled = _load_autoplay()
        chat_id = -100321
        current = {"chat_id": chat_id, "title": "Current Song", "vidid": "current1234", "streamtype": "audio"}
        db[chat_id] = [current]
        started = asyncio.Event()

        async def blocked_suggestion(*_args):
            started.set()
            await asyncio.Event().wait()

        module.get_next_suggested_track = blocked_suggestion
        module.schedule_autoplay_prefetch(chat_id)
        task = module._autoplay_prefetch_tasks[chat_id]
        await asyncio.wait_for(started.wait(), timeout=1)
        module.cancel_autoplay_prefetch(chat_id)

        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(db[chat_id], [current])
        self.assertNotIn(chat_id, module._autoplay_prefetch_tasks)

    async def test_suggestions_never_pad_with_rejected_or_unrelated_candidates(self):
        module, _db, _enabled = _load_autoplay()
        module.config.AUTOPLAY_USE_YT_MIX = False
        module._build_queries = lambda _title: []
        module._fallback_queries = lambda: ["one", "two"]
        module._search = AsyncMock(
            return_value=[
                {
                    "vidid": "playlist12345",
                    "title": "Artist Playlist Mix",
                    "duration_min": "03:30",
                    "duration_sec": 210,
                    "thumb": "https://img.example/playlist.jpg",
                    "source": "fallback",
                    "rank": 0,
                    "qbonus": 0,
                },
                {
                    "vidid": "unrelated123",
                    "title": "Top Hindi Song",
                    "duration_min": "03:30",
                    "duration_sec": 210,
                    "thumb": "https://img.example/unrelated.jpg",
                    "source": "fallback",
                    "rank": 1,
                    "qbonus": 0,
                },
            ]
        )

        suggestions = await module.get_relative_suggestions(
            -100654, "A Good Track - An Artist", "current12345", count=5
        )

        self.assertEqual(suggestions, [])

    async def test_suggestions_filter_unrelated_search_hits_but_keep_related_tracks(self):
        module, _db, _enabled = _load_autoplay()
        module.config.AUTOPLAY_USE_YT_MIX = False
        module._build_queries = lambda _title: ["seed query"]
        module._fallback_queries = lambda: []
        module._search = AsyncMock(
            return_value=[
                {
                    "vidid": "related12345",
                    "title": "Another Tune - Artist",
                    "duration_min": "03:30",
                    "duration_sec": 210,
                    "thumb": "https://img.example/related.jpg",
                    "source": "search",
                    "rank": 0,
                    "qbonus": 0,
                },
                {
                    "vidid": "unrelated123",
                    "title": "Different Track - Someone Else",
                    "duration_min": "03:30",
                    "duration_sec": 210,
                    "thumb": "https://img.example/unrelated.jpg",
                    "source": "search",
                    "rank": 1,
                    "qbonus": 0,
                },
            ]
        )

        suggestions = await module.get_relative_suggestions(
            -100654, "Current Song - Artist", "current12345", count=5
        )

        self.assertEqual([item["vidid"] for item in suggestions], ["related12345"])

    async def test_turning_autoplay_off_removes_suggestion_but_keeps_manual_queue(self):
        module, db, _enabled = _load_autoplay()
        chat_id = -100987
        current = {"vidid": "current12345", "by": "A collector"}
        suggested = {"vidid": "auto12345678", "by": module._AUTOPLAY_QUEUE_BY}
        manual = {"vidid": "manual123456", "by": "A human"}
        db[chat_id] = [current, suggested, manual]

        self.assertEqual(module.remove_queued_autoplay_suggestions(chat_id), 1)
        self.assertEqual(db[chat_id], [current, manual])


if __name__ == "__main__":
    unittest.main()

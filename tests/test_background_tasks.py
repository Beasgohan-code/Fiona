"""Pin tracked fire-and-forget background tasks.

asyncio only weakly references Tasks — without a strong reference a task can
be GC'd mid-execution (e.g. delayed auto-delete and auto-cancel silently
never happening). Both lanes must go through a spawn helper that holds a
strong reference until completion.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKGROUND = ROOT / "music/AoiMusic/utils/background.py"
YOUTUBE = ROOT / "music/AoiMusic/platforms/Youtube.py"
SKIP = ROOT / "music/AoiMusic/plugins/admins/skip.py"
STOP = ROOT / "music/AoiMusic/plugins/admins/stop.py"
PURGE = ROOT / "music/AoiMusic/plugins/manage/purge.py"
SEEKER = ROOT / "music/AoiMusic/plugins/misc/seeker.py"
CLEANMODE = ROOT / "music/AoiMusic/plugins/misc/cleanmode.py"
AUTOLEAVE = ROOT / "music/AoiMusic/plugins/misc/autoleave.py"
PLAY = ROOT / "music/AoiMusic/plugins/play/play.py"
GIFT = ROOT / "waifu/aoiwaifu/modules/gift.py"


class BackgroundTaskTests(unittest.TestCase):
    def test_music_spawn_keeps_strong_references(self):
        src = BACKGROUND.read_text(encoding="utf-8")
        self.assertIn("def spawn(", src)
        self.assertIn("_BACKGROUND_TASKS.add(task)", src)
        self.assertIn("task.add_done_callback(_BACKGROUND_TASKS.discard)", src)

    def test_youtube_uses_spawn_not_floating_create_task(self):
        src = YOUTUBE.read_text(encoding="utf-8")
        self.assertNotIn("import asyncio as _aio", src)
        self.assertNotIn("get_running_loop().create_task(", src)
        self.assertNotIn("asyncio.create_task(", src)
        self.assertIn("from AoiMusic.utils.background import spawn", src)
        # All 8 notify/call sites go through spawn.
        self.assertEqual(src.count("spawn("), 8)

    def test_admin_and_purge_plugins_use_spawn(self):
        for path in (SKIP, STOP, PURGE):
            src = path.read_text(encoding="utf-8")
            self.assertIn("from AoiMusic.utils.background import spawn", src)
            self.assertNotIn("asyncio.create_task(", src)
            self.assertIn("spawn(", src)

    def test_play_plugin_fire_and_forget_tasks_use_tracked_spawn(self):
        source = PLAY.read_text(encoding="utf-8")
        self.assertIn("from AoiMusic.utils.background import spawn", source)
        self.assertEqual(source.count("spawn("), 2)
        # The remaining direct task is intentionally held and awaited locally.
        self.assertEqual(source.count("asyncio.create_task("), 1)

    def test_periodic_music_plugin_tasks_use_tracked_spawn(self):
        expected_counts = {SEEKER: 3, CLEANMODE: 1, AUTOLEAVE: 1}
        for path, count in expected_counts.items():
            with self.subTest(plugin=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertIn("from AoiMusic.utils.background import spawn", source)
                self.assertNotIn("asyncio.create_task(", source)
                self.assertEqual(source.count("spawn("), count)

    def test_gift_auto_cancel_is_tracked(self):
        src = GIFT.read_text(encoding="utf-8")
        self.assertIn("def _spawn_background(", src)
        self.assertIn("_BACKGROUND_TASKS.add(task)", src)
        self.assertIn("_spawn_background(auto_cancel_gift(sender_id, receiver_id))", src)
        self.assertNotIn("asyncio.create_task(auto_cancel_gift(", src)


if __name__ == "__main__":
    unittest.main()

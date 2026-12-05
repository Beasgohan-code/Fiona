"""Music play logs should reach configured owner DMs, with text fallback."""

import asyncio
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGGER_FILE = ROOT / "music" / "AoiMusic" / "utils" / "logger.py"


def _load_logger(*, fail_photo_for=(), enabled=True):
    calls = []

    class App:
        name = "Nyxa"

        async def send_photo(self, *, chat_id, **kwargs):
            calls.append(("photo", chat_id, kwargs))
            if chat_id in fail_photo_for:
                raise RuntimeError("photo unavailable")
            return object()

        async def send_message(self, *, chat_id, **kwargs):
            calls.append(("text", chat_id, kwargs))
            return object()

    pyrogram = types.ModuleType("pyrogram")
    enums = types.ModuleType("pyrogram.enums")
    enums.ParseMode = types.SimpleNamespace(HTML="HTML")
    pyrogram.enums = enums

    config = types.ModuleType("config")
    config.LOG = "LOG"
    config.LOGGER_ID = 0
    config.OWNER_ID = [111]

    database = types.ModuleType("AoiMusic.utils.database")

    async def is_on_off(_key):
        return enabled

    database.is_on_off = is_on_off
    music_pkg = types.ModuleType("AoiMusic")
    music_pkg.app = App()
    music_pkg.__path__ = []
    utils_pkg = types.ModuleType("AoiMusic.utils")
    utils_pkg.__path__ = []

    waifu_pkg = types.ModuleType("aoiwaifu")
    waifu_pkg.OWNER_ID = 222
    waifu_pkg.__path__ = []
    waifu_unit = types.ModuleType("aoiwaifu.unit")
    waifu_unit.__path__ = []
    event_logger = types.ModuleType("aoiwaifu.unit.event_logger")
    event_logger.configured_owner_ids = lambda *values: list(dict.fromkeys(
        int(item) for value in values
        for item in ((value,) if isinstance(value, (int, str)) else (value or ()))
        if int(item) > 0
    ))

    modules = {
        "pyrogram": pyrogram,
        "pyrogram.enums": enums,
        "config": config,
        "AoiMusic": music_pkg,
        "AoiMusic.utils": utils_pkg,
        "AoiMusic.utils.database": database,
        "aoiwaifu": waifu_pkg,
        "aoiwaifu.unit": waifu_unit,
        "aoiwaifu.unit.event_logger": event_logger,
    }
    saved = {name: sys.modules.get(name) for name in modules}
    sys.modules.update(modules)

    def restore():
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old

    try:
        module = types.ModuleType("play_logs_under_test")
        exec(compile(LOGGER_FILE.read_text(encoding="utf-8"), str(LOGGER_FILE), "exec"), module.__dict__)
    except Exception:
        restore()
        raise
    return module, calls, restore


class PlayLogTests(unittest.TestCase):
    def _message(self):
        return types.SimpleNamespace(
            chat=types.SimpleNamespace(id=-1000, username=None, title="Test group"),
            from_user=types.SimpleNamespace(id=9, first_name="Listener", username="listener"),
            text="/play a test song",
        )

    def test_play_logs_go_to_waifu_and_music_owner_dms(self):
        module, calls, restore = _load_logger(fail_photo_for={111})
        try:
            asyncio.run(module.play_logs(self._message(), "YouTube", "https://example.invalid/thumb.jpg"))
            destinations = {chat_id for _kind, chat_id, _kwargs in calls}
            self.assertEqual(destinations, {111, 222})
            self.assertIn(("text", 111), {(kind, chat_id) for kind, chat_id, _kwargs in calls})
            self.assertIn(("photo", 222), {(kind, chat_id) for kind, chat_id, _kwargs in calls})
        finally:
            restore()

    def test_disabled_play_logging_does_not_send(self):
        module, calls, restore = _load_logger(enabled=False)
        try:
            asyncio.run(module.play_logs(self._message(), "YouTube"))
            self.assertEqual(calls, [])
        finally:
            restore()


if __name__ == "__main__":
    unittest.main()

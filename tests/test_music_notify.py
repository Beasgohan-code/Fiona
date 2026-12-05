"""Owner-error notification attempts must use and report the DM fallback."""

import asyncio
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTIFY_FILE = ROOT / "music" / "AoiMusic" / "utils" / "notify.py"


def _load_notify(*, rich_send, plain_send):
    calls = []

    async def send_message(chat_id, text, **kwargs):
        calls.append((chat_id, text, kwargs))
        return await plain_send(chat_id, text, **kwargs)

    app = types.SimpleNamespace(send_message=send_message)
    pyrogram = types.ModuleType("pyrogram")
    enums = types.ModuleType("pyrogram.enums")
    enums.ParseMode = types.SimpleNamespace(HTML="HTML")
    pyrogram.enums = enums
    config = types.ModuleType("config")
    config.OWNER_ID = [111, 222]
    music_pkg = types.ModuleType("AoiMusic")
    music_pkg.app = app
    music_pkg.__path__ = []
    utils_pkg = types.ModuleType("AoiMusic.utils")
    utils_pkg.__path__ = []
    rich_msg = types.ModuleType("AoiMusic.utils.rich_msg")
    rich_msg.send_note = rich_send
    modules = {
        "pyrogram": pyrogram,
        "pyrogram.enums": enums,
        "config": config,
        "AoiMusic": music_pkg,
        "AoiMusic.utils": utils_pkg,
        "AoiMusic.utils.rich_msg": rich_msg,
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
        module = types.ModuleType("notify_under_test")
        exec(compile(NOTIFY_FILE.read_text(encoding="utf-8"), str(NOTIFY_FILE), "exec"), module.__dict__)
    except Exception:
        restore()
        raise
    return module, calls, restore


class MusicOwnerNotifyTests(unittest.TestCase):
    def test_rich_failure_falls_back_to_owner_dm_and_other_owner_continues(self):
        async def send_note(owner_id, _text, **_kwargs):
            if owner_id == 111:
                return None
            return 42

        async def send_plain(_owner_id, _text, **_kwargs):
            return object()

        module, calls, restore = _load_notify(rich_send=send_note, plain_send=send_plain)
        try:
            asyncio.run(module.notify_owner("test", RuntimeError("sample"), "command=/play"))
            self.assertEqual([call[0] for call in calls], [111])
        finally:
            restore()

    def test_total_delivery_failure_is_logged_and_can_be_retried(self):
        fail = {"value": True}

        async def send_note(_owner_id, _text, **_kwargs):
            raise RuntimeError("rich lane unavailable")

        async def send_plain(_owner_id, _text, **_kwargs):
            if fail["value"]:
                raise RuntimeError("Telegram unavailable")
            return object()

        module, calls, restore = _load_notify(rich_send=send_note, plain_send=send_plain)
        try:
            asyncio.run(module.notify_owner("retry", RuntimeError("sample")))
            self.assertEqual(len(calls), 2)
            self.assertFalse(module._dedup)
            fail["value"] = False
            asyncio.run(module.notify_owner("retry", RuntimeError("sample")))
            self.assertEqual(len(calls), 4)
        finally:
            restore()


if __name__ == "__main__":
    unittest.main()

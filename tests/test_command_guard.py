"""Tests for the sender-less command guard.

The guard is exec'd with stubbed pyrogram modules so the swallow/pass-through
logic runs for real. Source anchors pin the wiring into both bots and the
belt-and-braces guard in /hclaim.
"""
import asyncio
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD_SRC = ROOT / "music" / "AoiMusic" / "utils" / "command_guard.py"
BOT_SRC = (ROOT / "music" / "AoiMusic" / "core" / "bot.py").read_text(encoding="utf-8")
WAIFU_MAIN_SRC = (ROOT / "waifu" / "aoiwaifu" / "__main__.py").read_text(encoding="utf-8")
HCLAIM_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "hclaim.py").read_text(encoding="utf-8")
CTIME_SRC = (ROOT / "waifu" / "aoiwaifu" / "admin" / "ctime.py").read_text(encoding="utf-8")


class _ContinuePropagation(Exception):
    pass


class _StopPropagation(Exception):
    pass


class _MessageHandler:
    def __init__(self, callback):
        self.callback = callback


def _load_module():
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.ContinuePropagation = _ContinuePropagation
    pyrogram.StopPropagation = _StopPropagation

    handlers = types.ModuleType("pyrogram.handlers")
    handlers.MessageHandler = _MessageHandler
    pyrogram.handlers = handlers

    saved = {"pyrogram": sys.modules.get("pyrogram"), "pyrogram.handlers": sys.modules.get("pyrogram.handlers")}
    sys.modules["pyrogram"] = pyrogram
    sys.modules["pyrogram.handlers"] = handlers
    try:
        code = GUARD_SRC.read_text(encoding="utf-8")
        module = types.ModuleType("command_guard_under_test")
        exec(compile(code, str(GUARD_SRC), "exec"), module.__dict__)
        return module
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


_MODULE = _load_module()


class _FakeChat:
    id = -100123


class _FakeUser:
    id = 42


def _msg(text=None, caption=None, sender=True):
    msg = types.SimpleNamespace(text=text, caption=caption, chat=_FakeChat())
    if sender:
        msg.from_user = _FakeUser()
    else:
        msg.from_user = None
    return msg


def _run(coro):
    return asyncio.run(coro)


class GuardBehaviorTests(unittest.TestCase):
    def test_normal_message_passes_through(self):
        with self.assertRaises(_ContinuePropagation):
            _run(_MODULE._sender_less_command_guard(object(), _msg(text="/claim", sender=True)))

    def test_sender_less_command_is_swallowed(self):
        for text in ("/claim", "!play song", ".shop", "nyxa play x", "Nyxa rank", "-pay 5", "*steal 9"):
            with self.subTest(text=text):
                with self.assertRaises(_StopPropagation):
                    _run(_MODULE._sender_less_command_guard(object(), _msg(text=text, sender=False)))

    def test_sender_less_command_in_caption_is_swallowed(self):
        with self.assertRaises(_StopPropagation):
            _run(_MODULE._sender_less_command_guard(object(), _msg(text=None, caption="!hclaim", sender=False)))

    def test_sender_less_non_command_passes_through(self):
        for text in ("hello everyone", "", "https://example.com", None):
            with self.subTest(text=text):
                with self.assertRaises(_ContinuePropagation):
                    _run(_MODULE._sender_less_command_guard(object(), _msg(text=text, sender=False)))

    def test_register_command_guard_uses_group_minus_200(self):
        calls = []

        class App:
            def add_handler(self, handler, group):
                calls.append((handler, group))

        _MODULE.register_command_guard(App())
        self.assertEqual(len(calls), 1)
        handler, group = calls[0]
        self.assertEqual(group, -200)
        self.assertIsInstance(handler, _MessageHandler)

    def test_bare_registered_commands_are_guarded_but_other_text_passes(self):
        from fiona_shared.plain_commands import register_commands
        register_commands(["claim"])
        with self.assertRaises(_StopPropagation):
            _run(_MODULE._sender_less_command_guard(object(), _msg(text="claim name", sender=False)))
        for text in ("n y xa play", "hello - world"):
            with self.subTest(text=text):
                with self.assertRaises(_ContinuePropagation):
                    _run(_MODULE._sender_less_command_guard(object(), _msg(text=text, sender=False)))


class GuardWiringTests(unittest.TestCase):
    def test_music_bot_registers_guard_after_anchor_hook(self):
        self.assertIn("register_command_guard(self)", BOT_SRC)
        self.assertIn("AoiMusic.utils.command_guard", BOT_SRC)

    def test_waifu_bot_registers_guard(self):
        self.assertIn("register_command_guard(AOI)", WAIFU_MAIN_SRC)

    def test_hclaim_still_guards_itself(self):
        fn_start = HCLAIM_SRC.index("async def mclaim")
        head = HCLAIM_SRC[fn_start:fn_start + 400]
        self.assertIn("if not message.from_user", head)

    def test_ctime_still_guards_itself(self):
        fn_start = CTIME_SRC.index("async def set_ctime")
        head = CTIME_SRC[fn_start:fn_start + 400]
        self.assertIn("if not message.from_user", head)


if __name__ == "__main__":
    unittest.main()


class NoReceiptNoisePinTest(unittest.TestCase):
    def test_private_receipt_log_removed(self):
        # Per-DM receipt lines were debug-era noise; the guard must stay silent
        # for ordinary DMs and only speak for dropped sender-less commands.
        src = GUARD_SRC.read_text(encoding="utf-8")
        self.assertNotIn("update: private message from user=", src)

    def test_ordinary_dm_still_passes_through(self):
        with self.assertRaises(_ContinuePropagation):
            _run(_MODULE._sender_less_command_guard(None, _msg("/start", sender=True)))

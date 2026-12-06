"""Summon-bot-style loading flash: ⏳ → ⚡ → 🚀, then self-delete.

The collector home (/waifu, also the waifu /start deep-link), the music
/start, and /summon must all open with the flash. The helper is cosmetic, so
it must never raise — a broken or slow Telegram must not break the reply
behind it. These tests pin the steps, the never-raise contract, and the
handler wiring.
"""
import asyncio
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOADING = ROOT / "waifu" / "aoiwaifu" / "unit" / "loading.py"

import importlib.util

_spec = importlib.util.spec_from_file_location("nyxa_loading_test", LOADING)
_module = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(_module)

LOADING_STEPS = _module.LOADING_STEPS
loading_sequence = _module.loading_sequence


class _FakeMessage:
    def __init__(self, reply_error=None, edit_error=None, delete_error=None):
        self.calls = []
        self.reply_error = reply_error
        self.edit_error = edit_error
        self.delete_error = delete_error

    async def reply_text(self, text, **kwargs):
        if self.reply_error:
            raise self.reply_error
        self.calls.append(("reply_text", text, kwargs))
        return self

    async def edit_text(self, text, **kwargs):
        if self.edit_error:
            raise self.edit_error
        self.calls.append(("edit_text", text, kwargs))
        return self

    async def delete(self):
        if self.delete_error:
            raise self.delete_error
        self.calls.append(("delete", None))
        return True


class LoadingStepTests(unittest.TestCase):
    def test_three_steps_with_summon_markers_and_full_styling(self):
        self.assertEqual(len(LOADING_STEPS), 3)
        self.assertIn("⏳", LOADING_STEPS[0])
        self.assertIn("⚡", LOADING_STEPS[1])
        self.assertIn("🚀", LOADING_STEPS[2])
        for step in LOADING_STEPS:
            # fully styled: plain bold, no math-variant glyphs
            self.assertIn("<b>", step)
            self.assertNotRegex(step, r"[\U0001d400-\U0001d7ff]")
            self.assertRegex(step, r"Loading|Connecting|Ready")

    def test_steps_are_plain_text_popups_of_the_flash_only(self):
        # no markup outside <b> tags and no user input ever flows through
        for step in LOADING_STEPS:
            self.assertNotRegex(step, r"<a |<img |<[a-z]+ [^>]*>")


class LoadingSequenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_happy_path_replies_edits_deletes_in_order(self):
        message = _FakeMessage()
        await loading_sequence(message, delays=[0, 0])
        kinds = [call[0] for call in message.calls]
        self.assertEqual(kinds, ["reply_text", "edit_text", "edit_text", "delete"])

    async def test_rich_parse_mode_is_forwarded_when_available(self):
        # With pyrogram present the flash must request HTML so <b>/<tg-emoji> render;
        # without it (tests, standalone) the send still goes through with no kwargs.
        sentinel = object()
        original = _module._html_parse_mode
        _module._html_parse_mode = lambda: sentinel
        try:
            message = _FakeMessage()
            await loading_sequence(message, delays=[0, 0])
        finally:
            _module._html_parse_mode = original
        for call in message.calls:
            if call[0] in ("reply_text", "edit_text"):
                self.assertEqual(call[2], {"parse_mode": sentinel})

    async def test_reply_failure_returns_none_and_never_raises(self):
        message = _FakeMessage(reply_error=RuntimeError("forbidden"))
        result = await loading_sequence(message, delays=[0, 0])
        self.assertIsNone(result)
        self.assertEqual(message.calls, [])

    async def test_edit_failure_stops_editing_but_still_deletes(self):
        message = _FakeMessage(edit_error=RuntimeError("message is not modified"))
        await loading_sequence(message, delays=[0, 0])
        kinds = [call[0] for call in message.calls]
        self.assertEqual(kinds[0], "reply_text")
        self.assertIn("delete", kinds)

    async def test_delete_failure_is_swallowed(self):
        message = _FakeMessage(delete_error=RuntimeError("too old to delete"))
        await loading_sequence(message, delays=[0, 0])  # must not raise


class HandlerWiringTests(unittest.TestCase):
    def test_waifu_start_handlers_call_loading_sequence(self):
        src = (ROOT / "waifu" / "aoiwaifu" / "modules" / "start.py").read_text(encoding="utf-8")
        self.assertIn("from aoiwaifu.unit.loading import loading_sequence", src)
        for handler in ("start_private_command", "start_group_command"):
            match = re.search(rf"async def {handler}\(.*?(?=\n@|\Z)", src, re.S)
            self.assertIsNotNone(match, handler)
            self.assertIn("loading_sequence(message)", match.group(0), handler)

    def test_music_start_plays_loading_on_plain_start_only(self):
        src = (ROOT / "music" / "AoiMusic" / "plugins" / "bot" / "start.py").read_text(encoding="utf-8")
        self.assertIn("_loading()", src)
        self.assertIn("await _loading()", src)
        # the deep-link branch routes waifu deep links to the collector home, which
        # plays its own flash — the plain-start panel and group /start also play it.
        plain = src.index("else:\n        await _loading()")
        self.assertGreater(plain, src.index("if len(message.text.split()) > 1:"))

    def test_summon_catch_command_plays_flash_only_for_summon_token(self):
        src = (ROOT / "waifu" / "aoiwaifu" / "modules" / "guess.py").read_text(encoding="utf-8")
        self.assertIn("from aoiwaifu.unit.loading import loading_sequence", src)
        match = re.search(r"async def guess\(.*?\Z", src, re.S)
        self.assertIsNotNone(match)
        body = match.group(0)
        self.assertIn("is_summon = _is_summon_command(message.text)", body)
        self.assertIn("if is_summon:", body)
        self.assertIn("loading_sequence(message)", body)
        # The flash only runs once the bail-outs (blocked / cooldown / no active
        # character / ran away) have answered — an instant error must not flash.
        self.assertLess(body.index("loading_sequence(message)"), body.index("first_correct_guesses[chat_id] = user_id"))
        self.assertGreater(body.index("loading_sequence(message)"), body.index("ranaway"))
        # The helper is token-scoped: /guess, /hunt, and non-command text stay instant.
        helper = re.search(r"def _is_summon_command\(.*?(?=\n\n@|\Z)", src, re.S)
        self.assertIsNotNone(helper)
        self.assertIn('== "summon"', helper.group(0))
        self.assertIn('startswith("/")', helper.group(0))


if __name__ == "__main__":
    unittest.main()

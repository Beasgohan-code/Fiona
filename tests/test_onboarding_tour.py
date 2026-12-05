"""Tests for the first-run guided tour offered after /waifu in DM.

The module is exec'd with stubbed pyrogram/aoiwaifu modules so the step
clamping, keyboard layout, prompt send and close fallback run for real.
Source anchors pin the wiring into start.py.
"""
import asyncio
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOUR_SRC_PATH = ROOT / "waifu" / "aoiwaifu" / "modules" / "onboarding.py"
START_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "start.py").read_text(encoding="utf-8")


def _load_module(reply_panel_raises=False, delete_raises=True):
    calls = {"reply_panel": [], "edit_panel": []}

    async def fake_reply_panel(message, text, reply_markup=None, **kwargs):
        if reply_panel_raises:
            raise RuntimeError("telegram down")
        calls["reply_panel"].append((text, reply_markup))
        return object()

    async def fake_edit_panel(message, text, reply_markup=None):
        calls["edit_panel"].append((text, reply_markup))
        return True

    pyrogram = types.ModuleType("pyrogram")
    enums = types.ModuleType("pyrogram.enums")

    class _ParseMode:
        HTML = "HTML"

    enums.ParseMode = _ParseMode
    pyrogram.enums = enums

    filters = types.ModuleType("pyrogram.filters")
    filters.regex = lambda pattern: ("regex", pattern)
    pyrogram.filters = filters

    types_mod = types.ModuleType("pyrogram.types")

    class InlineKeyboardMarkup:
        def __init__(self, rows):
            self.rows = rows

    class CallbackQuery:
        pass

    types_mod.InlineKeyboardMarkup = InlineKeyboardMarkup
    types_mod.CallbackQuery = CallbackQuery
    pyrogram.types = types_mod

    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.premium_text = lambda s: s
    rich_ui.rich_card = lambda title, body, icon=None: f"{icon or ''} {title}\n{body}"
    rich_ui.rich_quote = lambda s: s
    rich_ui.premium_button = lambda text, **kw: ("btn", text, kw)
    rich_ui.reply_panel = fake_reply_panel
    rich_ui.edit_panel = fake_edit_panel

    aoi_lang = types.ModuleType("aoiwaifu.unit.aoi_lang")
    aoi_lang.tr = lambda s, lang=None, **kw: s

    aoiwaifu = types.ModuleType("aoiwaifu")

    class _App:
        def on_callback_query(self, *args, **kwargs):
            def decorator(fn):
                return fn

            return decorator

    aoiwaifu.app = _App()

    unit_pkg = types.ModuleType("aoiwaifu.unit")
    unit_pkg.rich_ui = rich_ui
    unit_pkg.aoi_lang = aoi_lang

    modules = {
        "pyrogram": pyrogram,
        "pyrogram.enums": enums,
        "pyrogram.filters": filters,
        "pyrogram.types": types_mod,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit_pkg,
        "aoiwaifu.unit.rich_ui": rich_ui,
        "aoiwaifu.unit.aoi_lang": aoi_lang,
    }
    saved = {}
    for name, module in modules.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = module
    try:
        code = TOUR_SRC_PATH.read_text(encoding="utf-8")
        module = types.ModuleType("onboarding_under_test")
        exec(compile(code, str(TOUR_SRC_PATH), "exec"), module.__dict__)
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
    return module, calls


class _Message:
    def __init__(self, delete_raises=True):
        self.delete_raises = delete_raises
        self.deleted = False

    async def delete(self):
        if self.delete_raises:
            raise RuntimeError("cannot delete")
        self.deleted = True


class _Query:
    def __init__(self, data, delete_raises=True):
        self.data = data
        self.message = _Message(delete_raises)
        self.answered = False

    async def answer(self):
        self.answered = True


def _run(coro):
    return asyncio.run(coro)


class TourContentTests(unittest.TestCase):
    def test_three_steps_in_order(self):
        module, _ = _load_module()
        self.assertEqual(len(module.TOUR_STEPS), 3)
        self.assertIn("/guess", module.TOUR_STEPS[0]["body"])
        self.assertIn("/balance", module.TOUR_STEPS[1]["body"])
        self.assertIn("/rank", module.TOUR_STEPS[2]["body"])

    def test_tour_text_clamps_out_of_range_steps(self):
        module, _ = _load_module()
        self.assertEqual(module.tour_text(0), module.tour_text(0))
        self.assertEqual(module.tour_text(99), module.tour_text(2))
        self.assertEqual(module.tour_text(-5), module.tour_text(0))
        self.assertEqual(module.tour_text("garbage"), module.tour_text(0))

    def test_keyboard_navigates_and_terminates(self):
        module, _ = _load_module()

        class _Markup:
            def __init__(self, rows):
                self.rows = rows

        # _tour_keyboard returns pyrogram's InlineKeyboardMarkup stub.
        first = module._tour_keyboard(0).rows
        last = module._tour_keyboard(2).rows
        self.assertNotIn("Back", [btn[1] for btn in first[0]])
        self.assertIn("Next", [btn[1] for btn in first[0]])
        self.assertIn("Back", [btn[1] for btn in last[0]])
        self.assertIn("Start collecting", [btn[1] for btn in last[0]])
        # Every keyboard carries a close row.
        self.assertTrue(any("Close tour" == btn[1] for btn in first[-1]))
        self.assertTrue(any("Close tour" == btn[1] for btn in last[-1]))


class TourPromptTests(unittest.TestCase):
    def test_prompt_sends_panel_with_two_choices(self):
        module, calls = _load_module()
        sent = _run(module.maybe_send_tour_prompt(object()))
        self.assertTrue(sent)
        self.assertEqual(len(calls["reply_panel"]), 1)
        text, markup = calls["reply_panel"][0]
        self.assertIn("New around here?", text)
        buttons = [btn[1] for row in markup.rows for btn in row]
        self.assertIn("Show me the ropes", buttons)
        self.assertIn("Skip", buttons)

    def test_prompt_failure_returns_false_and_never_raises(self):
        module, calls = _load_module(reply_panel_raises=True)
        sent = _run(module.maybe_send_tour_prompt(object()))
        self.assertFalse(sent)
        self.assertEqual(calls["reply_panel"], [])


class TourCallbackTests(unittest.TestCase):
    def test_step_callback_edits_to_requested_step(self):
        module, calls = _load_module()
        query = _Query("tour:step:2")
        _run(module.tour_step_callback(object(), query))
        self.assertTrue(query.answered)
        self.assertEqual(len(calls["edit_panel"]), 1)
        text, _ = calls["edit_panel"][0]
        self.assertIn(module.TOUR_STEPS[2]["title"], text)

    def test_step_callback_tolerates_garbage_data(self):
        module, calls = _load_module()
        query = _Query("tour:step:not-a-number")
        _run(module.tour_step_callback(object(), query))
        self.assertTrue(query.answered)
        self.assertIn(module.TOUR_STEPS[0]["title"], calls["edit_panel"][0][0])

    def test_close_callback_deletes_message_when_possible(self):
        module, calls = _load_module()
        query = _Query("tour:close", delete_raises=False)
        _run(module.tour_close_callback(object(), query))
        self.assertTrue(query.message.deleted)
        self.assertTrue(query.answered)
        self.assertEqual(calls["edit_panel"], [])

    def test_close_callback_falls_back_to_edit_when_delete_fails(self):
        module, calls = _load_module(delete_raises=True)
        query = _Query("tour:close", delete_raises=True)
        _run(module.tour_close_callback(object(), query))
        self.assertTrue(query.answered)
        self.assertEqual(len(calls["edit_panel"]), 1)
        self.assertIn("Tour closed", calls["edit_panel"][0][0])


class TourWiringTests(unittest.TestCase):
    def test_start_dm_offers_tour_for_new_starters_only(self):
        self.assertIn("_maybe_send_tour_prompt(message, is_new_start)", START_SRC)
        self.assertEqual(START_SRC.count("_maybe_send_tour_prompt(message, is_new_start)"), 2)
        self.assertIn("is_new_start", START_SRC)

    def test_start_wiring_never_breaks_the_command(self):
        helper = START_SRC[START_SRC.index("async def _maybe_send_tour_prompt"):]
        helper = helper[:helper.index("@app.on_message")]
        self.assertIn("except Exception", helper)
        self.assertIn("is_new_start", helper)


if __name__ == "__main__":
    unittest.main()

"""Tests for the improved /top (leaderboard) panel buttons.

The pure helpers are extracted from the real source via AST and exec'd with
stubbed premium_button/InlineKeyboardMarkup so the grid layout, active-state
and refresh wiring run for real. MessageNotModified handling in
update_caption is exercised behaviorally the same way.
"""
import ast
import asyncio
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "rank.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)


def _segment(name, kind=(ast.FunctionDef, ast.AsyncFunctionDef)):
    for node in TREE.body:
        if isinstance(node, kind) and node.name == name:
            return ast.get_source_segment(SRC, node)
    raise AssertionError(f"{name} not found in rank.py")


def _assign_segment(target):
    for node in TREE.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == target for t in node.targets):
                return ast.get_source_segment(SRC, node)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == target:
            return ast.get_source_segment(SRC, node)
    raise AssertionError(f"{target} not found in rank.py")


class FakeMarkup:
    def __init__(self, rows):
        self.rows = rows


def _fake_premium_button(text, emoji=None, **kwargs):
    return {"text": text, "emoji": emoji, **kwargs}


def _exec(snippet_names, extra_globals=None):
    globals_dict = {
        "premium_button": _fake_premium_button,
        "InlineKeyboardMarkup": FakeMarkup,
    }
    if extra_globals:
        globals_dict.update(extra_globals)
    parts = [_assign_segment("_LEADERBOARD_TABS"), _assign_segment("_VALID_TABS")]
    parts.append(_segment(snippet_names[0]))
    exec("\n\n".join(parts), globals_dict)
    return globals_dict


def _buttons(active=None):
    g = _exec(["leaderboard_buttons"])
    return g["leaderboard_buttons"](active)


def _labels(row):
    return [btn["text"] for btn in row]


class LeaderboardButtonShapeTests(unittest.TestCase):
    def test_two_balanced_rows_of_three(self):
        markup = _buttons()
        self.assertEqual(len(markup.rows), 2)
        self.assertEqual([len(row) for row in markup.rows], [3, 3])
        self.assertEqual(_labels(markup.rows[0]), ["Collectors", "Coins", "Stars"])
        self.assertEqual(_labels(markup.rows[1]), ["AMV", "Groups", "Refresh"])

    def test_amv_uses_video_icon_not_star(self):
        markup = _buttons()
        amv = next(btn for row in markup.rows for btn in row if btn["callback_data"] == "amv")
        self.assertEqual(amv["emoji"], "VIDEO_ON")
        stars = next(btn for row in markup.rows for btn in row if btn["callback_data"] == "dollars")
        self.assertEqual(stars["emoji"], "STAR")

    def test_refresh_button_encodes_active_tab(self):
        for active in ("top", "mtop", "dollars", "amv", "top_group"):
            markup = _buttons(active)
            refresh = next(btn for row in markup.rows for btn in row if btn["text"] == "Refresh")
            self.assertEqual(refresh["callback_data"], f"top_refresh:{active}")
            self.assertEqual(refresh["emoji"], "REFRESH")

    def test_refresh_falls_back_to_collectors_for_unknown_tab(self):
        markup = _buttons("tokens")  # legacy button, not a live tab
        refresh = next(btn for row in markup.rows for btn in row if btn["text"] == "Refresh")
        self.assertEqual(refresh["callback_data"], "top_refresh:top")

    def test_active_tab_is_checked_and_success_styled(self):
        markup = _buttons("dollars")
        stars = next(btn for row in markup.rows for btn in row if btn["callback_data"] == "dollars")
        self.assertEqual(stars["text"], "✓ Stars")
        self.assertEqual(stars["style"], "SUCCESS")
        others = [b for row in markup.rows for b in row if b["callback_data"] in ("top", "mtop", "amv", "top_group")]
        for btn in others:
            self.assertFalse(btn["text"].startswith("✓"))
            self.assertEqual(btn["style"], "PRIMARY")

    def test_no_active_tab_means_no_checkmarks(self):
        markup = _buttons()
        texts = [btn["text"] for row in markup.rows for btn in row]
        self.assertFalse(any(t.startswith("✓") for t in texts))


def _render_tab_module():
    events = []

    async def _collector_caption(client, highlight_id=None):
        events.append(("top", highlight_id))
        return "CAP:top"

    async def _groups_caption():
        events.append(("top_group", None))
        return "CAP:top_group"

    async def _coins_caption(client, highlight):
        events.append(("mtop", highlight))
        return "CAP:mtop"

    async def _stars_caption(client, highlight):
        events.append(("dollars", highlight))
        return "CAP:dollars"

    async def _amv_caption(client, highlight):
        events.append(("amv", highlight))
        return "CAP:amv"

    async def update_caption(callback_query, caption, active_button, answer_text=None):
        events.append(("update", caption, active_button, answer_text))

    snippet = "\n\n".join([
        _segment("_render_tab"),
    ])
    g = {
        "_collector_caption": _collector_caption,
        "_groups_caption": _groups_caption,
        "_coins_caption": _coins_caption,
        "_stars_caption": _stars_caption,
        "_amv_caption": _amv_caption,
        "update_caption": update_caption,
    }
    exec(snippet, g)
    return g["_render_tab"], events


def _callback(user_id=777, data="top_refresh:top"):
    user = types.SimpleNamespace(id=user_id) if user_id is not None else None
    return types.SimpleNamespace(from_user=user, data=data, message=object())


class RenderTabDispatchTests(unittest.TestCase):
    def _run(self, key, user_id=777, data=None):
        render, events = _render_tab_module()
        cb = _callback(user_id=user_id, data=data or key)
        asyncio.run(render(object(), cb, key))
        return events

    def test_each_tab_routes_to_its_builder(self):
        for key in ("top", "top_group", "mtop", "dollars", "amv"):
            events = self._run(key)
            build, update = events[0], events[-1]
            self.assertEqual(build[0], key)
            self.assertEqual(update[0], "update")
            self.assertEqual(update[1], f"CAP:{key}")
            self.assertEqual(update[2], key)
            self.assertIsNone(update[3])  # plain answer for direct tab taps

    def test_sender_less_callback_still_renders_without_highlight(self):
        events = self._run("top", user_id=None)
        self.assertEqual(events[0], ("top", None))

    def test_refresh_answer_text_is_forwarded(self):
        render, events = _render_tab_module()
        cb = _callback(data="top_refresh:amv")
        asyncio.run(render(object(), cb, "amv", answer_text="🔄 Leaderboard refreshed"))
        self.assertEqual(events[-1], ("update", "CAP:amv", "amv", "🔄 Leaderboard refreshed"))


class UpdateCaptionAnswerTests(unittest.TestCase):
    class MessageNotModified(Exception):
        pass

    def _module(self, edit_error=None):
        events = []

        async def edit_panel(message, caption, reply_markup=None):
            if edit_error is not None:
                raise edit_error
            events.append(("edit", caption))

        async def get_effective_lang(_):
            return "en"

        class Query:
            def __init__(self):
                self.message = object()
                self.answers = []

            async def answer(self, text=None, **kwargs):
                self.answers.append(text)

        g = {
            "MessageNotModified": self.MessageNotModified,
            "edit_panel": edit_panel,
            "tr_panel": lambda caption, lang: caption,
            "get_effective_lang": get_effective_lang,
            "leaderboard_buttons": lambda key: ("markup", key),
        }
        exec(_segment("update_caption"), g)
        return g["update_caption"], Query(), events

    def test_answer_text_is_used_when_provided(self):
        update_caption, query, events = self._module()
        asyncio.run(update_caption(query, "caption", "top", answer_text="🔄 Leaderboard refreshed"))
        self.assertEqual(events, [("edit", "caption")])
        self.assertEqual(query.answers, ["🔄 Leaderboard refreshed"])

    def test_answer_text_survives_message_not_modified(self):
        update_caption, query, events = self._module(edit_error=self.MessageNotModified())
        asyncio.run(update_caption(query, "same-caption", "amv", answer_text="🔄 Leaderboard refreshed"))
        self.assertEqual(events, [])  # swallowed as designed
        self.assertEqual(query.answers, ["🔄 Leaderboard refreshed"])

    def test_plain_answer_when_no_answer_text(self):
        update_caption, query, events = self._module()
        asyncio.run(update_caption(query, "caption", "top"))
        self.assertEqual(query.answers, [None])


class RankSourcePins(unittest.TestCase):
    def test_refresh_regex_wired(self):
        self.assertIn(r"filters.regex(r'^top_refresh:(top|top_group|mtop|dollars|amv)$')", SRC)

    def test_legacy_tokens_still_forwards_to_stars(self):
        self.assertIn("async def tokens_callback_legacy", SRC)
        idx = SRC.index("async def tokens_callback_legacy")
        head = SRC[idx:idx + 300]
        self.assertIn("'dollars'", head)

    def test_amv_button_not_star_icon_anymore(self):
        self.assertNotIn("('amv', 'AMV', 'STAR')", SRC)


if __name__ == "__main__":
    unittest.main()

"""Pin the per-anime set-completion rewards (one-time payout + badge)."""
import ast
import os
import re
import unittest
from collections import defaultdict
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT = ROOT / "waifu/aoiwaifu/unit/anime_sets.py"
GUESS = ROOT / "waifu/aoiwaifu/modules/guess.py"
SETS_MODULE = ROOT / "waifu/aoiwaifu/modules/sets.py"
STATS = ROOT / "waifu/aoiwaifu/modules/stats.py"


def _load_helpers():
    src = UNIT.read_text(encoding="utf-8")
    tree = ast.parse(src)
    keep = {"owned_anime_ids", "set_progress", "closest_incomplete", "completed_titles"}
    nodes = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in keep
    ]
    namespace = {"defaultdict": defaultdict}
    for node in nodes:
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(UNIT), "exec"), namespace)
    return namespace


def _load_dashboard_helpers(user_document=None, catalog_counts=None):
    tree = ast.parse(SETS_MODULE.read_text(encoding="utf-8"))
    keep = {"_set_progress_bar", "_filter_sets", "_page_count", "_sets_keyboard", "_build_sets_dashboard"}
    nodes = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) or isinstance(node, ast.AsyncFunctionDef)
        if node.name in keep
    ]

    class FakeKeyboard:
        def __init__(self, inline_keyboard):
            self.inline_keyboard = inline_keyboard

    class FakeCollection:
        async def find_one(self, *_args, **_kwargs):
            return user_document or {}

    async def fetch_counts(titles):
        return {title: (catalog_counts or {}).get(title, 0) for title in titles}

    def fake_button(text, **kwargs):
        return type("FakeButton", (), {"text": text, **kwargs})()

    namespace = {
        "_PAGE_SIZE": 4,
        "_SET_VIEWS": {"progress", "completed", "all"},
        "InlineKeyboardMarkup": FakeKeyboard,
        "premium_button": fake_button,
        "user_collection": FakeCollection(),
        "owned_anime_ids": H["owned_anime_ids"],
        "fetch_catalog_counts": fetch_counts,
        "set_progress": H["set_progress"],
        "completed_titles": H["completed_titles"],
        "rich_card": lambda title, body, emoji=None: f"{title}\\n{body}",
        "rich_progress_bar": lambda current, maximum, width=12: f"[{current}/{maximum}]",
        "SET_COMPLETE_REWARD": 2500,
        "escape": escape,
    }
    for node in nodes:
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(SETS_MODULE), "exec"), namespace)
    return namespace


def _load_real_rich_converter():
    path = ROOT / "music/AoiMusic/utils/rich_msg.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {"_protect_code", "_restore_code", "_nl_fix", "_protect_custom_emojis",
             "_restore_custom_emojis", "_beautify", "_rich_html_to_tg_html"}
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {
        "re": re, "os": os, "pick_id": lambda _emoji: None,
        "_CODE_SEG_RE": re.compile(r"(<pre\b.*?</pre>|<code\b.*?</code>)", re.DOTALL),
        "_P_SEG_RE": re.compile(r"(<p\b[^>]*>.*?</p>)", re.DOTALL),
        "_EMOJI_RE": re.compile(r"(?!)"), "_EMOJI_SINGLE_RE": re.compile(r"(?!)"),
        "_IMG_TAG_RE": re.compile(r'<img\s+src="((?!tg://)[^"]*)"[^>]*>'),
        "_TABLE_RE": re.compile(r"<table\b[^>]*>(.*?)</table>", re.I | re.S),
        "_table_to_lines": lambda _match: "", "_BAD_IMG": set(),
        "_ANY_TAG_RE": re.compile(r"<(/?)([a-zA-Z0-9_-]+)([^>]*)>"),
        "_ALLOWED_TG_TAGS": {"b", "strong", "i", "em", "code", "pre", "a", "blockquote", "emoji"},
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def _load_dashboard_page(user_document, catalog_counts, view="all", page=0):
    namespace = _load_dashboard_helpers(user_document, catalog_counts)
    return namespace["_build_sets_dashboard"](7, view, page)


H = _load_helpers()
DASHBOARD = _load_dashboard_helpers()


class AnimeSetMathTests(unittest.TestCase):
    def test_groups_and_dedupes_ids_per_anime(self):
        chars = [
            {"id": "01", "anime": "Bleach"},
            {"id": "01", "anime": "Bleach"},  # duplicate copy
            {"id": "02", "anime": "Bleach"},
            {"id": 7, "anime": "Naruto"},
            {"anime": "naruto-garbage"},  # missing id — ignored
            "not-a-dict",
        ]
        owned = H["owned_anime_ids"](chars)
        self.assertEqual(owned["Bleach"], {"01", "02"})
        self.assertEqual(owned["Naruto"], {"7"})

    def test_progress_marks_complete_and_skips_unknown_catalog(self):
        chars = [
            {"id": "01", "anime": "Bleach"},
            {"id": "02", "anime": "Bleach"},
            {"id": "03", "anime": "Bleach"},
            {"id": "01", "anime": "One Piece"},
        ]
        rows = H["set_progress"](chars, {"Bleach": 3, "One Piece": 100})
        by_anime = {row["anime"]: row for row in rows}
        self.assertTrue(by_anime["Bleach"]["complete"])
        self.assertEqual(by_anime["Bleach"]["percent"], 100)
        self.assertFalse(by_anime["One Piece"]["complete"])
        self.assertEqual(by_anime["One Piece"]["owned"], 1)
        # unknown-catalog anime are skipped entirely
        rows = H["set_progress"](chars, {"Bleach": 3})
        self.assertEqual([row["anime"] for row in rows], ["Bleach"])

    def test_closest_incomplete_orders_and_limits(self):
        chars = (
            [{"id": str(i), "anime": "BigSet"} for i in range(90)]
            + [{"id": "01", "anime": "AlmostDone"}]
        )
        # BigSet: 90/100, AlmostDone: 1/1 complete — AlmostDone excluded
        rows = H["set_progress"](chars, {"BigSet": 100, "AlmostDone": 1})
        inc = H["closest_incomplete"](rows)
        self.assertEqual([r["anime"] for r in inc], ["BigSet"])
        self.assertEqual(H["completed_titles"](rows), ["AlmostDone"])

    def test_extra_copies_never_overfill_a_set(self):
        chars = [{"id": "01", "anime": "A"}, {"id": "01", "anime": "A"}, {"id": "01", "anime": "A"}]
        rows = H["set_progress"](chars, {"A": 1})
        self.assertEqual(rows[0]["owned"], 1)
        self.assertTrue(rows[0]["complete"])


class SetsDashboardTests(unittest.TestCase):
    def test_filter_tabs_and_pagination_keep_the_full_set_list_bounded(self):
        rows = [
            {"anime": "A", "complete": False},
            {"anime": "B", "complete": True},
            {"anime": "C", "complete": False},
        ]
        self.assertEqual([row["anime"] for row in DASHBOARD["_filter_sets"](rows, "progress")], ["A", "C"])
        self.assertEqual([row["anime"] for row in DASHBOARD["_filter_sets"](rows, "completed")], ["B"])
        self.assertEqual(DASHBOARD["_filter_sets"](rows, "all"), rows)
        self.assertEqual(DASHBOARD["_page_count"]([]), 1)
        self.assertEqual(DASHBOARD["_page_count"]([{}] * 9), 3)

    def test_sets_panel_has_owner_scoped_filter_and_navigation_controls(self):
        source = SETS_MODULE.read_text(encoding="utf-8")
        self.assertIn("_sets_keyboard", source)
        self.assertIn("sets_navigation_callback", source)
        self.assertIn('getattr(query, "from_user", None)', source)
        self.assertIn("_set_progress_bar", source)
        self.assertIn('"Open collection"', source)


class SetsDashboardRenderTests(unittest.IsolatedAsyncioTestCase):
    async def test_structural_paragraphs_survive_rich_and_native_rendering(self):
        names = ["Genshin Impact", "My Hero Academia", "One Piece", "Dragon <Ball> & Co"]
        user = {"characters": [{"id": str(i), "anime": name} for i, name in enumerate(names)]}
        caption, _ = await _load_dashboard_page(user, {name: 2 for name in names})
        converter = _load_real_rich_converter()
        rich = converter["_beautify"](caption)
        native = converter["_rich_html_to_tg_html"](caption)[0]

        self.assertEqual(rich.count("<p>"), 12)  # two summary, eight set lines, page and reward
        self.assertIn("<p><b>Genshin Impact</b></p>", rich)
        self.assertIn("<p><b>My Hero Academia</b></p>", rich)
        self.assertIn("Dragon &lt;Ball&gt; &amp; Co", rich)
        self.assertIn("</p><p><b>My Hero Academia</b>", rich)
        self.assertIn("Genshin Impact</b>\n<code>", native)
        self.assertIn("50%\n<b>My Hero Academia</b>", native)
        self.assertNotIn("<p>", native)
        self.assertNotIn("<Ball>", rich)

    async def test_empty_views_and_long_titles_remain_bounded(self):
        long_name = "A" * 500
        user = {"characters": [{"id": "1", "anime": long_name}]}
        caption, _ = await _load_dashboard_page(user, {long_name: 2}, "progress")
        self.assertIn("A" * 79 + "…", caption)
        self.assertNotIn("A" * 80, caption)
        completed, _ = await _load_dashboard_page(user, {long_name: 2}, "completed")
        self.assertIn("<p>No completed sets yet.", completed)
        self.assertIn("Completed · Page 1/1", completed)

    async def test_paginated_dashboard_renders_summary_badges_and_set_progress(self):
        characters = [{"id": "only", "anime": f"Show {index}"} for index in range(6)]
        user = {"characters": characters, "anime_sets_completed": ["Show 0"]}
        catalog = {f"Show {index}": 1 if index == 0 else 2 for index in range(6)}

        caption, keyboard = await _load_dashboard_page(user, catalog, "all", 1)
        self.assertIn("Sets complete</b> · <code>1/6", caption)
        self.assertIn("All sets · Page 2/2", caption)
        self.assertIn("Show 4", caption)
        self.assertIn("Show 5", caption)
        self.assertNotIn("Show 1", caption)
        self.assertTrue(any(button.text == "Previous" for button in keyboard.inline_keyboard[1]))

        completed, _keyboard = await _load_dashboard_page(user, catalog, "completed", 0)
        self.assertIn("<p><b>Show 0</b></p>", completed)
        self.assertIn("Badge earned", completed)
        self.assertIn("+2,500 coins", completed)


class SetCompletionWiringTests(unittest.TestCase):
    def test_guess_awards_atomically_after_the_catch(self):
        source = GUESS.read_text(encoding="utf-8")
        self.assertIn("apply_set_completion", source)
        # award happens after the catch is stored (characters include the catch)
        self.assertIn("after_catch", source)
        # one-time payout via $addToSet guard against double-awarding
        unit_source = UNIT.read_text(encoding="utf-8")
        self.assertIn('"$addToSet": {"anime_sets_completed": anime}', unit_source)
        self.assertIn('"anime_sets_completed": {"$ne": anime}', unit_source)

    def test_sets_command_registered_and_shows_progress(self):
        source = SETS_MODULE.read_text(encoding="utf-8")
        self.assertIn('filters.command(["sets"', source)
        self.assertIn("collection", source)  # collection view button

    def test_profile_reports_completed_sets(self):
        source = STATS.read_text(encoding="utf-8")
        self.assertIn('"sets_completed": sets_completed', source)
        self.assertIn("/sets", source)


if __name__ == "__main__":
    unittest.main()

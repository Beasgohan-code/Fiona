"""Pin the real-<table> upgrade of the shared table helper and its plain-lane fallback."""
import ast
import html
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RICH_UI = ROOT / "waifu/aoiwaifu/unit/rich_ui.py"
RICH_MSG = ROOT / "music/AoiMusic/utils/rich_msg.py"


def _load_rich_table():
    tree = ast.parse(RICH_UI.read_text(encoding="utf-8"))
    fn = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "rich_table"
    )
    namespace = {"rich_esc": lambda s: html.escape(str(s), quote=True)}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(RICH_UI), "exec"), namespace)
    return namespace["rich_table"]


def _load_table_fallback():
    tree = ast.parse(RICH_MSG.read_text(encoding="utf-8"))
    names = {"_TABLE_RE", "_TR_RE", "_TD_RE"}
    nodes = [
        node for node in tree.body
        if (isinstance(node, ast.FunctionDef) and node.name == "_table_to_lines")
        or (isinstance(node, ast.Assign)
            and any(getattr(target, "id", None) in names for target in node.targets))
    ]
    namespace = {"re": __import__("re")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(RICH_MSG), "exec"), namespace)
    return namespace["_table_to_lines"], namespace["_TABLE_RE"]


class RichTableTests(unittest.TestCase):
    def test_emits_real_table_with_thead_and_escaped_headers(self):
        rich_table = _load_rich_table()
        out = rich_table(
            ("RANK", "NAME & CO"),
            [("🥇", "<b>A</b>", "<b>1</b>"), ("🥈", "<b>B</b>", "<b>2</b>")],
        )
        self.assertTrue(out.startswith("<table><thead><tr>"))
        self.assertIn("<th>RANK</th>", out)
        self.assertIn("<th>NAME &amp; CO</th>", out)
        self.assertIn("<tbody>", out)
        self.assertIn("<tr><td>🥇</td><td><b>A</b></td><td><b>1</b></td></tr>", out)
        self.assertIn("<tr><td>🥈</td><td><b>B</b></td><td><b>2</b></td></tr>", out)

    def test_plain_lane_fallback_rewrites_table_to_compact_lines(self):
        rich_table = _load_rich_table()
        table_to_lines, table_re = _load_table_fallback()
        html_doc = rich_table(
            ("RANK", "NAME", "SCORE"),
            [("🥇", "<b>Luffy</b>", "<b>1,234</b>"), ("🥈", "<b>Zoro</b>", "<b>1,100</b>")],
        )
        lines = table_to_lines(table_re.search(html_doc))
        self.assertEqual(
            lines.strip(),
            "<b>RANK · NAME · SCORE</b>\n"
            "🥇 · <b>Luffy</b> · <b>1,234</b>\n"
            "🥈 · <b>Zoro</b> · <b>1,100</b>",
        )

    def test_plain_lane_fallback_collapses_multi_line_cells(self):
        import re as _re
        table_to_lines, table_re = _load_table_fallback()
        doc = (
            "<table><thead><tr><th>RARITY</th><th>COUNT</th></tr></thead>"
            "<tbody><tr><td>🎥 AMV</td><td><b>12</b><br><code>★●●◦◦◦◦◦</code></td></tr></tbody>"
            "</table>"
        )
        # the shared converter rewrites <br> to \n before table rewriting runs
        doc = _re.sub(r"<br\s*/?>", "\n", doc, flags=_re.IGNORECASE)
        lines = table_to_lines(table_re.search(doc))
        self.assertIn("🎥 AMV · <b>12</b> <code>★●●◦◦◦◦◦</code>", lines)
        self.assertNotIn("\n\n", lines)

    def test_rich_table_backs_top_and_rarities(self):
        board = (ROOT / "waifu/aoiwaifu/modules/leaderboard.py").read_text(encoding="utf-8")
        self.assertIn("rich_table(", board)
        rarity = (ROOT / "waifu/aoiwaifu/modules/rarity.py").read_text(encoding="utf-8")
        self.assertIn("rich_table(", rarity)


if __name__ == "__main__":
    unittest.main()


class RichEditFallbackTests(unittest.TestCase):
    """The 'Find collectors' caption never updated: rich edits were gated on a
    send-time is_photo cache miss, and rich messages have neither a native
    caption nor plain text. The rich lane must be attempted whenever the HTML
    carries rich tags."""

    def test_rich_edit_is_attempted_regardless_of_photo_cache(self):
        source = (ROOT / "music/AoiMusic/utils/rich_msg.py").read_text(encoding="utf-8")
        gate = 'if not is_photo and raw_html and _RICH_TAGS_RE.search(raw_html):'
        self.assertNotIn(gate, source)  # stale cache must not skip the rich edit
        self.assertIn("if raw_html and _RICH_TAGS_RE.search(raw_html):", source)

    def test_harem_keyboard_has_no_refresh_button(self):
        source = (ROOT / "waifu/aoiwaifu/modules/harem.py").read_text(encoding="utf-8")
        self.assertNotIn("callback_data=f'harem_refresh:", source)
        # stale-card handler is intentionally kept so old buttons still respond
        self.assertIn("^harem_refresh:", source)

    def test_collectors_falls_back_to_a_reply_when_edit_fails(self):
        source = (ROOT / "waifu/aoiwaifu/modules/check.py").read_text(encoding="utf-8")
        self.assertIn("reply_panel(callback_query.message, caption)", source)

    def test_rich_lanes_forward_the_callers_reply_markup(self):
        source = RICH_MSG.read_text(encoding="utf-8")
        # caller keyboard captured before tg-button extraction merges tag buttons
        self.assertEqual(source.count("caller_markup = reply_markup"), 2)
        # both send and edit rich lanes receive it (rich messages carry keyboards)
        self.assertIn("reply_markup=caller_markup", source)
        self.assertIn("_edit_rich_message(chat_id, message_id, raw_html, caller_markup)", source)
        # rich API calls only pass reply_markup when one is provided
        self.assertEqual(source.count('kw = {"reply_markup": reply_markup} if reply_markup is not None else {}'), 2)

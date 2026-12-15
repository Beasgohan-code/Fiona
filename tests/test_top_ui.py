"""Pin the /top leaderboard UI upgrade: per-tab personal standing,
above-the-table placement, and safe row rendering."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RANK = ROOT / "waifu/aoiwaifu/modules/rank.py"


def _load():
    src = RANK.read_text(encoding="utf-8")
    tree = ast.parse(src)
    keep = {"_medal", "_bounded_name", "rank_row", "_standing_line", "_standing_callout", "_rank_table", "_personal_line"}
    namespace = {
        "html": __import__("html"),
        "rich_table": lambda headers, rows: f"<table>{headers}|{rows}</table>",
    }
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in keep:
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(RANK), "exec"), namespace)
    return namespace


H = _load()


class StandingLineTests(unittest.TestCase):
    def test_top_ten_celebration(self):
        line = H["_standing_line"]((1234, 4, 1000), "💠", "cards")
        self.assertIn("top 10", line)
        self.assertIn("1,234", line)

    def test_regular_rank_line(self):
        line = H["_standing_line"]((50, 123, 1000), "💰", "coins")
        self.assertIn("#123", line)
        self.assertIn("1,000", line)
        self.assertIn("50", line)

    def test_no_standing_returns_empty(self):
        self.assertEqual(H["_standing_line"](None, "💠", "cards"), "")

    def test_callout_wraps_line_in_a_blockquote(self):
        block = H["_standing_callout"]((50, 123, 1000), "⭐", "stars")
        self.assertTrue(block.startswith("<blockquote>"))
        self.assertIn("</blockquote>", block)
        self.assertEqual(H["_standing_callout"](None, "⭐", "stars"), "")


class RowRenderingTests(unittest.TestCase):
    def test_rank_row_escapes_html(self):
        _, name_cell, _ = H["rank_row"](1, "<b>evil</b>", "10")
        self.assertNotIn("<b>evil", name_cell)
        self.assertIn("&lt;b&gt;evil&lt;/b&gt;", name_cell)

    def test_rank_row_you_marker(self):
        _, name_cell, _ = H["rank_row"](3, "You", "10", you=True)
        self.assertIn("(you)", name_cell)


class SourcePinTests(unittest.TestCase):
    def setUp(self):
        self.src = RANK.read_text(encoding="utf-8")

    def test_every_metric_tab_renders_a_personal_standing(self):
        self.assertIn("_personal_metric(highlight_id, blocked, 'characters')", self.src)
        self.assertIn("_personal_metric(highlight, blocked_ids, 'balance')", self.src)
        self.assertIn("_personal_metric(highlight, blocked_ids, 'tokens')", self.src)
        self.assertIn("_personal_metric(highlight, blocked_ids, 'amv')", self.src)

    def test_standing_callout_sits_above_the_table(self):
        body = self.src[self.src.index("async def _collector_caption"):self.src.index("@Client.on_message")]
        self.assertLess(body.index("_standing_callout"), body.index("_rank_table(rows"))

    def test_groups_tab_stays_userless_but_styled(self):
        groups = self.src[self.src.index("async def top_group_callback"):self.src.index("async def mtop_callback")]
        self.assertIn("leaderboard_header('GROUP LEADERBOARD'", groups)
        self.assertNotIn("_personal_metric", groups)


if __name__ == "__main__":
    unittest.main()

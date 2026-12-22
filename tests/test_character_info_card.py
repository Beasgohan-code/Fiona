"""Pin the shared Summon-style premium character card markup."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RICH_UI = ROOT / "waifu/aoiwaifu/unit/rich_ui.py"

_KEEP = re.compile(
    r"(<a\s+[^>]*>|</a>|<b>|</b>|<i>|</i>|<code>|</code>|<blockquote>|</blockquote>|<br\s*/?>)"
)


def _rich_esc(text):
    out, last = [], 0
    s = str(text)
    for m in _KEEP.finditer(s):
        out.append(s[last:m.start()].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        out.append(m.group(0))
        last = m.end()
    out.append(s[last:].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return "".join(out)


def _pe(key, fallback=None):
    return f'<tg-emoji emoji-id="{key}">{fallback or key}</tg-emoji>'


def load_card():
    tree = ast.parse(RICH_UI.read_text(encoding="utf-8"))
    fn = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "character_info_card"
    )
    namespace = {"rich_esc": _rich_esc, "pe": _pe, "rarity_premium_html": _rich_esc}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(RICH_UI), "exec"), namespace)
    return namespace["character_info_card"]


class CharacterInfoCardTests(unittest.TestCase):
    def test_heading_is_h4_title_case_with_icon(self):
        card = load_card()("Beast Gohan", "Dragon Ball", "🎥 AMV Edition", "01",
                           heading="Character Info", heading_icon="🔍")
        first_line = card.splitlines()[0]
        self.assertEqual(first_line, "<h4>🔍 Character Info</h4>")
        self.assertNotIn("𝗖", first_line)  # no sans-bold glyphs

    def test_premium_line_icons_and_monospace_id(self):
        card = load_card()("Beast Gohan", "Dragon Ball", "🎥 AMV Edition", "01",
                           heading="Waifu Character Card", heading_icon="🎴")
        self.assertIn('<tg-emoji emoji-id="USER">', card)
        self.assertIn('<tg-emoji emoji-id="SPARKLES_AI">', card)
        self.assertIn('<tg-emoji emoji-id="GRID">', card)
        self.assertIn("🆔" if False else "<code>#01</code>", card)
        self.assertIn("<b>Beast Gohan</b>", card)
        self.assertIn("<b>🎥 AMV Edition</b>", card)
        self.assertIn("<blockquote>", card)

    def test_collector_line_is_opt_in_with_count_chip(self):
        card = load_card()("Beast Gohan", "Dragon Ball", "🎥 AMV Edition", "01",
                           heading="Waifu Character Card", heading_icon="🎴",
                           collector=(111, "BEAST.GOHAN", 2))
        self.assertIn('<tg-emoji emoji-id="CROWN_OWNER">', card)
        self.assertIn("tg://user?id=111", card)
        self.assertIn("<code>×2</code>", card)
        plain = load_card()("Beast Gohan", "Dragon Ball", "🎥 AMV Edition", "01",
                            heading="Waifu Character Card", heading_icon="🎴")
        self.assertNotIn("Collector", plain)

    def test_user_content_is_escaped_and_extras_are_trusted(self):
        card = load_card()("<Bulma> & Co", "Dragon & Ball", "🔵 Rare", "07",
                           heading="Character Info", heading_icon="🔍",
                           extra_lines=["<b>Trusted</b> · yes"])
        self.assertIn("&lt;Bulma&gt; &amp; Co", card)
        self.assertIn("Dragon &amp; Ball", card)
        self.assertIn("<b>Trusted</b> · yes", card)


if __name__ == "__main__":
    unittest.main()

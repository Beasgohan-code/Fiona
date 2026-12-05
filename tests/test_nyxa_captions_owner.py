"""Pin the start-group caption redesign and the owner-panel blockquote style.

The /start group message (start_group_caption) must present its two body
sections as normal <blockquote>s, keep {group_title}, and mix premium-capable
glyphs (✨🌸✦ — upgraded to premium custom emoji by premium_text at send) with
normal unicode emoji (🎴). The owner panel renders its doc bodies and the
home legend inside normal blockquotes the same way.
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGS = ROOT / "waifu/aoiwaifu/langs"
START = ROOT / "waifu/aoiwaifu/modules/start.py"
OWNER = ROOT / "waifu/aoiwaifu/modules/owner.py"


class StartGroupCaptionTests(unittest.TestCase):
    def setUp(self):
        self.locales = {}
        for path in sorted(LANGS.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            self.locales[path.stem] = data["start_group_caption"]

    def test_all_locales_have_the_redesigned_shape(self):
        self.assertGreaterEqual(len(self.locales), 23)
        for code, caption in self.locales.items():
            with self.subTest(locale=code):
                self.assertEqual(caption.count("<blockquote>"), 2, code)
                self.assertEqual(caption.count("</blockquote>"), 2, code)
                self.assertIn("{group_title}", caption)
                # Premium-capable sparkle in the intro, normal-unicode accents in the body.
                self.assertIn("✨", caption)
                self.assertIn("🎴", caption)
                # Header stays the classic bloom line.
                self.assertIn("🌸 Nyxa", caption)

    def test_start_sends_caption_through_premium_text(self):
        src = START.read_text(encoding="utf-8")
        send_fn = src.split("async def send_media_message(", 1)[1].split("\nasync def ", 1)[0]
        # premium_text upgrades known glyphs to premium custom emojis for all sends.
        self.assertIn("caption = premium_text(caption)", send_fn)


class OwnerPanelBlockquoteTests(unittest.TestCase):
    def setUp(self):
        self.src = OWNER.read_text(encoding="utf-8")

    def test_page_doc_bodies_are_blockquoted(self):
        self.assertIn('f"<blockquote>{body}</blockquote>"', self.src)

    def test_home_legend_is_blockquoted(self):
        self.assertIn("<blockquote>🟢 <code>green</code>", self.src)
        self.assertIn("</blockquote>", self.src)

    def test_owner_panel_still_renders_rich_cards(self):
        # premium upgrade lane intact
        self.assertIn("premium_text(text)", self.src)
        self.assertIn('rich_card(title, f"<blockquote>', self.src)


if __name__ == "__main__":
    unittest.main()

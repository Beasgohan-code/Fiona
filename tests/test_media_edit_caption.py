"""Pin the shop/profile media-edit path: rich captions must be converted to
native Telegram HTML before hitting Bot API edit calls."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOP = ROOT / "waifu/aoiwaifu/modules/shop.py"
STATS = ROOT / "waifu/aoiwaifu/modules/stats.py"
RICH_MSG = ROOT / "music/AoiMusic/utils/rich_msg.py"
RICH_UI = ROOT / "waifu/aoiwaifu/unit/rich_ui.py"


class ShopEditFlowTests(unittest.TestCase):
    def test_edit_media_converts_caption_before_sending(self):
        source = SHOP.read_text(encoding="utf-8")
        self.assertIn("caption = _native_caption(premium_text(caption))", source)
        # conversion happens before the InputMedia* construction, not after
        self.assertLess(
            source.index("caption = _native_caption(premium_text(caption))"),
            source.index("InputMediaVideo("),
        )
        self.assertLess(source.index("caption = _native_caption(premium_text(caption))"), source.index("InputMediaPhoto("))

    def test_edit_failures_are_logged_not_swallowed(self):
        source = SHOP.read_text(encoding="utf-8")
        idx = source.index("async def _edit_shop_message_media")
        end = source.index("@app.on_message(filters.command(['shop'", idx)
        block = source[idx:end]
        self.assertIn("logger.warning(\"shop card media edit failed", block)
        self.assertIn("logger.warning(\"shop card caption edit failed", block)
        self.assertNotIn("except Exception:\n            pass", block)
        self.assertIn("return False", block)

    def test_no_media_fallback_caption_is_converted_too(self):
        source = SHOP.read_text(encoding="utf-8")
        idx = source.index("No valid media URL")
        self.assertIn("_native_caption(premium_text(", source[idx - 300:idx + 100])

    def test_profile_refresh_edit_media_converts_caption(self):
        source = STATS.read_text(encoding="utf-8")
        self.assertIn("caption=_native_caption(caption)", source)


class NativeCaptionCodecTests(unittest.TestCase):
    def test_converter_keys_exist_and_cover_card_structure(self):
        source = RICH_MSG.read_text(encoding="utf-8")
        self.assertIn("def _rich_html_to_tg_html(", source)
        # h4/h… become <b>…</b>\n ; <br> becomes newline ; p resolves to newline
        self.assertIn('<h[1-6]\\b[^>]*>", "<b>"', source)
        self.assertIn('</h[1-6]>", "</b>\\n"', source)
        self.assertIn('<br\\s*/?>", "\\n"', source)
        self.assertIn('<p\\b[^>]*>", ""', source)
        # premium <tg-emoji> becomes standard <emoji id>
        self.assertIn('r\'<emoji id="\\1">\'', source)

    def test_native_caption_is_exposed_for_native_lanes(self):
        source = RICH_UI.read_text(encoding="utf-8")
        self.assertIn("def _native_caption(", source)
        self.assertIn("def _plain_text(", source)


if __name__ == "__main__":
    unittest.main()

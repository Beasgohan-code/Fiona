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


class MediaCaptionEditFixTests(unittest.TestCase):
    """Follow-up to the /check Find-collectors bug: media messages can only
    have their caption edited — the rich/text lane blanked it entirely."""

    def test_shared_media_caption_helper_exists(self):
        src = RICH_UI.read_text(encoding="utf-8")
        self.assertIn("async def edit_media_caption(", src)
        block = src[src.index("async def edit_media_caption"):src.index("async def edit_panel", src.index("async def edit_media_caption"))]
        # Native Telegram HTML, caption first, then text fallback — never the rich lane.
        self.assertIn("_native_caption(premium_text(", block)
        self.assertLess(block.index("edit_caption"), block.index("edit_text"))
        self.assertNotIn("edit_rich", block)

    def test_check_find_collectors_uses_media_first_edit_before_rich_fallback(self):
        src = (ROOT / "waifu" / "aoiwaifu" / "modules" / "check.py").read_text(encoding="utf-8")
        start = src.index("inline_message_id = getattr(callback_query")
        branch = src[start:src.index("if edited:", start)]
        self.assertIn("edit_media_caption(msg, inline_caption)", branch)
        # Media-first edit happens before the rich-lane fallback.
        self.assertLess(branch.index("edit_media_caption(msg"), branch.index("edit_panel("))
        # Compact card-style markup for the media caption (inline_caption), not the rich showcase panel.
        self.assertIn("_native_caption", RICH_UI.read_text(encoding="utf-8"))

    def test_gift_media_cards_use_media_caption_edit(self):
        src = (ROOT / "waifu" / "aoiwaifu" / "modules" / "gift.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(src.count("edit_media_caption(msg,"), 2)
        self.assertIn("getattr(msg, 'video'", src)

    def test_media_caption_edit_falls_back_to_plain_text_lane(self):
        src = RICH_UI.read_text(encoding="utf-8")
        block = src[src.index("async def edit_media_caption"):src.index("async def edit_panel", src.index("async def edit_media_caption"))]
        self.assertIn("message.edit_text(", block)
        self.assertIn("disable_web_page_preview=True", block)


class MediaSendRetryTests(unittest.TestCase):
    def test_video_send_retries_with_disabled_parse_before_dropping_media(self):
        src = RICH_UI.read_text(encoding="utf-8")
        start = src.index('if media_url and kind in ("video", "gif"):')
        block = src[start:src.index("# photo or unknown kind", start)]
        # Native send → DISABLED-parse retry with tag-free caption → only then a text-only reply.
        first = block.index("return await method(**media_arg, **fallback_kwargs)")
        retry = block.index("parse_mode=ParseMode.DISABLED,")
        fallback = block.index("message.reply_text(")
        self.assertLess(first, retry)
        self.assertLess(retry, fallback)

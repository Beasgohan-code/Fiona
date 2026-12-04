"""Pin the redesigned /pinfo card: photo banner with a panel fallback, a
remaining-time progress bar, an all-tiers comparison table, a buy/extend
shortcut that opens the real tier picker, and an expired state distinct
from never-premium."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKET = ROOT / "waifu" / "aoiwaifu" / "modules" / "market.py"


def _fn_src(src: str, name: str, kind: str = "async def") -> str:
    start = src.index(f"{kind} {name}(")
    end = len(src)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        nxt = src.find(marker, start + 1)
        if nxt != -1 and nxt < end:
            end = nxt
    return src[start:end]


class PinfoUiTests(unittest.TestCase):
    def setUp(self):
        self.src = MARKET.read_text(encoding="utf-8")

    def test_photo_banner_with_panel_fallback(self):
        body = _fn_src(self.src, "pinfo_command")
        self.assertIn("reply_photo_panel(", body)
        self.assertIn("photo=MARKET_IMAGE_URL", body)
        # A bad/missing image must fall back to the text panel, never raise.
        self.assertIn("except Exception:", body)
        self.assertIn("await reply_panel(", body)

    def test_active_card_shows_progress_bar_and_own_tier_marked(self):
        body = _fn_src(self.src, "pinfo_command")
        self.assertIn("_progress_bar(remaining)", body)
        self.assertIn("_tier_table(premium_tiers.normalize_tier(tier))", body)
        bar = _fn_src(self.src, "_progress_bar", kind="def")
        self.assertIn("🟩", bar)
        self.assertIn("⬛", bar)
        self.assertIn("PURCHASE_DAYS", bar)

    def test_tier_table_covers_all_tiers(self):
        body = _fn_src(self.src, "_tier_table", kind="def")
        self.assertIn("premium_tiers.TIER_ORDER", body)
        self.assertIn("rich_table(", body)
        self.assertIn("👉 ", body)

    def test_expired_is_distinct_from_never_premium(self):
        body = _fn_src(self.src, "pinfo_command")
        self.assertIn("elif until:", body)
        self.assertIn("<b>Expired</b>", body)
        self.assertIn("<b>Not active</b>", body)

    def test_buy_extend_button_only_on_own_card(self):
        body = _fn_src(self.src, "_pinfo_keyboard", kind="def")
        self.assertIn("if not self_view:", body)
        self.assertIn('callback_data="pinfo:buy"', body)
        self.assertIn("Extend Premium", body)
        self.assertIn("Buy Premium", body)

    def test_buy_callback_opens_the_real_picker(self):
        self.assertIn('@Client.on_callback_query(filters.regex(r"^pinfo:buy$"))', self.src)
        body = _fn_src(self.src, "pinfo_buy_callback")
        self.assertIn("_picker_card()", body)
        self.assertIn("_picker_keyboard()", body)
        self.assertIn("from aoiwaifu.modules.buypremium import _picker_card, _picker_keyboard", self.src)

    def test_no_direct_reply_text_in_pinfo_handlers(self):
        for name in ("pinfo_command", "pinfo_buy_callback"):
            body = _fn_src(self.src, name)
            self.assertNotIn("message.reply_text", body)
            self.assertNotIn("callback_query.message.reply_text", body)


if __name__ == "__main__":
    unittest.main()

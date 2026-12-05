"""Pin the /balance wallet upgrade: exchange/bio hints, safe action buttons,
and idempotent durable /pay transfers."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BALANCE_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "balance.py"
BIO_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "bio.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    ends = [p for p in (src.find("\n@", start), src.find("\nasync def ", start)) if p != -1]
    end = min(ends) if ends else len(src)
    return src[start:end]


class WalletPanelTests(unittest.TestCase):
    def setUp(self):
        self.src = BALANCE_SRC.read_text(encoding="utf-8")

    def test_wallet_card_shows_exchange_and_bio_hints(self):
        body = self.src[self.src.index("async def _wallet_panel"):self.src.index("@app.on_message(filters.command([\"balance\"")]
        self.assertIn("/exchange", body)
        self.assertIn("/bio", body)
        self.assertIn("STARS_PER_COIN", body)

    def test_exchange_card_uses_table_not_wall_of_text(self):
        start = self.src.index("def _exchange_card")
        end = self.src.index("@app.on_message", start)
        body = self.src[start:end]
        self.assertIn("<blockquote>", body)
        self.assertIn("<b>💱 STARS → COINS</b>", body)
        self.assertNotIn("rich_table", body)
        self.assertNotIn("rich_heading", body)
        self.assertNotIn("&lt;stars&gt;", self.src)  # the double-escaped artefact must not return

    def test_wallet_keyboard_uses_valid_emoji_keys(self):
        body = self.src[self.src.index("def _wallet_keyboard"):self.src.index("async def _wallet_panel")]
        for key in ("COIN", "STAR"):
            self.assertIn(f'emoji="{key}"', body)
        # Raw unicode emoji icons would render as plain buttons — don't reintroduce them.
        self.assertNotIn('emoji="💱"', body)
        self.assertNotIn('emoji="💫"', body)

    def test_callbacks_are_owner_gated_before_edit(self):
        body = _fn(self.src, "wallet_panel_callback")
        self.assertIn("show_alert=True", body)
        # The owner gate precedes any edit_panel on the tapper's message.
        self.assertLess(body.index("!= target_user_id"), body.index("edit_panel"))

    def test_bio_callback_uses_shared_rich_card(self):
        self.assertIn("bio_bonus_card", self.src)
        bio = BIO_SRC.read_text(encoding="utf-8")
        self.assertIn("def bio_bonus_card", bio)
        self.assertIn("<b>💫 BIO BONUS</b>", bio)
        self.assertIn("<blockquote>{steps}</blockquote>", bio)
        start = bio.index("def bio_bonus_card")
        end = bio.index("async def _get_bot_username", start)
        fn_body = bio[start:end]
        self.assertNotIn("rich_heading", fn_body)
        self.assertNotIn("rich_quote", fn_body)


class PayTransferTests(unittest.TestCase):
    def setUp(self):
        self.src = BALANCE_SRC.read_text(encoding="utf-8")

    def test_pay_uses_a_stable_durable_transfer_key(self):
        body = _fn(self.src, "pay")
        self.assertIn("_store_economy.create_wallet_transfer", body)
        self.assertIn('f"pay:{sender_id}:{int(message.chat.id)}:{int(message.id)}"', body)
        self.assertNotIn("Pay rollback", body)

    def test_uncertain_transfer_is_left_for_recovery_not_submitted_twice(self):
        body = _fn(self.src, "pay")
        self.assertIn("Payment %s remains pending", body)
        self.assertIn("do not submit it again", body)
        self.assertIn("pay_in_flight.discard(sender_id)", body)


if __name__ == "__main__":
    unittest.main()

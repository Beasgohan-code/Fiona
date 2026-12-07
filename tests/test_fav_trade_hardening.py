"""Pin the /trade and /fav hardening: claim-before-await trade processing,
owner-gated cancellation, and underscore-safe fav callback parsing."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRADE_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "trade.py"
FAV_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "fav.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    ends = [p for p in (src.find("\n@", start),) if p != -1]
    end = min(ends) if ends else len(src)
    return src[start:end]


class TradeClaimTests(unittest.TestCase):
    def setUp(self):
        self.src = TRADE_SRC.read_text(encoding="utf-8")

    def _on_trade_callback(self):
        return _fn(self.src, "on_trade_callback")

    def test_confirm_claims_before_any_await(self):
        body = self._on_trade_callback()
        recipient_check = body.index("user_id != trade['receiver_id']")
        claim = body.index("trade['processed'] = True", recipient_check)
        # The non-recipient path returns before reaching the claim,
        release_return = body.index("return", recipient_check)
        self.assertLess(release_return, claim)
        # ...and once authorized, the claim is synchronous (no awaits between
        # the rejection branch's return and the claim).
        self.assertNotIn("await ", body[release_return:claim])

    def test_confirm_rejects_non_recipient_before_claiming(self):
        body = self._on_trade_callback()
        recipient_check = body.index("user_id != trade['receiver_id']")
        claim = body.index("trade['processed'] = True", recipient_check)
        self.assertLess(recipient_check, claim)

    def test_cancel_rejects_non_participants_before_claiming(self):
        body = self._on_trade_callback()
        cancel = body.index("data.startswith('cancel_trade_')")
        participant_check = body.index("user_id not in [trade['sender_id'], trade['receiver_id']]", cancel)
        claim = body.index("trade['processed'] = True", participant_check)
        self.assertLess(participant_check, claim)
        release_return = body.index("return", participant_check)
        self.assertLess(release_return, claim)
        self.assertNotIn("await ", body[release_return:claim])

    def test_no_bare_del_of_pending_trades(self):
        self.assertNotIn("del pending_trades[trade_id]", self.src)
        self.assertIn("pending_trades.pop(trade_id, None)", self.src)

    def test_blocklist_cancel_releases_locks(self):
        body = self._on_trade_callback()
        blocklist = body.index("blocklisted.', lang), show_alert=True)")
        section = body[blocklist:blocklist + 400]
        self.assertIn("lock", section)
        self.assertIn("pop(trade_id", section)


class FavCallbackTests(unittest.TestCase):
    def setUp(self):
        self.src = FAV_SRC.read_text(encoding="utf-8")

    def test_fav_yes_parses_uid_from_the_end(self):
        body = _fn(self.src, "fav_yes")
        self.assertIn("rpartition('_')", body)
        self.assertNotIn("parts = callback_query.data.split('_')", body)

    def test_fav_no_button_carries_owner_id(self):
        self.assertIn("fav_no_{user_id}", self.src)

    def test_fav_no_is_owner_gated(self):
        body = _fn(self.src, "fav_no")
        self.assertIn("from_user", body)
        self.assertIn("fav_no_", body)


if __name__ == "__main__":
    unittest.main()

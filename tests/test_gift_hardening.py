"""Pin /gift hardening: synchronous claim before any await, receiver-credit
rollback to the sender on failure, pending entry always popped."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIFT_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "gift.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    ends = [p for p in (src.find("\n@", start), src.find("\nasync def ", start)) if p != -1]
    end = min(ends) if ends else len(src)
    return src[start:end]


class GiftClaimTests(unittest.TestCase):
    def setUp(self):
        self.src = GIFT_SRC.read_text(encoding="utf-8")

    def test_claim_precedes_first_await(self):
        body = _fn(self.src, "on_callback_query")
        confirm = body.index("confirm_gift")
        claim = body.index("gift_item['processed'] = True", confirm)
        transfer_await = body.index("client.get_users", confirm)
        # The synchronous claim precedes the first transfer-path call, so a
        # concurrent double tap bails at the processed guard above the claim.
        self.assertLess(claim, transfer_await)

    def test_processed_check_precedes_claim(self):
        body = _fn(self.src, "on_callback_query")
        check = body.index("if gift_item['processed']")
        claim = body.index("gift_item['processed'] = True", check)
        self.assertLess(check, claim)

    def test_receiver_credit_has_rollback(self):
        body = _fn(self.src, "on_callback_query")
        self.assertIn("rolling back sender", body)
        rollback = body.index("rolling back sender")
        section = body[rollback:rollback + 1000]
        # Rollback restores the pre-debit character list.
        self.assertIn("sender_characters_before", section)
        # The gift entry is popped on failure — never silently stuck.
        self.assertIn("pending_gifts.pop", section)

    def test_pre_debit_snapshot_kept(self):
        body = _fn(self.src, "on_callback_query")
        self.assertIn("sender_characters_before = list(sender_characters)", body)


if __name__ == "__main__":
    unittest.main()

"""Pin the referral hardening: card-owner gating on history/refresh callbacks
and an atomic $setOnInsert claim so a referred user can never be double-paid."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERRAL_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "referral.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    ends = [p for p in (src.find("\n@app.", start), src.find("\nasync def ", start)) if p != -1]
    end = min(ends) if ends else len(src)
    return src[start:end]


class ReferralPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.src = REFERRAL_SRC.read_text(encoding="utf-8")

    def test_refresh_callback_is_owner_only(self):
        body = _fn(self.src, "refer_refresh_callback")
        self.assertIn("from_user", body)
        self.assertIn("target_user_id", body)
        # The gate must run before any state read or panel edit.
        self.assertLess(body.index("from_user"), body.index("user_collection"))
        self.assertIn("show_alert=True", body)

    def test_history_callback_is_owner_only(self):
        body = _fn(self.src, "refer_list_callback")
        self.assertIn("from_user", body)
        self.assertIn("target_user_id", body)
        self.assertLess(body.index("from_user"), body.index("referrals_collection"))
        self.assertIn("show_alert=True", body)

    def test_claim_is_atomic_upsert(self):
        body = _fn(self.src, "process_referral")
        self.assertIn("$setOnInsert", body)
        self.assertIn("upsert=True", body)
        self.assertIn("upserted_id", body)
        # No check-then-act insert left in the payout path.
        self.assertNotIn("insert_one", body)
        self.assertNotIn("find_one({'referred_id'", body)

    def test_unique_index_on_referred_id_attempted(self):
        self.assertRegex(self.src, r"create_index\(\s*['\"]referred_id['\"][^)]*unique=True")
        self.assertIn("partialFilterExpression", self.src)


if __name__ == "__main__":
    unittest.main()

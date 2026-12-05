"""Pin /reftop: aggregation over the referrals log, top-10 table, empty state."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFTOP = ROOT / "waifu" / "aoiwaifu" / "modules" / "reftop.py"


class ReftopTests(unittest.TestCase):
    def setUp(self):
        self.src = REFTOP.read_text(encoding="utf-8")

    def test_command_registered(self):
        self.assertIn('filters.command(["reftop"])', self.src)

    def test_aggregates_by_referrer(self):
        self.assertIn('"$group": {"_id": "$referrer_id", "count": {"$sum": 1}}', self.src)
        self.assertIn('"$sort": {"count": -1, "_id": 1}', self.src)
        self.assertIn("TOP_N = 10", self.src)

    def test_excludes_void_rows_and_blocklisted_referrers_and_dedupes_legacy_invites(self):
        self.assertIn('{"$match": {"void": {"$ne": True}}}', self.src)
        self.assertIn('{"$match": {"referrer_id": {"$nin": sorted(blocked)}}}', self.src)
        self.assertIn('{"$group": {"_id": "$referred_id", "referrer_id": {"$first": "$referrer_id"}}}', self.src)
        self.assertIn('"$convert": {"input": f"${key}", "to": "long"', self.src)

    def test_uses_shared_referrals_collection(self):
        self.assertIn("from aoiwaifu.modules.referral import referrals_collection", self.src)

    def test_empty_state_and_table(self):
        self.assertIn("No referrals yet", self.src)
        self.assertIn("rich_table(", self.src)

    def test_no_direct_reply_text(self):
        self.assertNotIn("message.reply_text", self.src)


if __name__ == "__main__":
    unittest.main()

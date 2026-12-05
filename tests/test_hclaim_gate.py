"""Pin the atomic /hclaim claim: quota gate + character grant are a single
conditional Mongo write, in both same-day and rollover branches."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "hclaim.py"


class ClaimGateTests(unittest.TestCase):
    def setUp(self):
        self.src = SRC.read_text(encoding="utf-8")

    def test_same_day_branch_is_conditional_on_quota(self):
        self.assertIn("'daily_claim_date': today_str, 'daily_claim_count': {'$lt': max_claims}, 'pity_count': previous_pity", self.src)

    def test_rollover_branch_resets_date_stamp(self):
        self.assertIn("'$or': [{'daily_claim_date': {'$lt': today_str}}, {'daily_claim_date': None}]", self.src)
        self.assertIn("'daily_claim_count': 1", self.src)

    def test_grant_rides_in_the_same_write_as_the_gate(self):
        # Both branches push the characters and bump counters in one update_one.
        self.assertEqual(self.src.count("{**claim_push, "), 2)
        self.assertEqual(self.src.count("'$push': {'characters': {'$each': unique_characters}}"), 1)
        self.assertEqual(self.src.count("claim_push"), 3)  # def + 2 uses

    def test_no_unconditional_grant_left(self):
        # The old fire-and-forget grant is gone.
        self.assertNotIn("'daily_claim_count': claims_today + 1,", self.src)
        before, _, _ = self.src.partition("unique_characters = await")
        self.assertNotIn("'$push': {'characters'", before)

    def test_lost_race_shows_already_collected(self):
        self.assertIn("claimed_ok", self.src)
        self.assertIn("if not claimed_ok", self.src)


if __name__ == "__main__":
    unittest.main()

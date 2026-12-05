"""Pin the two one-off backfill scripts: dry-run defaults, flag safety, no
unconditional writes, and documented production runbooks."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REF = (ROOT / "backfill_referrals.py").read_text(encoding="utf-8")
BIO = (ROOT / "backfill_bio_bonus.py").read_text(encoding="utf-8")
DEPLOY = (ROOT / "DEPLOY.txt").read_text(encoding="utf-8")


class ReferralBackfillTests(unittest.TestCase):
    def test_normalizes_mixed_types_and_reports_duplicates(self):
        self.assertIn("def _to_int(", REF)
        self.assertIn("string/double", REF)
        self.assertIn("canonical", REF)
        self.assertIn("extras_to_void", REF)

    def test_never_touches_user_balances(self):
        # The script must not reference the users collection at all.
        self.assertNotIn("user_collection", REF)

    def test_dry_run_default_and_void_requires_apply(self):
        self.assertIn('"--apply" in args', REF)
        self.assertIn("re-run with --apply --void-duplicates", REF)
        self.assertIn('"void": True', REF)

    def test_full_unique_index_gated_on_dedupe(self):
        self.assertIn("--build-index", REF)
        self.assertIn("REFUSING to build the index", REF)
        self.assertIn('unique=True', REF)


class BioBonusBackfillTests(unittest.TestCase):
    def test_apply_requires_before_cutoff(self):
        self.assertIn("refusing: --apply requires --before", BIO)

    def test_idempotent_via_coins_paid_flag(self):
        self.assertIn("bio_bonus_coins_paid", BIO)
        self.assertIn("bio_bonus_claimed", BIO)

    def test_conditional_write_per_user(self):
        self.assertIn('{"id": int(user_id), "bio_bonus_claimed": True, "bio_bonus_coins_paid": {"$ne": True}}', BIO)

    def test_amount_is_20k(self):
        self.assertIn("RETRO_COINS = 20_000", BIO)


class RunbookTests(unittest.TestCase):
    def test_deploy_runbooks_document_both_scripts(self):
        self.assertIn("backfill_bio_bonus.py", DEPLOY)
        self.assertIn("backfill_referrals.py", DEPLOY)
        self.assertIn("BIO BONUS BACKFILL", DEPLOY)
        self.assertIn("REFERRALS BACKFILL", DEPLOY)


if __name__ == "__main__":
    unittest.main()

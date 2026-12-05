"""The legacy anime-set backfill: pending-award logic + operational guards."""
import ast
import unittest
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT = ROOT / "waifu/aoiwaifu/unit/anime_sets.py"
SCRIPT = ROOT / "backfill_sets.py"


def _load_helpers():
    src = UNIT.read_text(encoding="utf-8")
    tree = ast.parse(src)
    keep = {"owned_anime_ids", "set_progress", "pending_set_awards"}
    namespace = {"defaultdict": defaultdict}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in keep:
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(UNIT), "exec"), namespace)
    return namespace


H = _load_helpers()


class PendingSetAwardsTests(unittest.TestCase):
    def _chars(self, anime, ids):
        return [{"id": i, "anime": anime} for i in ids]

    def test_complete_set_pending_when_badge_missing(self):
        chars = self._chars("Bleach", ["1", "2", "3"])
        pending = H["pending_set_awards"](chars, {"Bleach": 3}, [])
        self.assertEqual(pending, ["Bleach"])

    def test_complete_set_skipped_when_badge_present(self):
        chars = self._chars("Bleach", ["1", "2", "3"])
        pending = H["pending_set_awards"](chars, {"Bleach": 3}, ["Bleach"])
        self.assertEqual(pending, [])

    def test_incomplete_set_never_pending(self):
        chars = self._chars("Bleach", ["1", "2"]) + self._chars("Naruto", ["1"])
        pending = H["pending_set_awards"](chars, {"Bleach": 3, "Naruto": 10}, [])
        self.assertEqual(pending, [])

    def test_mixed_sets_award_only_unbadged_complete_ones(self):
        chars = self._chars("Bleach", ["1", "2", "3"]) + self._chars("Naruto", ["1", "2"])
        pending = H["pending_set_awards"](chars, {"Bleach": 3, "Naruto": 2}, ["Naruto"])
        self.assertEqual(pending, ["Bleach"])

    def test_unknown_catalog_sets_are_ignored(self):
        chars = self._chars("Deleted Anime", ["1", "2"])
        pending = H["pending_set_awards"](chars, {}, [])
        self.assertEqual(pending, [])


class BackfillScriptTests(unittest.TestCase):
    def setUp(self):
        self.src = SCRIPT.read_text(encoding="utf-8")

    def test_dry_run_is_the_default(self):
        self.assertIn('apply = "--apply" in args', self.src)
        self.assertIn('dry run — re-run with --apply to pay out', self.src)

    def test_awards_are_atomic_and_never_double_pay(self):
        self.assertIn('{"id": int(user["id"]), "anime_sets_completed": {"$ne": anime}}', self.src)
        self.assertIn('"$addToSet": {"anime_sets_completed": anime}', self.src)
        self.assertIn('"$inc": {"balance": SET_COMPLETE_REWARD}', self.src)

    def test_catalog_totals_use_one_aggregate_pass(self):
        self.assertIn('"$group": {"_id": "$anime", "count": {"$sum": 1}}', self.src)
        self.assertNotIn("count_documents({\"anime\": anime})", self.src)

    def test_reuses_the_shared_pending_award_logic(self):
        self.assertIn("from aoiwaifu.unit.anime_sets import SET_COMPLETE_REWARD, pending_set_awards", self.src)


if __name__ == "__main__":
    unittest.main()

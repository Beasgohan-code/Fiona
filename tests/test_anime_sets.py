"""Pin the per-anime set-completion rewards (one-time payout + badge)."""
import ast
import unittest
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT = ROOT / "waifu/aoiwaifu/unit/anime_sets.py"
GUESS = ROOT / "waifu/aoiwaifu/modules/guess.py"
SETS_MODULE = ROOT / "waifu/aoiwaifu/modules/sets.py"
STATS = ROOT / "waifu/aoiwaifu/modules/stats.py"


def _load_helpers():
    src = UNIT.read_text(encoding="utf-8")
    tree = ast.parse(src)
    keep = {"owned_anime_ids", "set_progress", "closest_incomplete", "completed_titles"}
    nodes = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in keep
    ]
    namespace = {"defaultdict": defaultdict}
    for node in nodes:
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(UNIT), "exec"), namespace)
    return namespace


H = _load_helpers()


class AnimeSetMathTests(unittest.TestCase):
    def test_groups_and_dedupes_ids_per_anime(self):
        chars = [
            {"id": "01", "anime": "Bleach"},
            {"id": "01", "anime": "Bleach"},  # duplicate copy
            {"id": "02", "anime": "Bleach"},
            {"id": 7, "anime": "Naruto"},
            {"anime": "naruto-garbage"},  # missing id — ignored
            "not-a-dict",
        ]
        owned = H["owned_anime_ids"](chars)
        self.assertEqual(owned["Bleach"], {"01", "02"})
        self.assertEqual(owned["Naruto"], {"7"})

    def test_progress_marks_complete_and_skips_unknown_catalog(self):
        chars = [
            {"id": "01", "anime": "Bleach"},
            {"id": "02", "anime": "Bleach"},
            {"id": "03", "anime": "Bleach"},
            {"id": "01", "anime": "One Piece"},
        ]
        rows = H["set_progress"](chars, {"Bleach": 3, "One Piece": 100})
        by_anime = {row["anime"]: row for row in rows}
        self.assertTrue(by_anime["Bleach"]["complete"])
        self.assertEqual(by_anime["Bleach"]["percent"], 100)
        self.assertFalse(by_anime["One Piece"]["complete"])
        self.assertEqual(by_anime["One Piece"]["owned"], 1)
        # unknown-catalog anime are skipped entirely
        rows = H["set_progress"](chars, {"Bleach": 3})
        self.assertEqual([row["anime"] for row in rows], ["Bleach"])

    def test_closest_incomplete_orders_and_limits(self):
        chars = (
            [{"id": str(i), "anime": "BigSet"} for i in range(90)]
            + [{"id": "01", "anime": "AlmostDone"}]
        )
        # BigSet: 90/100, AlmostDone: 1/1 complete — AlmostDone excluded
        rows = H["set_progress"](chars, {"BigSet": 100, "AlmostDone": 1})
        inc = H["closest_incomplete"](rows)
        self.assertEqual([r["anime"] for r in inc], ["BigSet"])
        self.assertEqual(H["completed_titles"](rows), ["AlmostDone"])

    def test_extra_copies_never_overfill_a_set(self):
        chars = [{"id": "01", "anime": "A"}, {"id": "01", "anime": "A"}, {"id": "01", "anime": "A"}]
        rows = H["set_progress"](chars, {"A": 1})
        self.assertEqual(rows[0]["owned"], 1)
        self.assertTrue(rows[0]["complete"])


class SetCompletionWiringTests(unittest.TestCase):
    def test_guess_awards_atomically_after_the_catch(self):
        source = GUESS.read_text(encoding="utf-8")
        self.assertIn("apply_set_completion", source)
        # award happens after the catch is stored (characters include the catch)
        self.assertIn("after_catch", source)
        # one-time payout via $addToSet guard against double-awarding
        unit_source = UNIT.read_text(encoding="utf-8")
        self.assertIn('"$addToSet": {"anime_sets_completed": anime}', unit_source)
        self.assertIn('"anime_sets_completed": {"$ne": anime}', unit_source)

    def test_sets_command_registered_and_shows_progress(self):
        source = SETS_MODULE.read_text(encoding="utf-8")
        self.assertIn('filters.command(["sets"', source)
        self.assertIn("collection", source)  # collection view button

    def test_profile_reports_completed_sets(self):
        source = STATS.read_text(encoding="utf-8")
        self.assertIn('"sets_completed": sets_completed', source)
        self.assertIn("/sets", source)


if __name__ == "__main__":
    unittest.main()

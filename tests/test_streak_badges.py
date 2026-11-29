"""Pin the cosmetic /streak milestone badges: thresholds, no-rewards guarantee."""
import unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1]


# balance.py imports the full aoiwaifu package (not importable in tests), so we
# exec just the milestone helpers out of the source.
def _helpers():
    src = (root / "waifu" / "aoiwaifu" / "modules" / "balance.py").read_text(encoding="utf-8")
    start = src.index("_STREAK_MILESTONE_NAMES = {")
    end = src.index("def _daily_streak_after_claim", start)
    ns = {}
    exec(src[start:end], ns)
    return ns


HELPERS = _helpers()


class StreakBadgeTests(unittest.TestCase):
    def test_no_badge_below_three_days(self):
        self.assertIsNone(HELPERS["_streak_badge"](0))
        self.assertIsNone(HELPERS["_streak_badge"](2))

    def test_badge_thresholds(self):
        badge = HELPERS["_streak_badge"]
        self.assertEqual(badge(3), "✨ Spark Starter")
        self.assertEqual(badge(7), "🔥 Week Warrior")
        self.assertEqual(badge(14), "💪 Flame Keeper")
        self.assertEqual(badge(30), "⚡ Blaze Master")
        self.assertEqual(badge(60), "🌋 Inferno Legend")
        self.assertEqual(badge(100), "🌟 Century Star")

    def test_higher_badge_wins(self):
        self.assertEqual(HELPERS["_streak_badge"](45), "⚡ Blaze Master")
        self.assertEqual(HELPERS["_streak_badge"](365), "🌟 Century Star")

    def test_next_milestone_counts_down(self):
        days_left, name = HELPERS["_next_streak_milestone"](0)
        self.assertEqual((days_left, name), (3, "✨ Spark Starter"))
        days_left, name = HELPERS["_next_streak_milestone"](9)
        self.assertEqual((days_left, name), (5, "💪 Flame Keeper"))
        days_left, name = HELPERS["_next_streak_milestone"](99)
        self.assertEqual((days_left, name), (1, "🌟 Century Star"))

    def test_next_milestone_none_past_max(self):
        self.assertIsNone(HELPERS["_next_streak_milestone"](100))

    def test_badge_line_uses_no_economy_calls(self):
        # Badges are cosmetic: the streak section must not touch balances.
        src = (root / "waifu" / "aoiwaifu" / "modules" / "balance.py").read_text(encoding="utf-8")
        start = src.index('async def daily_streak')
        end = src.index("@app.on_message", start + 1)
        body = src[start:end]
        self.assertNotIn("$inc", body)
        self.assertNotIn("balance", body.replace("monotone", ""), "streak badges must not touch coins")


if __name__ == "__main__":
    unittest.main()

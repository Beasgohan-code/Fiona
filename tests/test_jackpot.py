import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JACKPOT = ROOT / "waifu/aoiwaifu/modules/jackpot.py"


class JackpotTests(unittest.TestCase):
    def test_slot_is_a_real_animated_send_dice(self):
        src = self.source if hasattr(self, "source") else None  # setUp runs first
        self.assertIn('client.send_dice(chat_id=chat_id, emoji="🎰")', src)
        self.assertIn('getattr(dice, "value", None)', src)
        self.assertNotIn("_rng", src)  # no pseudo-random dice rolls left
    def setUp(self):
        self.source = JACKPOT.read_text(encoding="utf-8")

    def test_jackpot_rules_match_the_classic_card(self):
        self.assertIn("JACKPOT_DAILY_LIMIT = 2", self.source)
        self.assertIn("JACKPOT_REWARD = 2_000", self.source)
        self.assertIn("JACKPOT_MIN_SCORE = 16", self.source)
        self.assertIn("JACKPOT_MULTIPLIER = 5", self.source)

    def test_command_and_reroll_callback_are_registered(self):
        self.assertIn('filters.command(["jackpot"])', self.source)
        self.assertIn('r"^jackpot_roll:(\\d+)$"', self.source)

    def test_payout_logic_is_consistent_with_rules(self):
        tree = ast.parse(self.source)
        constants = {}
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if not isinstance(target, ast.Name):
                    continue
                try:
                    constants[target.id] = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    pass
        minimum = constants["JACKPOT_MIN_SCORE"]
        self.assertEqual(minimum, 16)  # 16+ slot value wins
        # every non-jackpot spin pays 5x the score (slot value 1-64)
        self.assertEqual(constants["JACKPOT_MULTIPLIER"] * 3, 15)
        self.assertLess(constants["JACKPOT_MULTIPLIER"] * 18, constants["JACKPOT_REWARD"])
        self.assertEqual(constants["JACKPOT_DAILY_LIMIT"], 2)

    def test_daily_claim_is_atomic_and_race_guarded(self):
        self.assertIn("find_one_and_update", self.source)
        self.assertIn("return_document=ReturnDocument.AFTER", self.source)
        self.assertIn("{\"jackpot_date\": {\"$exists\": False}}", self.source)
        self.assertIn("\"jackpot_date\": today, \"jackpot_count\": plays", self.source)

    def test_helper_scripts_exposed_in_menu_and_help(self):
        menu = (ROOT / "unified_commands.py").read_text(encoding="utf-8")
        help_text = (ROOT / "waifu/aoiwaifu/unit/aoi_help.py").read_text(encoding="utf-8")
        self.assertIn('("jackpot", "Spin the jackpot slot")', menu)
        self.assertIn("/jackpot", help_text)


if __name__ == "__main__":
    unittest.main()

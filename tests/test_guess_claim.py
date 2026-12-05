"""Pin the /guess winner claim: the catch is claimed synchronously at win
time with a re-check, so two correct guesses can't both be paid."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "guess.py"


class GuessClaimTests(unittest.TestCase):
    def setUp(self):
        self.src = SRC.read_text(encoding="utf-8")

    def test_recheck_precedes_claim(self):
        check = self.src.index("first_correct_guesses.get(chat_id) is not None")
        claim = self.src.index("first_correct_guesses[chat_id] = user_id", check)
        self.assertLess(check, claim)

    def test_loser_gets_notice_and_returns_before_rewards(self):
        check = self.src.index("first_correct_guesses.get(chat_id) is not None")
        notice = self.src.index("Someone else caught this character first!", check)
        rewards = self.src.index("consume_item(user_id, \"xp\"", check)
        self.assertLess(notice, rewards)


if __name__ == "__main__":
    unittest.main()

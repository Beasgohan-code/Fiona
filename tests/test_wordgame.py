"""Regression tests for retained shared word-game mechanics."""
import importlib.util
import random
import unittest
from pathlib import Path

LOGIC_PATH = Path(__file__).resolve().parents[1] / "waifu/aoiwaifu/unit/word_game_logic.py"


def _load_logic():
    spec = importlib.util.spec_from_file_location("wordgame_logic_under_test", LOGIC_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WordGameLogicTests(unittest.TestCase):
    def setUp(self):
        self.logic = _load_logic()

    def test_normalizes_case_unicode_whitespace_and_punctuation(self):
        self.assertEqual(self.logic.normalize_guess("  Ａ-PpLe!  "), "apple")
        self.assertEqual(self.logic.normalize_guess(None), "")
        self.assertTrue(self.logic.is_reserved_answer("Scores!!"))
        self.assertFalse(self.logic.is_reserved_answer("apple"))

    def test_scrambles_preserve_letters_without_leaving_answer_unchanged(self):
        rng = random.Random(42)
        for word, _ in self.logic.WORD_BANK:
            scrambled = self.logic.scramble_word(word, rng)
            self.assertCountEqual(scrambled, word)
            self.assertNotEqual(scrambled.casefold(), word.casefold())

    def test_round_deadline_is_explicit_and_testable(self):
        round_state = self.logic.new_round(random.Random(9), now=50)
        self.assertIn(round_state["answer"], {word for word, _ in self.logic.WORD_BANK})
        self.assertEqual(round_state["expires_at"], 50 + self.logic.WORDGAME_ROUND_SECONDS)
        self.assertFalse(self.logic.round_expired(round_state, now=139.99))
        self.assertTrue(self.logic.round_expired(round_state, now=140))
        self.assertFalse(round_state["hint_used"])

    def test_xo_detects_wins_draws_and_invalid_boards(self):
        self.assertEqual(self.logic.xo_result(["X", "X", "X", "O", None, "O", None, None, None]), "X")
        self.assertEqual(self.logic.xo_result(["X", "O", "X", "X", "O", "O", "O", "X", "X"]), "draw")
        self.assertIsNone(self.logic.xo_result(["X", "O", None, None, "X", "O", None, None, None]))
        with self.assertRaises(ValueError):
            self.logic.xo_result(["X"])

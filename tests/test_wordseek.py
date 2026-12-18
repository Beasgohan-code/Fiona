"""Regression tests for retained shared word-game mechanics."""
import importlib.util
import random
import unittest
from pathlib import Path

LOGIC_PATH = Path(__file__).resolve().parents[1] / "waifu/aoiwaifu/unit/word_game_logic.py"


def _load_logic():
    spec = importlib.util.spec_from_file_location("wordseek_logic_under_test", LOGIC_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WordSeekMechanicsTests(unittest.TestCase):
    def setUp(self):
        self.logic = _load_logic()

    def test_difficulty_levels_advance_after_three_and_seven_wins(self):
        self.assertEqual([self.logic.wordseek_level(wins) for wins in (0, 2, 3, 6, 7, 99)], [1, 1, 2, 2, 3, 3])

    def test_answers_match_supported_lengths_and_avoid_recent_words(self):
        rng = random.Random(3)
        for length in (4, 5, 6):
            for words in self.logic.WORDSEEK_ANSWER_BANKS[length].values():
                self.assertTrue(all(len(word) == length for word in words))
            answer = self.logic.wordseek_answer(length, 1, rng=rng)
            self.assertEqual(len(answer), length)
            bank = self.logic.WORDSEEK_ANSWER_BANKS[length][1]
            available = [word for word in bank if word != answer]
            self.assertIn(self.logic.wordseek_answer(length, 1, [answer], rng), available)

    def test_approved_suggestions_can_enter_the_answer_pool_without_repeats(self):
        bank = self.logic.WORDSEEK_ANSWER_BANKS[5][1]
        answer = self.logic.wordseek_answer(
            5,
            1,
            recent=bank,
            rng=random.Random(7),
            extra_words=("caper", "cafés", "toolong"),
        )
        self.assertEqual(answer, "caper")

    def test_duplicate_letters_are_marked_without_overcounting(self):
        self.assertEqual(
            self.logic.wordseek_feedback("allee", "apple"),
            ("correct", "present", "absent", "absent", "correct"),
        )

    def test_dictionary_rejects_bad_shape_and_accepts_answer_words(self):
        self.assertTrue(self.logic.is_wordseek_guess("apple", 5))
        self.assertFalse(self.logic.is_wordseek_guess("applé", 5))
        self.assertFalse(self.logic.is_wordseek_guess("qzxv", 4))
        self.assertFalse(self.logic.is_wordseek_guess("apple", 4))
        self.assertFalse(self.logic.is_wordseek_guess("12345", 5))

    def test_scoring_charges_five_points_per_hint(self):
        self.assertEqual(self.logic.wordseek_points(1, 0), 29)
        self.assertEqual(self.logic.wordseek_points(4, 2), 16)
        self.assertEqual(self.logic.wordseek_points(99, 99), 1)

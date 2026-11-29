"""Pin the /bio bio bonus and /exchange Stars→Coins features."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIO_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "bio.py"
BALANCE_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "balance.py"
COMMANDS = ROOT / "unified_commands.py"


def _load_mentions():
    tree = ast.parse(BIO_SRC.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_mentions_bot":
            ns = {}
            exec(compile(ast.Module(body=[node], type_ignores=[]), "bio.py", "exec"), ns)
            return ns["_mentions_bot"]
    raise AssertionError("_mentions_bot not found")


class MentionsBotTests(unittest.TestCase):
    def setUp(self):
        self.mentions = _load_mentions()

    def test_matches_at_handle_case_insensitively(self):
        self.assertTrue(self.mentions("Add @NyxaBot to my bio — join me!", "NyxaBot"))
        self.assertTrue(self.mentions("ADD @nyxabot", "NyxaBot"))

    def test_matches_tme_and_telegram_me_links(self):
        self.assertTrue(self.mentions("join t.me/NyxaBot today", "NyxaBot"))
        self.assertTrue(self.mentions("https://telegram.me/Nyxabot", "NyxaBot"))

    def test_rejects_unrelated_bios(self):
        self.assertFalse(self.mentions("I love anime", "NyxaBot"))
        self.assertFalse(self.mentions("t.me/NotABot", "NyxaBot"))
        self.assertFalse(self.mentions("", "NyxaBot"))
        self.assertFalse(self.mentions("@NyxaBot", ""))


class BioClaimTests(unittest.TestCase):
    def setUp(self):
        self.src = BIO_SRC.read_text(encoding="utf-8")

    def test_bonus_amount_is_8_stars_plus_20k_coins(self):
        self.assertIn("BIO_BONUS_STARS = 8", self.src)
        self.assertIn("BIO_BONUS_COINS = 20_000", self.src)

    def test_claim_is_atomic(self):
        self.assertIn('"bio_bonus_claimed": {"$ne": True}', self.src)
        self.assertIn('"$inc": {"tokens": BIO_BONUS_STARS, "balance": BIO_BONUS_COINS}', self.src)

    def test_bio_fetch_failure_returns_before_claiming(self):
        claim_write = self.src.index('{"id": user_id, "bio_bonus_claimed"')
        self.assertLess(self.src.index("if bio is None"), claim_write)

    def test_claim_marker_checked_before_credit_path(self):
        self.assertLess(self.src.index('{"id": user_id, "bio_bonus_claimed"'), self.src.index("existing = await"))

    def test_command_registered(self):
        self.assertIn('filters.command(["bio", "biobonus"])', self.src)


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.src = BALANCE_SRC.read_text(encoding="utf-8")

    def test_rate_and_minimum(self):
        self.assertIn("STARS_PER_COIN = 1000", self.src)
        self.assertIn("MIN_EXCHANGE_STARS = 100", self.src)

    def test_debit_is_atomic(self):
        self.assertIn('{"id": user_id, "tokens": {"$gte": amount}}', self.src)
        self.assertIn('{"$inc": {"tokens": -amount, "balance": earned}}', self.src)

    def test_minimum_enforced_and_parse_errors_show_usage(self):
        self.assertIn("if amount < MIN_EXCHANGE_STARS", self.src)
        self.assertIn("amount is None", self.src)

    def test_coin_gain_scales_with_stars(self):
        self.assertIn("earned = amount * STARS_PER_COIN", self.src)


class MenuTests(unittest.TestCase):
    def test_private_menu_lists_both_commands(self):
        menu = COMMANDS.read_text(encoding="utf-8")
        self.assertIn('"bio"', menu)
        self.assertIn('"exchange"', menu)


if __name__ == "__main__":
    unittest.main()

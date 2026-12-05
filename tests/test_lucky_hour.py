"""Pin Lucky Hour: deterministic per-day hour, x2 multiplier, wired into
spin and jackpot payouts with a card badge."""
from datetime import datetime, timezone
import html
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from tests.waifu_test_helpers import load_symbols

ROOT = Path(__file__).resolve().parents[1]
LUCKY = ROOT / "waifu" / "aoiwaifu" / "unit" / "lucky_hour.py"
SPIN = ROOT / "waifu" / "aoiwaifu" / "modules" / "spin.py"
JACKPOT = ROOT / "waifu" / "aoiwaifu" / "modules" / "jackpot.py"


class LuckyHourTests(unittest.TestCase):
    def setUp(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("lucky_hour", LUCKY)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def test_deterministic_per_day(self):
        mod = self.mod
        morning = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
        night = datetime(2026, 12, 4, 23, 59, tzinfo=timezone.utc)
        self.assertEqual(mod.lucky_hour_for(morning), mod.lucky_hour_for(night))
        self.assertTrue(0 <= mod.lucky_hour_for(morning) <= 23)
        self.assertEqual(mod.lucky_multiplier(datetime(2026, 12, 4, mod.lucky_hour_for(morning), tzinfo=timezone.utc)), 2)
        self.assertEqual(mod.LUCKY_MULTIPLIER, 2)

    def test_spin_and_jackpot_apply_it(self):
        spin = SPIN.read_text(encoding="utf-8")
        self.assertIn("from aoiwaifu.unit.lucky_hour import lucky_multiplier", spin)
        self.assertIn("lucky_multiplier(now)", spin)
        self.assertIn("Lucky Hour", spin)
        jackpot = JACKPOT.read_text(encoding="utf-8")
        self.assertIn("from aoiwaifu.unit.lucky_hour import lucky_multiplier", jackpot)
        self.assertIn("lucky_multiplier(now)", jackpot)
        self.assertIn("Lucky Hour", jackpot)

    def test_jackpot_card_explains_the_boost_and_shows_its_utc_window(self):
        ns = load_symbols("modules/jackpot.py", {
            "datetime": datetime, "html": html, "lucky_hour_label": self.mod.lucky_hour_label,
            "rich_card": lambda _title, body, _icon: body, "sans_bold": str,
        }, "JACKPOT_DAILY_LIMIT", "JACKPOT_MULTIPLIER", "JACKPOT_MIN_SCORE", "JACKPOT_REWARD",
           "_rules_line", "_score_meter", "_plays_dots", "_result_card")
        day = datetime(2026, 11, 26, tzinfo=timezone.utc)
        card = ns["_result_card"]("Collector", [5, 5, 5], 150, False, 150, 1, lucky_mult=2, now=day)
        self.assertIn("5 × <code>15</code> × 2 = <code>+150 coins</code>", card)
        self.assertIn(self.mod.lucky_hour_label(day), card)


class PremiumDailyTests(unittest.IsolatedAsyncioTestCase):
    async def test_daily_credits_the_boost_and_labels_it_on_the_card(self):
        from time import time

        from contextlib import asynccontextmanager

        now = datetime.now()
        claim = AsyncMock(return_value={"ok": True, "claimed": True, "balance": 2_625})
        panel = AsyncMock()

        @asynccontextmanager
        async def user_lock(_uid):
            yield

        store_db = SimpleNamespace(
            user_lock=user_lock,
            get_premium_tier=AsyncMock(return_value="gold"),
            ensure_migrated=AsyncMock(),
            consume_item_unlocked=AsyncMock(return_value=(True, 0)),
        )
        ns = load_symbols("modules/balance.py", {
            "Client": object, "Message": object, "time": SimpleNamespace(time=time), "datetime": datetime,
            "lock": {}, "logger": __import__("logging").getLogger(__name__),
            "user_collection": SimpleNamespace(find_one=AsyncMock(return_value={})),
            "get_effective_lang": AsyncMock(return_value="en"), "_as_date": lambda _value: None,
            "_daily_streak_after_claim": lambda *_args: 1,
            "_store_db": store_db,
            "claim_wallet_reward": claim,
            "_store_logic": SimpleNamespace(MAGNET_BONUS=2_000),
            "_premium_tiers": SimpleNamespace(coin_multiplier=lambda _tier: 1.25, tier_label=str.title),
            "t": lambda label, _lang, **_params: label,
            "tr": lambda text, _lang: text,
            "rich_card": lambda _title, body, _icon: body, "rich_quote": str, "premium_text": str,
            "enums": SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")),
            "reply_panel": panel, "reply_notice": AsyncMock(),
        }, "daily_gift")
        await ns["daily_gift"](None, SimpleNamespace(from_user=SimpleNamespace(id=7)))
        self.assertEqual(claim.await_args.kwargs["coins"], 2_625)
        self.assertEqual(claim.await_args.kwargs["claim_field"], "last_daily")
        self.assertIn("Gold boost: +525 coins", panel.await_args.args[1])


if __name__ == "__main__":
    unittest.main()

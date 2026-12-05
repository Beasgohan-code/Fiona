"""Bank interest settles against the old balance, even with stale or repeated taps."""
from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from tests.waifu_test_helpers import callback_for, load_symbols

MODULE = "modules/bank.py"


class BankTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.today = date(2026, 11, 26)
        self.user = {"_id": "collector", "balance": 1_000}
        self.find = AsyncMock(side_effect=lambda *_args: self.user.copy())
        self.write = AsyncMock(side_effect=self.apply_update)
        self.edit = AsyncMock()
        self.ns = load_symbols(MODULE, {
            "Client": object, "date": date, "_bank_today": lambda: self.today,
            "user_collection": SimpleNamespace(find_one=self.find, find_one_and_update=self.write),
            "get_effective_lang": AsyncMock(return_value="en"),
            "is_user_blocklisted": AsyncMock(return_value=False),
            "ReturnDocument": SimpleNamespace(AFTER=True),
            "rich_card": lambda _title, body, _emoji: body,
            "tr": lambda text, _lang: text,
            "tr_panel": lambda text, _lang: text,
            "premium_text": str,
            "premium_button": lambda _label, **kwargs: kwargs["callback_data"],
            "InlineKeyboardMarkup": list,
            "edit_panel": self.edit,
        }, "BANK_DAILY_PERCENT", "BANK_AMOUNTS", "_BANK_FIELDS", "_BANK_PROJECTION",
           "_interest_units", "_claimable", "_bank_keyboard", "_bank_panel", "bank_callback")

    async def apply_update(self, gate, update, *, projection, return_document):
        self.assertTrue(return_document)
        for field, expected in gate.items():
            actual = self.user.get(field)
            if isinstance(expected, dict):
                if actual < expected["$gte"]:
                    return None
            elif actual != expected:
                return None
        self.user.update(update["$set"])
        self.user["balance"] += update["$inc"]["balance"]
        return self.user.copy()

    async def tap(self, action, uid=7):
        query = callback_for(MODULE, "bank_callback", f"bank:7:{action}", uid)
        await self.ns["bank_callback"](None, query)
        return query

    async def test_later_deposits_do_not_earn_retroactive_interest(self):
        await self.tap("dep:100")
        self.assertEqual(self.user["bank_balance"], 100)
        self.assertEqual(self.user["bank_interest_units"], 0)
        self.today = date(2026, 11, 28)
        await self.tap("dep:500")
        self.assertEqual(self.user["bank_balance"], 600)
        self.assertEqual(self.user["bank_interest_units"], 1_000)  # 100 coins × 5% × 2 days
        self.assertEqual(self.user["balance"], 400)
        await self.tap("claim:now")
        self.assertEqual(self.user["balance"], 410)
        self.assertEqual(self.user["bank_interest_units"], 0)
        self.assertEqual(self.user["bank_last_interest"], "2026-11-28")

    async def test_withdraw_all_preserves_earned_interest_and_same_day_claim_pays_once(self):
        self.user.update(bank_balance=500, bank_accrual_date="2026-11-25")
        await self.tap("wd:all")
        self.assertEqual(self.user["bank_balance"], 0)
        self.assertEqual(self.user["balance"], 1_500)
        await self.tap("claim:now")
        duplicate = await self.tap("claim:now")
        self.assertEqual(self.user["balance"], 1_525)
        self.assertEqual(self.write.await_count, 2)
        self.assertIn("No interest", duplicate.answer.await_args.args[0])

    async def test_fractional_interest_is_carried_across_claims(self):
        self.user.update(bank_balance=7, bank_accrual_date="2026-11-23")
        await self.tap("claim:now")
        self.assertEqual(self.user["balance"], 1_001)
        self.assertEqual(self.user["bank_interest_units"], 5)

    async def test_another_users_card_cannot_move_coins(self):
        query = await self.tap("wd:all", uid=8)
        self.find.assert_not_awaited()
        self.write.assert_not_awaited()
        self.assertTrue(query.answer.await_args.kwargs["show_alert"])

    async def test_deposit_rechecks_wallet_balance_in_the_write(self):
        self.find.side_effect = None
        self.find.return_value = self.user.copy()
        self.user["balance"] = 50  # Another command spent coins after the snapshot.
        query = await self.tap("dep:100")
        self.assertEqual(self.write.await_args.args[0]["balance"], {"$gte": 100})
        self.assertNotIn("bank_balance", self.user)
        self.assertIn("changed", query.answer.await_args.args[0])

    async def test_stale_bank_balance_cannot_be_used_twice(self):
        self.user.update(bank_balance=100, bank_accrual_date="2026-11-25")
        self.find.side_effect = None
        self.find.return_value = self.user.copy()
        await self.tap("claim:now")
        await self.tap("claim:now")  # Same snapshot as the first request.
        self.assertEqual(self.user["balance"], 1_005)
        self.assertEqual(self.edit.await_count, 1)

    def test_all_buttons_match_the_registered_route(self):
        rows = self.ns["_bank_keyboard"](7, 5)
        self.assertEqual(len(rows), 5)
        for row in rows:
            for data in row:
                callback_for(MODULE, "bank_callback", data, 7)

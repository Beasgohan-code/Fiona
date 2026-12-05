"""Quests require today's spin, claim and sale and pay only the card owner."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from tests.waifu_test_helpers import WAIFU, callback_for, load_symbols

MODULE = "modules/quests.py"
TODAY = "2026-11-26"


class QuestsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = {"_id": "collector", "last_spin": datetime(2026, 11, 26, 12),
                     "daily_claim_date": TODAY, "daily_claim_count": 1, "last_sell": datetime(2026, 11, 26, 18)}
        self.find = AsyncMock(return_value=self.user)
        self.write = AsyncMock(return_value=SimpleNamespace(matched_count=1))
        self.edit = AsyncMock()
        self.panel = AsyncMock()
        self.ns = load_symbols(MODULE, {
            "Client": object, "Message": object,
            "datetime": datetime, "timezone": timezone, "_today_str": lambda: TODAY,
            "get_effective_lang": AsyncMock(return_value="en"),
            "is_user_blocklisted": AsyncMock(return_value=False),
            "user_collection": SimpleNamespace(find_one=self.find, update_one=self.write),
            "tr": lambda text, _lang: text, "tr_panel": lambda text, _lang: text,
            "premium_text": str, "rich_card": lambda _title, body, _icon: body,
            "rich_section": lambda title, _icon: title,
            "edit_panel": self.edit, "reply_panel": self.panel,
            "InlineKeyboardMarkup": list,
            "premium_button": lambda _label, **kwargs: kwargs["callback_data"],
            "enums": SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")),
        }, "QUEST_REWARD", "_QUEST_PROJECTION", "_is_today", "_quest_progress", "_quest_card",
           "quests_command", "quest_claim_callback")

    async def tap(self, uid=7):
        query = callback_for(MODULE, "quest_claim_callback", "quest_claim:7", uid)
        await self.ns["quest_claim_callback"](None, query)
        return query

    def test_progress_uses_utc_and_successful_claim_counter(self):
        progress = self.ns["_quest_progress"]
        self.assertEqual(progress(self.user, TODAY), (True, True, True))
        self.user["last_spin"] = datetime(2026, 11, 27, 2, tzinfo=timezone(timedelta(hours=5)))
        self.user["daily_claim_count"] = 0
        self.user["last_sell"] = datetime(2026, 11, 25, 23, 59)
        self.assertEqual(progress(self.user, TODAY), (True, False, False))

    async def test_claim_records_day_and_pays_500_in_one_write_without_upsert(self):
        await self.tap()
        query, update = self.write.await_args.args
        self.assertEqual(query["_id"], "collector")
        self.assertEqual(query["last_sell"], self.user["last_sell"])
        self.assertEqual(query["quests_claimed_date"], {"$ne": TODAY})
        self.assertEqual(update, {"$set": {"quests_claimed_date": TODAY}, "$inc": {"balance": 500}})
        self.assertFalse(self.write.await_args.kwargs.get("upsert"))
        self.edit.assert_awaited_once()

    async def test_ineligible_non_owner_and_repeat_claim_never_write(self):
        await self.tap(uid=8)
        self.find.assert_not_awaited()
        self.user["daily_claim_count"] = 0
        await self.tap()
        self.user.update(daily_claim_count=1, quests_claimed_date=TODAY)
        await self.tap()
        self.write.assert_not_awaited()
        self.edit.assert_not_awaited()

    async def test_open_card_offers_claim_only_when_all_tasks_are_done(self):
        message = SimpleNamespace(from_user=SimpleNamespace(id=7))
        await self.ns["quests_command"](None, message)
        self.assertEqual(self.panel.await_args.kwargs["reply_markup"], [["quest_claim:7"]])
        self.user.pop("last_sell")
        await self.ns["quests_command"](None, message)
        self.assertIsNone(self.panel.await_args.kwargs["reply_markup"])

    def test_both_sale_paths_stamp_last_sell_in_the_guarded_write(self):
        sell = (WAIFU / "modules/sell.py").read_text(encoding="utf-8")
        for field in ("after", "remaining"):
            self.assertIn(f'{{"$set": {{"characters": {field}}}, "$inc": {{"balance": amount}}, "$currentDate": {{"last_sell": True}}}}', sell)

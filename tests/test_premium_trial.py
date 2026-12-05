"""Welcome trials are once per collector and don't extend or demote paid premium."""
import asyncio
from datetime import datetime, timedelta
import logging
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from tests.waifu_test_helpers import load_symbols


class PremiumTrialTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 26, 14)
        self.current = AsyncMock(return_value=(None, None))
        self.write = AsyncMock()
        grant = load_symbols("unit/store_db.py", {
            "datetime": datetime,
            "_utcnow": lambda: self.now,
            "_lock_for": lambda _uid: self.premium_lock,
            "get_premium": self.current,
            "premium_tiers": SimpleNamespace(**load_symbols(
                "unit/premium_tiers.py", {}, "TIERS", "DEFAULT_TIER", "normalize_tier", "better_tier", "tier_rank",
            )),
            "premium_users_collection": SimpleNamespace(update_one=self.write),
        }, "grant_premium")["grant_premium"]
        self.premium_lock = asyncio.Lock()
        self.start = AsyncMock(side_effect=[None, {"has_started_bot": True, "lang_set": True, "lang": "en"}])
        self.send = AsyncMock()
        self.blocked = AsyncMock(return_value=False)
        self.ns = load_symbols("modules/start.py", {
            "logger": logging.getLogger(__name__),
            "ReturnDocument": SimpleNamespace(BEFORE=False),
            "time": time,
            "timedelta": timedelta,
            "DEFAULT_LANG": "en",
            "store_db": SimpleNamespace(grant_premium=grant),
            "user_collection": SimpleNamespace(find_one_and_update=self.start),
            "is_user_blocklisted": self.blocked,
            "loading_sequence": AsyncMock(),
            "pick_start_media": lambda: "",
            "get_user_lang": AsyncMock(return_value="en"),
            "has_user_set_lang": AsyncMock(return_value=False),
            "build_dm_first_start_lang_prompt": lambda: ("Choose language", None),
            "generate_start_message": AsyncMock(return_value=("Welcome back", None)),
            "send_media_message": self.send,
            "_maybe_send_tour_prompt": AsyncMock(),
            "tr": lambda text, _lang: text,
        }, "_start_trial", "_trial_caption", "start_private_command")
        self.message = SimpleNamespace(text="/waifu", command=["waifu"], from_user=SimpleNamespace(id=7, is_bot=False))

    async def test_first_start_grants_24_hours_and_later_starts_do_not_reissue(self):
        await self.ns["start_private_command"](None, self.message)
        await self.ns["start_private_command"](None, self.message)
        self.assertEqual(self.start.await_args.kwargs["return_document"], False)
        self.assertTrue(self.start.await_args.args[1]["$set"]["has_started_bot"])
        self.write.assert_awaited_once()
        query, update = self.write.await_args.args
        self.assertEqual(query, {"user_id": 7})
        self.assertEqual(update["$set"]["tier"], "silver")
        self.assertEqual(update["$set"]["expires_at"], self.now + timedelta(hours=24))
        self.assertIn("No auto-renewal", self.send.await_args_list[0].args[2])
        self.assertNotIn("trial", self.send.await_args.args[2].lower())

    async def test_active_paid_term_is_untouched(self):
        self.current.return_value = (self.now + timedelta(days=30), "diamond")
        await self.ns["start_private_command"](None, self.message)
        self.write.assert_not_awaited()
        self.assertNotIn("trial", self.send.await_args.args[2].lower())

    async def test_blocklist_skips_grant(self):
        self.blocked.return_value = True
        await self.ns["start_private_command"](None, self.message)
        self.current.assert_not_awaited()
        self.send.assert_awaited_once()

    async def test_trial_failure_does_not_break_onboarding(self):
        self.write.side_effect = RuntimeError("store offline")
        with self.assertLogs(__name__, level="WARNING"):
            await self.ns["start_private_command"](None, self.message)
        self.assertNotIn("trial", self.send.await_args.args[2].lower())
        self.ns["_maybe_send_tour_prompt"].assert_awaited_once_with(self.message, True)

"""Exercise pity through the actual daily-claim handler, without Telegram or Mongo."""
from datetime import datetime, timedelta
import html
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from tests.waifu_test_helpers import load_symbols


class PityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = {"pity_count": 24, "daily_claim_date": "2026-11-25", "characters": []}
        self.character = {"id": "5", "rarity": "⚪ Common"}
        self.rolled = AsyncMock(return_value=[self.character])
        self.write = AsyncMock(side_effect=[SimpleNamespace(matched_count=0), SimpleNamespace(matched_count=1)])
        self.notice = AsyncMock()
        self.panel = AsyncMock()
        self.card = Mock(return_value="claim card")
        self.tier = AsyncMock(return_value=None)
        self.ns = load_symbols("modules/hclaim.py", {
            "t_types": SimpleNamespace(Message=object),
            "datetime": SimpleNamespace(utcnow=lambda: datetime(2026, 11, 26, 12)),
            "timedelta": timedelta,
            "html": html,
            "get_effective_lang": AsyncMock(return_value="en"),
            "user_mention": lambda _user: "Collector",
            "_get_claim_gate": AsyncMock(return_value=(None, None, None)),
            "_claim_settings": SimpleNamespace(is_claim_allowed=lambda *_: True),
            "claim_lock": {},
            "user_collection": SimpleNamespace(find_one=AsyncMock(return_value=self.user), update_one=self.write),
            "_store_db": SimpleNamespace(get_premium_tier=self.tier),
            "_premium_tiers": SimpleNamespace(claim_allowance=lambda _tier: 2, odds_boost=lambda _tier: 2, tier_label=str),
            "get_unique_characters": self.rolled,
            "is_high_rarity": lambda rarity: "Legendary" in rarity,
            "apply_set_completion": AsyncMock(return_value=None),
            "character_info_card": self.card,
            "premium_text": str,
            "rich_card": lambda _title, body, _icon: body,
            "reply_panel": self.panel,
            "reply_notice": self.notice,
            "tr": lambda body, _lang: body,
            "logger": logging.getLogger(__name__),
        }, "PITY_LIMIT", "_pity_progress", "_pity_status", "format_time_delta", "mclaim")
        self.message = SimpleNamespace(from_user=SimpleNamespace(id=1), chat=SimpleNamespace(id=3))

    async def test_last_low_claim_arms_pity_without_altering_that_draw(self):
        await self.ns["mclaim"](None, self.message)
        self.rolled.assert_awaited_once_with(1, high_boost=1.0, high_only=False)
        query, update = self.write.await_args.args
        self.assertEqual(query["pity_count"], 24)
        self.assertEqual(update["$set"]["pity_count"], 25)
        self.assertEqual(update["$push"]["characters"]["$each"], [self.character])
        self.assertTrue(any("Pity ready" in line for line in self.card.call_args.kwargs["extra_lines"]))

    async def test_ready_draw_uses_high_pool_and_resets_on_success(self):
        self.user["pity_count"] = 25
        self.character["rarity"] = "⭐ Legendary"
        await self.ns["mclaim"](None, self.message)
        self.rolled.assert_awaited_once_with(1, high_boost=1.0, high_only=True)
        self.assertEqual(self.write.await_args.args[1]["$set"]["pity_count"], 0)
        self.assertTrue(any("Pity triggered" in line for line in self.card.call_args.kwargs["extra_lines"]))

    async def test_low_fallback_keeps_pity_ready(self):
        self.user["pity_count"] = 25
        await self.ns["mclaim"](None, self.message)
        self.assertEqual(self.write.await_args.args[1]["$set"]["pity_count"], 25)
        self.assertTrue(any("Pity ready" in line for line in self.card.call_args.kwargs["extra_lines"]))

    async def test_no_draw_does_not_advance_pity(self):
        self.rolled.return_value = []
        await self.ns["mclaim"](None, self.message)
        self.write.assert_not_awaited()
        self.card.assert_not_called()

    async def test_stale_snapshot_does_not_render_reward(self):
        self.write.side_effect = None
        self.write.return_value = SimpleNamespace(matched_count=0)
        await self.ns["mclaim"](None, self.message)
        self.notice.assert_awaited_once()
        self.card.assert_not_called()
        self.assertTrue(all(call.args[0]["pity_count"] == 24 for call in self.write.await_args_list))

    async def test_premium_keeps_same_day_quota_and_draw_rules(self):
        self.tier.return_value = "silver"
        self.user.update(daily_claim_date="2026-11-26", daily_claim_count=1)
        self.character["rarity"] = "⭐ Legendary"
        self.write.side_effect = [SimpleNamespace(matched_count=1)]
        await self.ns["mclaim"](None, self.message)
        self.rolled.assert_awaited_once_with(1, high_boost=2, high_only=True)
        query, update = self.write.await_args.args
        self.assertEqual(query["daily_claim_count"], {"$lt": 2})
        self.assertEqual(update["$inc"]["daily_claim_count"], 1)
        self.assertEqual(update["$set"]["pity_count"], 0)

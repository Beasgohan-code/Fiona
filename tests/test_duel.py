"""Coin flip commits the net outcome only when the full bet is affordable."""
import html
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from tests.waifu_test_helpers import load_symbols


class DuelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.write = AsyncMock(return_value={"balance": 108})
        self.photo = AsyncMock()
        self.panel = AsyncMock()
        self.notice = AsyncMock()
        self.rng = SimpleNamespace(random=lambda: 0.25)
        self.ns = load_symbols("modules/duel.py", {
            "Client": object, "Message": object, "html": html, "_rng": self.rng,
            "get_effective_lang": AsyncMock(return_value="en"), "is_user_blocklisted": AsyncMock(return_value=False),
            "user_collection": SimpleNamespace(find_one_and_update=self.write),
            "ReturnDocument": SimpleNamespace(AFTER=True),
            "enums": SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")),
            "tr": lambda text, _lang: text, "tr_panel": lambda text, _lang: text,
            "premium_text": str, "rich_card": lambda _title, body, _icon: body,
            "rich_quote": str, "sans_bold": str,
            "reply_notice": self.notice, "reply_panel": self.panel, "reply_photo_panel": self.photo,
            "DUEL_IMAGE_URL": "https://example.test/coin.jpg",
        }, "FLIP_MIN_BET", "FLIP_PAYOUT_PERCENT", "_MAX_BET", "_send_card", "flip_command")

    async def flip(self, *args):
        await self.ns["flip_command"](None, SimpleNamespace(
            command=["flip", *args], from_user=SimpleNamespace(id=7, first_name="<Collector>"),
        ))

    async def test_heads_credits_only_the_net_profit_in_one_write(self):
        await self.flip("11")
        self.write.assert_awaited_once()
        query, update = self.write.await_args.args
        self.assertEqual(query, {"id": 7, "balance": {"$gte": 11}})
        self.assertEqual(update, {"$inc": {"balance": 8}})  # floor(11 × 1.8) - 11
        caption = self.photo.await_args.kwargs["caption"]
        self.assertIn("Heads", caption)
        self.assertIn("&lt;Collector&gt;", caption)

    async def test_tails_takes_the_bet_and_falls_back_without_another_write(self):
        self.rng.random = lambda: 0.75
        self.photo.side_effect = RuntimeError("media blocked")
        self.write.return_value = {"balance": 90}
        await self.flip("10")
        self.write.assert_awaited_once()
        self.assertEqual(self.write.await_args.args[1], {"$inc": {"balance": -10}})
        self.assertIn("Tails", self.panel.await_args.args[1])

    async def test_unaffordable_bet_cannot_pay_out(self):
        self.write.return_value = None
        await self.flip("1,000")
        self.write.assert_awaited_once()
        self.photo.assert_not_awaited()
        self.assertIn("Not enough", self.notice.await_args.args[1])

    async def test_invalid_amounts_are_not_sent_to_mongo(self):
        for args in ((), ("9",), ("-500",), ("oops",), ("9" * 50,), ("20", "30")):
            await self.flip(*args)
        self.write.assert_not_awaited()
        self.assertEqual(self.panel.await_count, 6)

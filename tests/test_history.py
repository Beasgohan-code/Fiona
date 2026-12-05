"""Trade history is private, directional, and recorded only after a completed swap."""
from datetime import datetime, timezone
import html
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from tests.waifu_test_helpers import WAIFU, load_symbols

TRADE_ID = "trade-123"


class TradeLogTests(unittest.TestCase):
    def setUp(self):
        self.src = (WAIFU / "modules/trade.py").read_text(encoding="utf-8")

    def test_history_is_recorded_only_after_both_durable_snapshots(self):
        settle = self.src[self.src.index("async def _settle_trade"):self.src.index("async def auto_cancel_trade")]
        sender = settle.index("sender_result = await _apply_snapshot")
        receiver = settle.index("receiver_result = await _apply_snapshot")
        history = settle.index("await _record_trade(")
        complete = settle.index('_terminal_updates("complete")', history)
        self.assertLess(sender, receiver)
        self.assertLess(receiver, history)
        self.assertLess(history, complete)

    def test_trade_history_uses_idempotent_upsert_and_actual_copies(self):
        record = self.src[self.src.index("async def _record_trade"):self.src.index("async def _settle_trade")]
        self.assertIn('"_id": str(trade_id)', record)
        self.assertIn('"sender_char_name": str(offered.get("name")', record)
        self.assertIn('"receiver_char_name": str(requested.get("name")', record)
        self.assertIn("$setOnInsert", record)
        self.assertIn("upsert=True", record)

    def test_gift_history_stays_private(self):
        src = (WAIFU / "modules/gift.py").read_text(encoding="utf-8")
        self.assertIn("Gift history is intentionally not persisted", src)
        self.assertNotIn("trade_log", src)
        self.assertNotIn("gift_log", src)


class HistoryCardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.entry = {"sender_id": 1, "receiver_id": 2, "sender_char_name": "<Offered>", "sender_char_id": "5",
                      "receiver_char_name": "Requested", "receiver_char_id": "12", "ts": datetime(2026, 11, 26)}
        self.cursor = Mock()
        self.cursor.sort.return_value = self.cursor
        self.cursor.limit.return_value = self.cursor
        self.cursor.to_list = AsyncMock(return_value=[self.entry])
        self.find = Mock(return_value=self.cursor)
        self.panel = AsyncMock()
        self.notice = AsyncMock()
        self.indexes = AsyncMock()
        self.ns = load_symbols("modules/history.py", {
            "Client": object, "Message": object, "html": html, "datetime": datetime,
            "db": {"trade_log": SimpleNamespace(find=self.find)}, "_ensure_indexes": self.indexes,
            "get_effective_lang": AsyncMock(return_value="en"),
            "tr": lambda text, _lang: text, "tr_panel": lambda text, _lang: text,
            "enums": SimpleNamespace(ChatType=SimpleNamespace(PRIVATE="private"), ParseMode=SimpleNamespace(HTML="HTML")),
            "rich_card": lambda _title, body, _icon: body,
            "premium_text": str, "reply_panel": self.panel, "reply_notice": self.notice,
        }, "HISTORY_LIMIT", "_trade_entry", "history_command")

    async def open(self, uid, chat_type="private"):
        await self.ns["history_command"](None, SimpleNamespace(from_user=SimpleNamespace(id=uid), chat=SimpleNamespace(type=chat_type)))

    async def test_both_participants_see_their_own_view_newest_first(self):
        await self.open(1)
        self.assertIn("Gave <b>&lt;Offered&gt;</b>", self.panel.await_args.args[1])
        await self.open(2)
        self.find.assert_called_with({"$or": [{"sender_id": 2}, {"receiver_id": 2}]})
        self.cursor.sort.assert_called_with("ts", -1)
        self.cursor.limit.assert_called_with(10)
        body = self.panel.await_args.args[1]
        self.assertIn("Gave <b>Requested</b>", body)
        self.assertIn("Received <b>&lt;Offered&gt;</b>", body)
        self.assertIn("2026-11-26 UTC", body)

    async def test_group_requests_never_read_trade_records(self):
        await self.open(1, "group")
        self.find.assert_not_called()
        self.panel.assert_not_awaited()
        self.assertIn("private chat", self.notice.await_args.args[1])

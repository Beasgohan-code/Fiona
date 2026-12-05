"""Behavioral tests for the durable character-trade settlement path.

The module is loaded with small Pyrogram/Mongo stubs so the tests exercise the
production settlement and callback functions without network services.
"""
from __future__ import annotations

import asyncio
import copy
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRADE_FILE = ROOT / "waifu" / "aoiwaifu" / "modules" / "trade.py"


def _value_matches(value, condition, *, present=True):
    if isinstance(condition, dict) and any(str(key).startswith("$") for key in condition):
        for operator, operand in condition.items():
            if operator == "$in":
                values = value if isinstance(value, list) else [value]
                if not any(item in operand for item in values):
                    return False
            elif operator == "$ne":
                if value == operand or (isinstance(value, list) and operand in value):
                    return False
            elif operator == "$exists":
                if bool(operand) != present:
                    return False
            elif operator == "$gt":
                if value is None or value <= operand:
                    return False
            elif operator == "$lte":
                if value is None or value > operand:
                    return False
            else:
                raise NotImplementedError(operator)
        return True
    if isinstance(value, list) and not isinstance(condition, list):
        return condition in value
    return value == condition


def _matches(document, query):
    for key, condition in (query or {}).items():
        if key == "$or":
            if not any(_matches(document, branch) for branch in condition):
                return False
            continue
        present = key in document
        if not _value_matches(document.get(key), condition, present=present):
            return False
    return True


def _apply_update(document, update, *, inserting=False):
    if inserting:
        for key, value in (update.get("$setOnInsert") or {}).items():
            document.setdefault(key, copy.deepcopy(value))
    for key, value in (update.get("$set") or {}).items():
        document[key] = copy.deepcopy(value)
    for key, value in (update.get("$addToSet") or {}).items():
        items = document.setdefault(key, [])
        if not isinstance(items, list):
            items = document[key] = [items]
        if value not in items:
            items.append(copy.deepcopy(value))
    for key, value in (update.get("$pull") or {}).items():
        items = document.get(key, [])
        if isinstance(items, list):
            document[key] = [item for item in items if item != value]
    for key in (update.get("$unset") or {}):
        document.pop(key, None)


class _Cursor:
    def __init__(self, documents):
        self.documents = list(documents)

    def limit(self, count):
        self.documents = self.documents[:count]
        return self

    async def to_list(self, length=None):
        return copy.deepcopy(self.documents if length is None else self.documents[:length])


class _Result(types.SimpleNamespace):
    pass


class _Collection:
    def __init__(self, *, fail_participant_index=False):
        self.documents = []
        self.indexes = []
        self.fail_participant_index = fail_participant_index

    async def create_index(self, keys, **kwargs):
        self.indexes.append((keys, kwargs))
        if keys == "participants" and kwargs.get("unique"):
            if self.fail_participant_index:
                raise RuntimeError("index permission denied")
            seen = {}
            for document in self.documents:
                if document.get("status") not in {"pending", "settling"}:
                    continue
                participants = document.get("participants")
                if not isinstance(participants, list):
                    raise RuntimeError("active operation was not backfilled")
                for participant in participants:
                    if participant in seen and seen[participant] != document.get("_id"):
                        raise RuntimeError("active participant conflict")
                    seen[participant] = document.get("_id")
        return "index"

    def find(self, query=None, projection=None):
        matches = [doc for doc in self.documents if _matches(doc, query or {})]
        return _Cursor(matches)

    async def find_one(self, query, projection=None):
        for document in self.documents:
            if _matches(document, query):
                if projection:
                    included = {key for key, value in projection.items() if value and key != "_id"}
                    result = {"_id": document.get("_id")}
                    result.update({key: copy.deepcopy(document[key]) for key in included if key in document})
                    return result
                return copy.deepcopy(document)
        return None

    async def insert_one(self, document):
        row = copy.deepcopy(document)
        row.setdefault("_id", f"row-{len(self.documents) + 1}")
        self.documents.append(row)
        return _Result(inserted_id=row["_id"])

    async def update_one(self, query, update, upsert=False):
        for document in self.documents:
            if _matches(document, query):
                _apply_update(document, update)
                return _Result(matched_count=1, modified_count=1, upserted_id=None)
        if not upsert:
            return _Result(matched_count=0, modified_count=0, upserted_id=None)
        document = {
            key: copy.deepcopy(value)
            for key, value in (query or {}).items()
            if not str(key).startswith("$") and not isinstance(value, dict)
        }
        _apply_update(document, update, inserting=True)
        document.setdefault("_id", f"row-{len(self.documents) + 1}")
        self.documents.append(document)
        return _Result(matched_count=0, modified_count=0, upserted_id=document["_id"])

    async def update_many(self, query, update):
        count = 0
        for document in self.documents:
            if _matches(document, query):
                _apply_update(document, update)
                count += 1
        return _Result(matched_count=count, modified_count=count)


class _FakeClient:
    def on_message(self, *_args, **_kwargs):
        return lambda function: function

    def on_callback_query(self, *_args, **_kwargs):
        return lambda function: function


class _FakeDB:
    def __init__(self, collections):
        self.collections = collections

    def __getitem__(self, name):
        return self.collections[name]


def _load_trade_module(*, fail_participant_index=False):
    user_collection = _Collection()
    trade_operations = _Collection(fail_participant_index=fail_participant_index)
    trade_log = _Collection()
    client = _FakeClient()
    fake_pyrogram = types.ModuleType("pyrogram")
    fake_pyrogram.filters = types.SimpleNamespace(
        command=lambda *_a, **_k: object(),
        create=lambda *_a, **_k: object(),
    )
    fake_enums = types.ModuleType("pyrogram.enums")
    fake_enums.ParseMode = types.SimpleNamespace(HTML="HTML")
    fake_types = types.ModuleType("pyrogram.types")
    fake_types.InlineKeyboardMarkup = lambda keyboard: keyboard
    fake_pyrogram.enums = fake_enums
    fake_pyrogram.types = fake_types

    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.user_collection = user_collection
    aoiwaifu.ZYRO = client
    aoiwaifu.db = _FakeDB({"trade_operations": trade_operations, "trade_log": trade_log})
    admin_pkg = types.ModuleType("aoiwaifu.admin")
    admin_pkg.__path__ = []
    blocklist = types.ModuleType("aoiwaifu.admin.blocklist")
    blocklist.is_user_blocklisted = _not_blocklisted
    unit_pkg = types.ModuleType("aoiwaifu.unit")
    unit_pkg.__path__ = []
    language = types.ModuleType("aoiwaifu.unit.aoi_lang")
    language.get_effective_lang = _english
    language.t = lambda text: text
    language.tr = lambda text, _lang=None: text
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.reply_panel = _unused_async
    rich_ui.edit_panel = _unused_async
    rich_ui.premium_button = lambda *a, **k: (a, k)
    rich_ui.premium_text = lambda text: text
    rich_ui.rich_card = lambda title, body, *_a: f"{title}\n{body}"
    rich_ui.reply_notice = _record_notice
    rich_ui.user_mention = lambda user, fallback="User": getattr(user, "first_name", fallback)

    modules = {
        "pyrogram": fake_pyrogram,
        "pyrogram.enums": fake_enums,
        "pyrogram.types": fake_types,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.admin": admin_pkg,
        "aoiwaifu.admin.blocklist": blocklist,
        "aoiwaifu.unit": unit_pkg,
        "aoiwaifu.unit.aoi_lang": language,
        "aoiwaifu.unit.rich_ui": rich_ui,
    }
    saved = {name: sys.modules.get(name) for name in modules}
    sys.modules.update(modules)
    try:
        module = types.ModuleType("trade_under_test")
        exec(compile(TRADE_FILE.read_text(encoding="utf-8"), str(TRADE_FILE), "exec"), module.__dict__)
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
    return module, user_collection, trade_operations, trade_log


async def _not_blocklisted(_user_id):
    return False


async def _english(_update):
    return "en"


async def _unused_async(*_args, **_kwargs):
    return types.SimpleNamespace(id=10)


async def _record_notice(*_args, **_kwargs):
    return None


class TradeSettlementTests(unittest.TestCase):
    def test_pending_trade_swaps_characters_once_and_records_private_history(self):
        module, users, operations, history = _load_trade_module()

        async def scenario():
            await users.insert_one({"id": 1, "characters": [{"id": "a", "name": "A"}, {"id": "c", "name": "C"}]})
            await users.insert_one({"id": 2, "characters": [{"id": "b", "name": "B"}]})
            await operations.insert_one({
                "_id": "swap-1", "status": "pending", "sender_id": 1, "receiver_id": 2,
                "sender_char_id": "a", "receiver_char_id": "b", "participants": [1, 2],
                "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5),
            })
            first = await module._settle_trade("swap-1")
            second = await module._settle_trade("swap-1")
            return first, second

        first, second = asyncio.run(scenario())
        self.assertEqual(first["status"], "complete")
        self.assertEqual(second["status"], "complete")
        sender = next(row for row in users.documents if row["id"] == 1)
        receiver = next(row for row in users.documents if row["id"] == 2)
        self.assertEqual([item["id"] for item in sender["characters"]], ["c", "b"])
        self.assertEqual([item["id"] for item in receiver["characters"]], ["a"])
        self.assertNotIn("swap-1", sender.get("_trade_pending_ops", []))
        self.assertNotIn("swap-1", receiver.get("_trade_pending_ops", []))
        self.assertEqual(len(history.documents), 1)
        self.assertEqual(operations.documents[0]["status"], "complete")

    def test_settling_operation_recovers_after_sender_write(self):
        module, users, operations, history = _load_trade_module()

        async def scenario():
            await users.insert_one({
                "id": 1,
                "characters": [{"id": "b", "name": "B"}],
                "_trade_pending_ops": ["swap-2"],
            })
            await users.insert_one({"id": 2, "characters": [{"id": "b", "name": "B"}]})
            await operations.insert_one({
                "_id": "swap-2", "status": "settling", "sender_id": 1, "receiver_id": 2,
                "participants": [1, 2],
                "sender_before": [{"id": "a", "name": "A"}],
                "sender_after": [{"id": "b", "name": "B"}],
                "receiver_before": [{"id": "b", "name": "B"}],
                "receiver_after": [{"id": "a", "name": "A"}],
                "offered_character": {"id": "a", "name": "A"},
                "requested_character": {"id": "b", "name": "B"},
            })
            return await module._settle_trade("swap-2")

        result = asyncio.run(scenario())
        self.assertEqual(result["status"], "complete")
        self.assertEqual([row["id"] for row in users.documents[1]["characters"]], ["a"])
        self.assertEqual(len(history.documents), 1)
        self.assertEqual(operations.documents[0]["status"], "complete")

    def test_legacy_naive_expiry_is_treated_as_utc(self):
        module, *_ = _load_trade_module()
        naive = datetime(2026, 11, 26, 12, 0, 0)
        aware = module._as_utc(naive)
        self.assertEqual(aware, naive.replace(tzinfo=timezone.utc))
        self.assertIsNone(module._as_utc("not a timestamp"))

    def test_all_legacy_active_offers_are_backfilled_before_unique_index(self):
        module, _users, operations, _history = _load_trade_module()

        async def scenario():
            for index in range(1005):
                await operations.insert_one({
                    "_id": f"legacy-{index}", "status": "pending",
                    "sender_id": index * 2 + 1, "receiver_id": index * 2 + 2,
                })
            return await module._ensure_indexes()

        ready = asyncio.run(scenario())
        self.assertTrue(ready)
        self.assertTrue(all(len(row.get("participants", [])) == 2 for row in operations.documents))
        index_names = [kwargs.get("name") for _keys, kwargs in operations.indexes]
        self.assertIn("active_trade_participants", index_names)

    def test_failed_unique_index_prevents_new_trade_offer(self):
        module, users, operations, _history = _load_trade_module(fail_participant_index=True)

        async def scenario():
            await users.insert_one({"id": 1, "characters": [{"id": "a", "name": "A"}]})
            await users.insert_one({"id": 2, "characters": [{"id": "b", "name": "B"}]})
            sender = types.SimpleNamespace(id=1, first_name="Sender", username=None)
            receiver = types.SimpleNamespace(id=2, first_name="Receiver", username=None)
            reply = types.SimpleNamespace(from_user=receiver)
            message = types.SimpleNamespace(
                from_user=sender,
                reply_to_message=reply,
                command=["trade", "a", "b"],
                chat=types.SimpleNamespace(id=-1001),
            )
            return await module.trade(None, message)

        result = asyncio.run(scenario())
        self.assertIsNone(result)
        self.assertEqual(operations.documents, [])

    def test_nonrecipient_cannot_confirm_after_restart(self):
        module, _users, operations, _history = _load_trade_module()
        calls = []

        class Callback:
            data = "confirm_trade_swap-3"
            from_user = types.SimpleNamespace(id=99)
            message = None

            async def answer(self, text, show_alert=False):
                calls.append((text, show_alert))

        async def scenario():
            await operations.insert_one({
                "_id": "swap-3", "status": "pending", "sender_id": 1, "receiver_id": 2,
                "participants": [1, 2], "sender_char_id": "a", "receiver_char_id": "b",
            })
            settlement_calls = []

            async def should_not_settle(_trade_id):
                settlement_calls.append(True)
                return {"status": "complete"}

            module._settle_trade = should_not_settle
            await module.on_trade_callback(None, Callback())
            return settlement_calls

        settlement_calls = asyncio.run(scenario())
        self.assertEqual(settlement_calls, [])
        self.assertTrue(calls and calls[-1][1])
        self.assertEqual(operations.documents[0]["status"], "pending")

    def test_nonparticipant_cannot_decline(self):
        module, _users, operations, _history = _load_trade_module()
        calls = []

        class Callback:
            data = "cancel_trade_swap-4"
            from_user = types.SimpleNamespace(id=99)
            message = None

            async def answer(self, text, show_alert=False):
                calls.append((text, show_alert))

        async def scenario():
            await operations.insert_one({
                "_id": "swap-4", "status": "pending", "sender_id": 1, "receiver_id": 2,
                "participants": [1, 2],
            })
            await module.on_trade_callback(None, Callback())

        asyncio.run(scenario())
        self.assertTrue(calls and calls[-1][1])
        self.assertEqual(operations.documents[0]["status"], "pending")


if __name__ == "__main__":
    unittest.main()

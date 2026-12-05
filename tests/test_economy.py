"""Behavioral coverage for durable wallet credits, claims, and transfers."""
from __future__ import annotations

import asyncio
import copy
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ECONOMY_FILE = ROOT / "waifu" / "aoiwaifu" / "unit" / "economy.py"


def _matches(document, query):
    for key, expected in (query or {}).items():
        if key == "$or":
            if not any(_matches(document, branch) for branch in expected):
                return False
            continue
        present = key in document
        actual = document.get(key)
        if isinstance(expected, dict) and any(str(operator).startswith("$") for operator in expected):
            for operator, operand in expected.items():
                if operator == "$ne":
                    if actual == operand or (isinstance(actual, list) and operand in actual):
                        return False
                elif operator == "$gte":
                    if actual is None or actual < operand:
                        return False
                elif operator == "$gt":
                    if actual is None or actual <= operand:
                        return False
                elif operator == "$lt":
                    if actual is None or actual >= operand:
                        return False
                elif operator == "$in":
                    values = actual if isinstance(actual, list) else [actual]
                    if not any(value in operand for value in values):
                        return False
                else:
                    raise NotImplementedError(operator)
        elif expected is None:
            if present and actual is not None:
                return False
        elif isinstance(actual, list) and not isinstance(expected, list):
            if expected not in actual:
                return False
        elif actual != expected:
            return False
    return True


def _apply(document, update, *, inserting=False):
    if inserting:
        for key, value in (update.get("$setOnInsert") or {}).items():
            document.setdefault(key, copy.deepcopy(value))
    for key, value in (update.get("$set") or {}).items():
        document[key] = copy.deepcopy(value)
    for key, value in (update.get("$inc") or {}).items():
        document[key] = int(document.get(key, 0) or 0) + int(value)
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


class _Cursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    async def to_list(self, length=None):
        return copy.deepcopy(self.rows if length is None else self.rows[:length])


class _Collection:
    def __init__(self):
        self.rows = []
        self.next_id = 0

    async def update_one(self, query, update, upsert=False):
        for row in self.rows:
            if _matches(row, query):
                _apply(row, update)
                return types.SimpleNamespace(matched_count=1, modified_count=1, upserted_id=None)
        if not upsert:
            return types.SimpleNamespace(matched_count=0, modified_count=0, upserted_id=None)
        row = {
            key: copy.deepcopy(value)
            for key, value in (query or {}).items()
            if not str(key).startswith("$") and not isinstance(value, dict)
        }
        _apply(row, update, inserting=True)
        self.next_id += 1
        row.setdefault("_id", f"row-{self.next_id}")
        self.rows.append(row)
        return types.SimpleNamespace(matched_count=0, modified_count=0, upserted_id=row["_id"])

    async def find_one(self, query, projection=None):
        for row in self.rows:
            if not _matches(row, query):
                continue
            if projection:
                selected = {"_id": row.get("_id")}
                selected.update({key: copy.deepcopy(row[key]) for key, enabled in projection.items() if enabled and key in row})
                return selected
            return copy.deepcopy(row)
        return None

    def find(self, query=None, projection=None):
        return _Cursor([row for row in self.rows if _matches(row, query or {})])


class _DB:
    def __init__(self):
        self.collections = {
            "wallet_operations": _Collection(),
            "wallet_transfers": _Collection(),
        }

    def __getitem__(self, name):
        return self.collections[name]


def _load_economy():
    users = _Collection()
    db = _DB()
    fake_package = types.ModuleType("aoiwaifu")
    fake_package.db = db
    fake_package.user_collection = users
    old = sys.modules.get("aoiwaifu")
    sys.modules["aoiwaifu"] = fake_package
    try:
        module = types.ModuleType("economy_under_test")
        exec(compile(ECONOMY_FILE.read_text(encoding="utf-8"), str(ECONOMY_FILE), "exec"), module.__dict__)
    finally:
        if old is None:
            sys.modules.pop("aoiwaifu", None)
        else:
            sys.modules["aoiwaifu"] = old
    return module, users, db


class WalletOperationTests(unittest.TestCase):
    def test_credit_is_idempotent_and_key_reuse_with_new_data_is_rejected(self):
        module, users, _db = _load_economy()

        async def scenario():
            await users.update_one({"id": 7}, {"$setOnInsert": {"balance": 100, "tokens": 5}}, upsert=True)
            first = await module.apply_wallet_delta(
                7, "reward:weekly:7", coins=50, extra_inc={"earned_total": 50},
                extra_set={"last_reward": "week"}, extra_add_to_set={"badges": "weekly"},
            )
            repeat = await module.apply_wallet_delta(
                7, "reward:weekly:7", coins=50, extra_inc={"earned_total": 50},
                extra_set={"last_reward": "week"}, extra_add_to_set={"badges": "weekly"},
            )
            with self.assertRaisesRegex(ValueError, "reused with different data"):
                await module.apply_wallet_delta(7, "reward:weekly:7", coins=500)
            return first, repeat

        first, repeat = asyncio.run(scenario())
        wallet = users.rows[0]
        self.assertTrue(first["applied"])
        self.assertTrue(repeat["already_applied"])
        self.assertEqual(wallet["balance"], 150)
        self.assertEqual(wallet["earned_total"], 50)
        self.assertEqual(wallet["badges"], ["weekly"])
        self.assertEqual(wallet.get("_wallet_pending_ops", []), [])
        self.assertEqual(len(module.wallet_operations.rows), 1)

    def test_uncertain_credit_retries_from_the_user_marker_without_double_pay(self):
        module, users, _db = _load_economy()
        operations = module.wallet_operations
        original_update = operations.update_one
        injected = {"fail": True}

        async def fail_once_on_complete(query, update, upsert=False):
            if injected["fail"] and update.get("$set", {}).get("status") == "complete":
                injected["fail"] = False
                raise RuntimeError("acknowledgement timeout")
            return await original_update(query, update, upsert=upsert)

        operations.update_one = fail_once_on_complete

        async def scenario():
            await users.update_one({"id": 3}, {"$setOnInsert": {"balance": 0, "tokens": 0}}, upsert=True)
            with self.assertRaisesRegex(RuntimeError, "timeout"):
                await module.apply_wallet_delta(3, "daily:3:2026-11-26", coins=100)
            after_timeout = copy.deepcopy(users.rows[0])
            retry = await module.apply_wallet_delta(3, "daily:3:2026-11-26", coins=100)
            return after_timeout, retry

        after_timeout, retry = asyncio.run(scenario())
        self.assertEqual(after_timeout["balance"], 100)
        self.assertIn("daily:3:2026-11-26", after_timeout["_wallet_pending_ops"])
        self.assertTrue(retry["already_applied"])
        self.assertEqual(users.rows[0]["balance"], 100)
        self.assertEqual(users.rows[0].get("_wallet_pending_ops", []), [])
        self.assertEqual(module.wallet_operations.rows[0]["status"], "complete")

    def test_insufficient_debit_is_terminal_and_never_changes_balance(self):
        module, users, _db = _load_economy()

        async def scenario():
            await users.update_one({"id": 4}, {"$setOnInsert": {"balance": 25, "tokens": 0}}, upsert=True)
            first = await module.apply_wallet_delta(4, "transfer:debit", coins=-50, require_coins=50)
            retry = await module.apply_wallet_delta(4, "transfer:debit", coins=-50, require_coins=50)
            return first, retry

        first, retry = asyncio.run(scenario())
        self.assertFalse(first["ok"])
        self.assertFalse(retry["ok"])
        self.assertEqual(first["reason"], "insufficient_balance")
        self.assertEqual(users.rows[0]["balance"], 25)
        self.assertEqual(module.wallet_operations.rows[0]["status"], "failed")


class WalletClaimTests(unittest.TestCase):
    def test_reward_claim_and_same_window_duplicate_are_atomic(self):
        module, users, _db = _load_economy()
        claimed_at = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
        window_start = claimed_at.replace(hour=0)

        async def scenario():
            await users.update_one({"id": 8}, {"$setOnInsert": {"balance": 0, "tokens": 0}}, upsert=True)
            first = await module.claim_wallet_reward(
                8, "daily:8:2026-11-26", claim_field="last_daily", window_start=window_start,
                claimed_at=claimed_at, coins=100, extra_set={"daily_streak": 1},
            )
            same = await module.claim_wallet_reward(
                8, "daily:8:2026-11-26", claim_field="last_daily", window_start=window_start,
                claimed_at=claimed_at, coins=100, extra_set={"daily_streak": 1},
            )
            other_key = await module.claim_wallet_reward(
                8, "daily:8:duplicate", claim_field="last_daily", window_start=window_start,
                claimed_at=claimed_at, coins=100,
            )
            return first, same, other_key

        first, same, other_key = asyncio.run(scenario())
        self.assertTrue(first["claimed"])
        self.assertFalse(same["claimed"])
        self.assertEqual(other_key["reason"], "already_claimed")
        self.assertEqual(users.rows[0]["balance"], 100)
        self.assertEqual(users.rows[0]["daily_streak"], 1)
        self.assertEqual(users.rows[0]["last_daily"], claimed_at)
        self.assertEqual(len(module.wallet_operations.rows), 2)
        self.assertTrue(all(row["status"] in {"complete", "failed"} for row in module.wallet_operations.rows))


class WalletTransferTests(unittest.TestCase):
    def test_transfer_debits_and_credits_once_even_when_replayed(self):
        module, users, _db = _load_economy()

        async def scenario():
            await users.update_one({"id": 1}, {"$setOnInsert": {"balance": 100, "tokens": 0}}, upsert=True)
            await users.update_one({"id": 2}, {"$setOnInsert": {"balance": 5, "tokens": 0}}, upsert=True)
            first = await module.create_wallet_transfer("pay:1:-100:55", 1, 2, 30)
            repeated = await module.create_wallet_transfer("pay:1:-100:55", 1, 2, 30)
            return first, repeated

        first, repeated = asyncio.run(scenario())
        self.assertEqual(first["status"], "complete")
        self.assertEqual(repeated["status"], "complete")
        self.assertEqual({row["id"]: row["balance"] for row in users.rows}, {1: 70, 2: 35})
        self.assertEqual(len(module.wallet_operations.rows), 2)
        self.assertEqual(len(module.wallet_transfers.rows), 1)

    def test_credit_failure_retries_after_debit_without_debiting_twice(self):
        module, users, _db = _load_economy()
        original_apply = module.apply_wallet_delta
        fail_credit = {"value": True}

        async def fail_recipient_once(user_id, *args, **kwargs):
            if int(user_id) == 2 and fail_credit["value"]:
                fail_credit["value"] = False
                raise RuntimeError("recipient db timeout")
            return await original_apply(user_id, *args, **kwargs)

        module.apply_wallet_delta = fail_recipient_once

        async def scenario():
            await users.update_one({"id": 1}, {"$setOnInsert": {"balance": 90, "tokens": 0}}, upsert=True)
            await users.update_one({"id": 2}, {"$setOnInsert": {"balance": 10, "tokens": 0}}, upsert=True)
            with self.assertRaisesRegex(RuntimeError, "recipient db timeout"):
                await module.create_wallet_transfer("pay:1:-100:56", 1, 2, 40)
            mid = {row["id"]: row["balance"] for row in users.rows}
            result = await module.settle_wallet_transfer("pay:1:-100:56")
            return mid, result

        mid, result = asyncio.run(scenario())
        self.assertEqual(mid, {1: 50, 2: 10})
        self.assertEqual(result["status"], "complete")
        self.assertEqual({row["id"]: row["balance"] for row in users.rows}, {1: 50, 2: 50})
        self.assertEqual(len(module.wallet_operations.rows), 2)


if __name__ == "__main__":
    unittest.main()

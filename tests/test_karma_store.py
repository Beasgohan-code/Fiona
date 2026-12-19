"""Mongo adapter tests for per-group, replaceable karma votes."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class DuplicateKeyError(Exception):
    pass
STORE_PATH = ROOT / "waifu/aoiwaifu/unit/karma_store.py"


class _Cursor:
    def __init__(self, documents):
        self.documents = list(documents)

    async def to_list(self, length=None):
        return self.documents[:length] if length is not None else self.documents


class _Result:
    def __init__(self, matched_count=0, modified_count=0):
        self.matched_count = matched_count
        self.modified_count = modified_count


class _Collection:
    def __init__(self):
        self.indexes = []
        self.votes = {}
        self.race_once = False
        self.pipeline = None

    async def create_index(self, keys, **kwargs):
        self.indexes.append((keys, kwargs))
        return kwargs.get("name")

    async def find_one(self, query, projection=None):
        key = (int(query["chat_id"]), int(query["voter_id"]), int(query["target_id"]))
        row = self.votes.get(key)
        return dict(row) if row else None

    async def update_one(self, query, update, upsert=False):
        key = (int(query["chat_id"]), int(query["voter_id"]), int(query["target_id"]))
        row = self.votes.get(key)
        if row is None and self.race_once and upsert:
            self.race_once = False
            self.votes[key] = dict(update["$set"])
            raise DuplicateKeyError("simulated concurrent insert")
        if row is None:
            if not upsert:
                return _Result()
            row = {}
            self.votes[key] = row
        row.update(update["$set"])
        return _Result(matched_count=1, modified_count=1)

    def aggregate(self, pipeline):
        self.pipeline = pipeline
        rows = list(self.votes.values())
        for stage in pipeline:
            if "$match" in stage:
                rows = [
                    row for row in rows
                    if all(row.get(key) == value for key, value in stage["$match"].items())
                ]
            elif "$sort" in stage:
                for key, direction in reversed(list(stage["$sort"].items())):
                    rows.sort(key=lambda row: row.get(key), reverse=int(direction) < 0)
            elif "$group" in stage:
                spec = stage["$group"]
                group_expr = spec["_id"]
                key_field = group_expr[1:] if isinstance(group_expr, str) and group_expr.startswith("$") else None
                grouped = {}
                for row in rows:
                    group_key = row.get(key_field) if key_field else None
                    item = grouped.setdefault(group_key, {"_id": group_key})
                    for name, operation in spec.items():
                        if name == "_id":
                            continue
                        if "$sum" in operation:
                            value = operation["$sum"]
                            item[name] = item.get(name, 0) + (row.get(value[1:]) or 0 if isinstance(value, str) and value.startswith("$") else value)
                        elif "$first" in operation and name not in item:
                            field = operation["$first"]
                            item[name] = row.get(field[1:]) if isinstance(field, str) and field.startswith("$") else field
                rows = list(grouped.values())
            elif "$limit" in stage:
                rows = rows[: int(stage["$limit"])]
        return _Cursor(rows)


def _load_store(collection):
    fake_db = {"group_karma_votes": collection}
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.db = fake_db
    module = types.ModuleType("karma_store_under_test")
    spec = importlib.util.spec_from_file_location(module.__name__, STORE_PATH)
    with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
        spec.loader.exec_module(module)
    return module, aoiwaifu


class KarmaStoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_votes_are_unique_replaceable_and_idempotent(self):
        collection = _Collection()
        module, aoiwaifu = _load_store(collection)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            first = await module.apply_vote(
                chat_id=-1001, voter_id=10, target_id=20, target_name="Ada", vote=1, now=1
            )
            repeated = await module.apply_vote(
                chat_id=-1001, voter_id=10, target_id=20, target_name="Ada", vote=1, now=2
            )
            switched = await module.apply_vote(
                chat_id=-1001, voter_id=10, target_id=20, target_name="Ada Lovelace", vote=-1, now=3
            )
            self.assertTrue(first["changed"])
            self.assertFalse(repeated["changed"])
            self.assertEqual(switched["previous_vote"], 1)
            self.assertEqual(len(collection.votes), 1)
            self.assertEqual(next(iter(collection.votes.values()))["vote"], -1)
            self.assertEqual(next(iter(collection.votes.values()))["target_name"], "Ada Lovelace")
            self.assertEqual(await module.get_karma(chat_id=-1001, user_id=20), -1)
            self.assertEqual(len(collection.indexes), 2)

    async def test_duplicate_key_race_retries_as_an_update(self):
        collection = _Collection()
        collection.race_once = True
        module, aoiwaifu = _load_store(collection)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            result = await module.apply_vote(
                chat_id=-10, voter_id=2, target_id=3, target_name="Member", vote=1
            )
        self.assertTrue(result["changed"])
        self.assertEqual(len(collection.votes), 1)
        self.assertEqual(next(iter(collection.votes.values()))["vote"], 1)

    async def test_self_votes_invalid_values_and_invalid_ids_are_rejected(self):
        module, aoiwaifu = _load_store(_Collection())
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            with self.assertRaises(ValueError):
                await module.apply_vote(chat_id=-1, voter_id=2, target_id=2, target_name="Self", vote=1)
            with self.assertRaises(ValueError):
                await module.apply_vote(chat_id=-1, voter_id=2, target_id=3, target_name="Member", vote=0)
            with self.assertRaises(ValueError):
                await module.apply_vote(chat_id=-1, voter_id=0, target_id=3, target_name="Member", vote=-1)

    async def test_top_karma_is_scoped_and_bounded(self):
        collection = _Collection()
        module, aoiwaifu = _load_store(collection)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            await module.apply_vote(chat_id=-1, voter_id=1, target_id=10, target_name="Ten", vote=1, now=1)
            await module.apply_vote(chat_id=-1, voter_id=2, target_id=10, target_name="Ten", vote=1, now=2)
            await module.apply_vote(chat_id=-1, voter_id=1, target_id=11, target_name="Eleven", vote=-1, now=3)
            await module.apply_vote(chat_id=-2, voter_id=3, target_id=12, target_name="Other group", vote=1, now=4)
            rows = await module.top_karma(chat_id=-1, limit=500)
        self.assertEqual(rows, [
            {"user_id": 10, "name": "Ten", "karma": 2},
            {"user_id": 11, "name": "Eleven", "karma": -1},
        ])
        self.assertEqual(collection.pipeline[0], {"$match": {"chat_id": -1}})
        self.assertEqual(collection.pipeline[-1], {"$limit": 25})


if __name__ == "__main__":
    unittest.main()

"""Mongo adapter tests for arcade score events and WordSeek history."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class DuplicateKeyError(Exception):
    pass
STORE_PATH = ROOT / "waifu/aoiwaifu/unit/word_game_store.py"


class _FakeCursor:
    def __init__(self, documents):
        self.documents = list(documents)

    async def to_list(self, length=None):
        return self.documents[:length] if length is not None else self.documents


class _FakeSuggestionCursor:
    def __init__(self, documents):
        self.documents = list(documents)

    def sort(self, field, direction):
        self.documents.sort(key=lambda row: row.get(field, 0), reverse=int(direction) < 0)
        return self

    def limit(self, count):
        self.documents = self.documents[: int(count)]
        return self

    async def to_list(self, length=None):
        return self.documents[:length] if length is not None else self.documents


class _FakeSuggestionCollection:
    def __init__(self):
        self.indexes = []
        self.documents = {}

    async def create_index(self, keys, **kwargs):
        self.indexes.append((keys, kwargs))
        return kwargs.get("name")

    async def insert_one(self, document):
        key = document["_id"]
        if key in self.documents:
            raise DuplicateKeyError("duplicate suggestion")
        self.documents[key] = dict(document)
        return types.SimpleNamespace(inserted_id=key)

    async def find_one(self, query, projection=None):
        key = query.get("_id") or query.get("word")
        document = self.documents.get(key)
        if not document or any(document.get(field) != value for field, value in query.items() if field != "_id"):
            return None
        return dict(document)

    def find(self, query, projection=None):
        rows = [
            dict(document)
            for document in self.documents.values()
            if all(document.get(field) == value for field, value in query.items())
        ]
        return _FakeSuggestionCursor(rows)

    async def update_one(self, query, update, **kwargs):
        document = self.documents.get(query.get("_id"))
        if not document or any(document.get(field) != value for field, value in query.items() if field != "_id"):
            return types.SimpleNamespace(matched_count=0, modified_count=0)
        document.update(update.get("$set", {}))
        return types.SimpleNamespace(matched_count=1, modified_count=1)


class _FakeCollection:
    def __init__(self):
        self.indexes = []
        self.events = []
        self.history = {}
        self.pipeline = None
        self.aggregate_result = []

    async def create_index(self, keys, **kwargs):
        self.indexes.append((keys, kwargs))
        return kwargs.get("name")

    async def insert_one(self, document):
        self.events.append(dict(document))
        return types.SimpleNamespace(inserted_id=len(self.events))

    def aggregate(self, pipeline):
        self.pipeline = pipeline
        return _FakeCursor(self.aggregate_result)

    async def find_one(self, query, projection=None):
        document = self.history.get(int(query["chat_id"]))
        return dict(document) if document else None

    async def update_one(self, query, update, upsert=False):
        chat_id = int(query["chat_id"])
        document = self.history.setdefault(chat_id, {"chat_id": chat_id, "words": []})
        push = update.get("$push", {}).get("words")
        if push:
            document["words"].extend(push["$each"])
            if "$slice" in push:
                document["words"] = document["words"][push["$slice"] :]
        document.update(update.get("$set", {}))
        return types.SimpleNamespace(matched_count=1)


def _load_store(collection, suggestions=None):
    fake_db = {
        "word_game_score_events": collection,
        "wordseek_history": collection,
        "wordseek_suggestions": suggestions or _FakeSuggestionCollection(),
    }
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.db = fake_db
    module = types.ModuleType("word_game_store_under_test")
    spec = importlib.util.spec_from_file_location(module.__name__, STORE_PATH)
    with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
        spec.loader.exec_module(module)
    return module, aoiwaifu


class WordGameStoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_score_events_are_saved_and_leaderboard_query_is_scoped(self):
        collection = _FakeCollection()
        module, aoiwaifu = _load_store(collection)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            await module.record_score_event(
                chat_id=-1001,
                user_id=42,
                name="A & B",
                points=24,
                game="wordseek",
                length=5,
                ts=1_700_000_000,
            )
            self.assertEqual(collection.events[0]["name"], "A & B")
            self.assertEqual(collection.events[0]["game"], "wordseek")
            self.assertEqual(collection.events[0]["length"], 5)
            self.assertEqual(len(collection.indexes), 3)

            collection.aggregate_result = [{"_id": 42, "name": "A & B", "points": 24}]
            result = await module.leaderboard(
                chat_id=-1001,
                game="wordseek",
                length=5,
                period="week",
                scope="chat",
            )
            match = collection.pipeline[0]["$match"]
            self.assertEqual(match["chat_id"], -1001)
            self.assertEqual(match["game"], "wordseek")
            self.assertEqual(match["length"], 5)
            self.assertIn("$gte", match["ts"])
            self.assertEqual(result[0]["points"], 24)

    async def test_word_history_is_capped_and_keeps_recent_targets(self):
        collection = _FakeCollection()
        module, aoiwaifu = _load_store(collection)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            for index in range(15):
                await module.wordseek_add_history(-42, f"word{index}")
            self.assertEqual(
                await module.wordseek_get_history(-42),
                [f"word{index}" for index in range(3, 15)],
            )

    async def test_user_score_filters_by_game_and_word_length(self):
        collection = _FakeCollection()
        module, aoiwaifu = _load_store(collection)
        collection.aggregate_result = [{"_id": None, "points": 31}]
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            score = await module.user_score(chat_id=6, user_id=9, game="wordseek", length=4)
        self.assertEqual(score, 31)
        self.assertEqual(
            collection.pipeline[0]["$match"],
            {"chat_id": 6, "user_id": 9, "game": "wordseek", "length": 4},
        )

    async def test_user_stats_aggregates_solves_average_and_best(self):
        collection = _FakeCollection()
        module, aoiwaifu = _load_store(collection)
        collection.aggregate_result = [
            {"_id": None, "points": 47, "solves": 3, "average": 15.666, "best": 24}
        ]
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            stats = await module.user_stats(chat_id=6, user_id=9, game="wordseek", length=5)
        self.assertEqual(stats, {"points": 47, "solves": 3, "average": 15.666, "best": 24})
        self.assertEqual(
            collection.pipeline[0]["$match"],
            {"chat_id": 6, "user_id": 9, "game": "wordseek", "length": 5},
        )
        group = collection.pipeline[1]["$group"]
        self.assertEqual(group["solves"], {"$sum": 1})
        self.assertEqual(group["average"], {"$avg": "$points"})
        self.assertEqual(group["best"], {"$max": "$points"})

    async def test_user_stats_returns_zero_values_without_events(self):
        collection = _FakeCollection()
        module, aoiwaifu = _load_store(collection)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            stats = await module.user_stats(chat_id=6, user_id=9, game="wordseek")
        self.assertEqual(stats, {"points": 0, "solves": 0, "average": 0.0, "best": 0})

    async def test_leaderboard_rejects_invalid_period_or_scope(self):
        collection = _FakeCollection()
        module, aoiwaifu = _load_store(collection)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            with self.assertRaises(ValueError):
                await module.leaderboard(chat_id=1, period="forever")
            with self.assertRaises(ValueError):
                await module.leaderboard(chat_id=1, scope="nearby")

    async def test_period_cutoffs_are_utc_and_all_time_has_no_cutoff(self):
        module, _aoiwaifu = _load_store(_FakeCollection())
        now = datetime(2026, 11, 26, 12, 34, tzinfo=timezone.utc)
        self.assertEqual(
            module.period_cutoff("today", now),
            datetime(2026, 11, 26, tzinfo=timezone.utc).timestamp(),
        )
        self.assertEqual(module.period_cutoff("week", now), (now - timedelta(days=7)).timestamp())
        self.assertIsNone(module.period_cutoff("all", now))

    async def test_word_suggestions_are_unique_reviewed_and_length_scoped(self):
        score_collection = _FakeCollection()
        suggestions = _FakeSuggestionCollection()
        module, aoiwaifu = _load_store(score_collection, suggestions)
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            submitted = await module.submit_wordseek_suggestion(word="Caper", user_id=27, now=10)
            duplicate = await module.submit_wordseek_suggestion(word="caper", user_id=44, now=11)
            self.assertEqual(submitted, {"created": True, "status": "pending"})
            self.assertEqual(duplicate, {"created": False, "status": "pending"})
            self.assertEqual(len(suggestions.documents), 1)
            self.assertEqual(suggestions.documents["caper"]["suggested_by"], 27)

            pending = await module.pending_wordseek_suggestions(limit=5)
            self.assertEqual([row["word"] for row in pending], ["caper"])
            self.assertTrue(
                await module.review_wordseek_suggestion(
                    word="caper", status="approved", reviewed_by=1, now=12
                )
            )
            self.assertFalse(
                await module.review_wordseek_suggestion(
                    word="caper", status="rejected", reviewed_by=1, now=13
                )
            )
            self.assertEqual(await module.pending_wordseek_suggestions(), [])
            self.assertEqual(await module.approved_wordseek_suggestions(5), ["caper"])
            self.assertEqual(await module.approved_wordseek_suggestions(4), [])
        self.assertEqual(len(suggestions.indexes), 3)

    async def test_suggestion_storage_rejects_bad_words_ids_and_review_statuses(self):
        module, aoiwaifu = _load_store(_FakeCollection())
        with patch.dict(sys.modules, {"aoiwaifu": aoiwaifu}):
            for word in ("", "cat", "abcdefg", "café", "two words", "12345"):
                with self.subTest(word=word), self.assertRaises(ValueError):
                    await module.submit_wordseek_suggestion(word=word, user_id=10)
            with self.assertRaises(ValueError):
                await module.submit_wordseek_suggestion(word="caper", user_id=0)
            with self.assertRaises(ValueError):
                await module.review_wordseek_suggestion(
                    word="caper", status="pending", reviewed_by=1
                )
            with self.assertRaises(ValueError):
                await module.approved_wordseek_suggestions(7)


if __name__ == "__main__":
    unittest.main()

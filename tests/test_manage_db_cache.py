"""Regression tests for bounded management caches and flood settings."""
from __future__ import annotations

import ast
import copy
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
MANAGE_DB = ROOT / "music/AoiMusic/utils/manage_db.py"


class _FakeTTLCache(dict):
    """Small TTLCache stand-in so these unit tests need no app imports."""

    def __init__(self, *, maxsize, ttl):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl

    def __setitem__(self, key, value):
        if key not in self and len(self) >= self.maxsize:
            del self[next(iter(self))]
        super().__setitem__(key, value)


class _FakeCursor:
    def __init__(self, rows):
        self.rows = rows

    async def to_list(self, length=None):
        values = copy.deepcopy(self.rows)
        return values[:length] if length is not None else values


class _FakeCollection:
    def __init__(self):
        self.rows = {}
        self.updates = []

    @staticmethod
    def _key(query):
        if len(query) == 1:
            return next(iter(query.values()))
        return tuple((name, value) for name, value in query.items())

    async def find_one(self, query):
        document = self.rows.get(self._key(query))
        return copy.deepcopy(document) if document else None

    def find(self, query):
        rows = [
            document
            for document in self.rows.values()
            if all(document.get(name) == value for name, value in query.items())
        ]
        return _FakeCursor(rows)

    async def update_one(self, query, update, upsert=False):
        self.updates.append(copy.deepcopy(update))
        key = self._key(query)
        document = self.rows.get(key)
        inserted = document is None
        if inserted:
            if not upsert:
                return None
            document = dict(query)
            self.rows[key] = document

        if inserted:
            for name, value in update.get("$setOnInsert", {}).items():
                document.setdefault(name, copy.deepcopy(value))

        for name, value in update.get("$set", {}).items():
            parts = name.split(".")
            target = document
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = copy.deepcopy(value)

        for name, value in update.get("$min", {}).items():
            if name not in document or value < document[name]:
                document[name] = copy.deepcopy(value)

        for name, value in update.get("$addToSet", {}).items():
            target = document.setdefault(name, [])
            values = value.get("$each", []) if isinstance(value, dict) else [value]
            for item in values:
                if item not in target:
                    target.append(copy.deepcopy(item))

        for name, value in update.get("$pull", {}).items():
            target = document.setdefault(name, [])
            if isinstance(value, dict) and "$in" in value:
                document[name] = [item for item in target if item not in value["$in"]]
            else:
                document[name] = [item for item in target if item != value]
        return None

    async def delete_one(self, query):
        key = self._key({"_id": query["_id"]}) if "_id" in query else self._key(query)
        document = self.rows.get(key)
        if document and all(document.get(name) == value for name, value in query.items()):
            self.rows.pop(key, None)
        return None


def _load_manage_db_helpers():
    tree = ast.parse(MANAGE_DB.read_text(encoding="utf-8"))
    assignments = {
        "_SETTINGS_CACHE",
        "_LOCKS_CACHE",
        "_LOCK_EXCEPTIONS_CACHE",
        "_AFK_CACHE",
        "_APPROVED_CACHE",
        "_FLOOD_CACHE",
        "_FLOOD_DEFAULTS",
    }
    functions = {
        "get_chat_settings",
        "set_chat_setting",
        "update_chat_settings",
        "get_locks",
        "set_lock",
        "get_lock_exceptions",
        "set_lock_exception",
        "set_all_lock",
        "clear_locks",
        "schedule_deletion_add",
        "schedule_deletion_remove",
        "schedule_deletion_list_pending",
        "get_approved_users",
        "is_approved",
        "approve_user",
        "unapprove_user",
        "unapprove_all",
        "get_flood_config",
        "set_flood_config",
        "set_flood_limit",
        "set_flood_timer",
        "set_flood_mode",
        "set_flood_clear",
    }
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in assignments
            for target in node.targets
        ):
            nodes.append(node)
        elif isinstance(node, ast.AsyncFunctionDef) and node.name in functions:
            nodes.append(node)

    namespace = {
        "Any": Any,
        "Dict": Dict,
        "Optional": Optional,
        "TTLCache": _FakeTTLCache,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(MANAGE_DB), "exec"), namespace)
    namespace.update(
        settings_col=_FakeCollection(),
        locks_col=_FakeCollection(),
        scheduled_deletions_col=_FakeCollection(),
        approve_col=_FakeCollection(),
        flood_col=_FakeCollection(),
    )
    return namespace


class ManageDbCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = _load_manage_db_helpers()

    def test_cache_sizes_and_expiries_are_finite(self):
        for name in (
            "_SETTINGS_CACHE",
            "_LOCKS_CACHE",
            "_LOCK_EXCEPTIONS_CACHE",
            "_AFK_CACHE",
            "_APPROVED_CACHE",
            "_FLOOD_CACHE",
        ):
            cache = self.db[name]
            self.assertGreater(cache.maxsize, 0)
            self.assertGreater(cache.ttl, 0)

    async def test_settings_writes_do_not_seed_partial_cache_entries(self):
        await self.db["set_chat_setting"](101, "welcome_on", True)
        self.assertNotIn(101, self.db["_SETTINGS_CACHE"])
        settings = await self.db["get_chat_settings"](101)
        self.assertTrue(settings["welcome_on"])

        settings = await self.db["get_chat_settings"](101)
        await self.db["update_chat_settings"](101, {"reports": False})
        self.assertFalse(settings["reports"])
        self.assertTrue((await self.db["get_chat_settings"](101))["welcome_on"])

    async def test_lock_write_before_read_preserves_existing_lock_types(self):
        self.db["locks_col"].rows[-1001] = {
            "chat_id": -1001,
            "locks": {"links": True},
        }
        await self.db["set_lock"](-1001, "stickers", True)
        self.assertNotIn(-1001, self.db["_LOCKS_CACHE"])
        self.assertEqual(
            await self.db["get_locks"](-1001),
            {"links": True, "stickers": True},
        )

    async def test_all_lock_exceptions_are_cached_and_clear_with_locks(self):
        chat_id = -1007
        await self.db["set_lock"](chat_id, "all", True)
        await self.db["set_lock_exception"](chat_id, "text", True)
        self.assertEqual(await self.db["get_lock_exceptions"](chat_id), {"text"})

        await self.db["set_lock_exception"](chat_id, "text", False)
        self.assertEqual(await self.db["get_lock_exceptions"](chat_id), set())
        await self.db["set_lock_exception"](chat_id, "photo", True)
        await self.db["clear_locks"](chat_id)
        self.assertEqual(await self.db["get_locks"](chat_id), {})
        self.assertEqual(await self.db["get_lock_exceptions"](chat_id), set())

    async def test_all_lock_transition_is_atomic_and_clears_exceptions(self):
        chat_id = -1009
        await self.db["set_lock"](chat_id, "photo", True)
        await self.db["set_lock_exception"](chat_id, "text", True)
        updates_before = len(self.db["locks_col"].updates)

        await self.db["set_all_lock"](chat_id, True)
        self.assertEqual(len(self.db["locks_col"].updates), updates_before + 1)
        self.assertEqual(await self.db["get_locks"](chat_id), {"all": True})
        self.assertEqual(await self.db["get_lock_exceptions"](chat_id), set())

        await self.db["set_lock_exception"](chat_id, "photo", True)
        await self.db["set_all_lock"](chat_id, False)
        self.assertEqual(await self.db["get_locks"](chat_id), {})
        self.assertEqual(await self.db["get_lock_exceptions"](chat_id), set())

    async def test_scheduled_deletions_keep_the_earliest_deadline_and_remove_conditionally(self):
        add = self.db["schedule_deletion_add"]
        remove = self.db["schedule_deletion_remove"]
        self.assertEqual(await add(-1008, 88, 1234.5), 1234.5)
        self.assertEqual(await add(-1008, 88, 1250.0), 1234.5)
        self.assertEqual(await add(-1008, 88, 1200.0), 1200.0)

        pending = await self.db["schedule_deletion_list_pending"]()
        self.assertEqual(
            pending,
            [{"_id": "-1008:88", "chat_id": -1008, "message_id": 88, "delete_at": 1200.0}],
        )
        await remove(-1008, 88, 1234.5)
        self.assertEqual(len(await self.db["schedule_deletion_list_pending"]()), 1)
        await remove(-1008, 88, 1200.0)
        self.assertEqual(await self.db["schedule_deletion_list_pending"](), [])

    async def test_approval_write_before_read_preserves_existing_members(self):
        self.db["approve_col"].rows[-1002] = {"chat_id": -1002, "users": [11]}
        await self.db["approve_user"](-1002, 22)
        self.assertNotIn(-1002, self.db["_APPROVED_CACHE"])
        self.assertEqual(await self.db["get_approved_users"](-1002), {11, 22})
        await self.db["unapprove_user"](-1002, 11)
        self.assertEqual(await self.db["get_approved_users"](-1002), {22})

    async def test_flood_config_defaults_and_local_write_through(self):
        self.db["flood_col"].rows[-1003] = {
            "chat_id": -1003,
            "limit": 4,
            "mode": "kick",
        }
        config = await self.db["get_flood_config"](-1003)
        self.assertEqual(config["timer_count"], 0)
        self.assertEqual(config["timer_secs"], 0)
        self.assertEqual(config["mode_secs"], 0)
        self.assertFalse(config["clear"])
        config["limit"] = 99
        self.assertEqual((await self.db["get_flood_config"](-1003))["limit"], 4)

        await self.db["set_flood_timer"](-1003, 5, 10)
        await self.db["set_flood_mode"](-1003, "mute")
        config = await self.db["get_flood_config"](-1003)
        self.assertEqual((config["timer_count"], config["timer_secs"], config["mode"]), (5, 10, "mute"))
        self.assertNotIn("$setOnInsert", self.db["flood_col"].updates[-1])

    async def test_flood_timer_validates_ranges_before_writing(self):
        with self.assertRaises(ValueError):
            await self.db["set_flood_timer"](-1004, 1, 10)
        with self.assertRaises(ValueError):
            await self.db["set_flood_timer"](-1004, 5, 61)
        self.assertEqual(self.db["flood_col"].updates, [])

    async def test_flood_modes_and_cleanup_are_persisted(self):
        await self.db["set_flood_mode"](-1005, "tban", 3600)
        config = await self.db["get_flood_config"](-1005)
        self.assertEqual((config["mode"], config["mode_secs"]), ("tban", 3600))

        await self.db["set_flood_clear"](-1005, True)
        config = await self.db["get_flood_config"](-1005)
        self.assertTrue(config["clear"])

        await self.db["set_flood_mode"](-1005, "delete")
        config = await self.db["get_flood_config"](-1005)
        self.assertEqual((config["mode"], config["mode_secs"]), ("delete", 0))

    async def test_flood_mode_rejects_invalid_temporary_durations(self):
        for seconds in (0, 34, 366 * 24 * 60 * 60 + 1):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                await self.db["set_flood_mode"](-1006, "tmute", seconds)
        with self.assertRaises(ValueError):
            await self.db["set_flood_mode"](-1006, "purge")
        self.assertEqual(self.db["flood_col"].updates, [])


if __name__ == "__main__":
    unittest.main()

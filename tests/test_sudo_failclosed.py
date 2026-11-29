"""Behavior tests for sudo()'s fail-closed boot path.

Production crashed because a Mongo outage at import time took down the
whole bot. sudo() must degrade to OWNER_ID-only rights instead of raising,
and must keep today's success path untouched: read the sudoers document,
add any missing OWNER ids back with an upsert, and load everything into
the SUDOERS filter.
"""
import importlib.util
import logging
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MISC = ROOT / "music/AoiMusic/misc.py"

OWNER_ID = [123, 456]


class FakeUserFilter:
    def __init__(self):
        self.users = set()

    def add(self, user_id):
        self.users.add(user_id)


class FakeCollection:
    def __init__(self, find_one=None, update_calls=None):
        self._find_one = find_one
        self.update_calls = []

    def find_one(self, query):
        if callable(self._find_one):
            return self._find_one(query)
        return self._find_one

    def update_one(self, query, update, upsert=False):
        self.update_calls.append((query, update, upsert))


def load_misc(collection):
    """Load misc.py fresh with config/pyrogram/Mongo stubs; return the module."""
    pyrogram = types.ModuleType("pyrogram")
    pyrogram_filters = types.SimpleNamespace(user=lambda: FakeUserFilter())
    pyrogram.filters = pyrogram_filters

    config = types.ModuleType("config")
    config.OWNER_ID = list(OWNER_ID)
    config.MONGO_DB_URI = "mongodb://127.0.0.1:27017/fiona"
    config.HEROKU_API_KEY = ""
    config.HEROKU_APP_NAME = ""

    aoi = types.ModuleType("AoiMusic")
    aoi.__path__ = []
    core = types.ModuleType("AoiMusic.core")
    core.__path__ = []
    mongo = types.ModuleType("AoiMusic.core.mongo")
    mongo.pymongodb = types.SimpleNamespace(sudoers=collection)
    logging_mod = types.ModuleType("AoiMusic.logging")

    def LOGGER(name):
        return logging.getLogger(name)

    logging_mod.LOGGER = LOGGER

    saved = {}
    stubbed = {
        "pyrogram": pyrogram,
        "config": config,
        "AoiMusic": aoi,
        "AoiMusic.core": core,
        "AoiMusic.core.mongo": mongo,
        "AoiMusic.logging": logging_mod,
    }
    for name, module in stubbed.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = module
    try:
        spec = importlib.util.spec_from_file_location("AoiMusic.misc", MISC)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        finally:
            for name, previous in saved.items():
                if previous is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = previous
        return module
    except Exception:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
        raise


class SudoFailClosedTests(unittest.TestCase):
    def test_mongo_outage_degrades_to_owner_only(self):
        def _boom(query):
            raise RuntimeError("connection refused")

        collection = FakeCollection(find_one=_boom)
        misc = load_misc(collection)
        with self.assertLogs("AoiMusic.misc", level="CRITICAL"):
            misc.sudo()  # must not raise
        self.assertEqual(misc.SUDOERS.users, set(OWNER_ID))
        self.assertEqual(collection.update_calls, [])  # never upsert on a dead store

    def test_empty_store_upserts_missing_owners(self):
        collection = FakeCollection(find_one=None)
        misc = load_misc(collection)
        misc.sudo()  # must not raise
        self.assertEqual(misc.SUDOERS.users, set(OWNER_ID))
        # one upsert per missing owner, writing the merged list
        self.assertGreaterEqual(len(collection.update_calls), 1)
        for query, update, upsert in collection.update_calls:
            self.assertEqual(query, {"sudo": "sudo"})
            self.assertEqual(sorted(update["$set"]["sudoers"]), OWNER_ID)
            self.assertTrue(upsert)

    def test_existing_sudoers_merge_with_owners(self):
        collection = FakeCollection(find_one={"sudoers": [999]})
        misc = load_misc(collection)
        misc.sudo()
        self.assertEqual(misc.SUDOERS.users, {999, *OWNER_ID})
        # owner 123 and 456 are both missing from the store -> both upserted
        self.assertEqual(len(collection.update_calls), 2)

    def test_owner_already_present_writes_nothing(self):
        collection = FakeCollection(find_one={"sudoers": list(OWNER_ID)})
        misc = load_misc(collection)
        misc.sudo()
        self.assertEqual(misc.SUDOERS.users, set(OWNER_ID))
        self.assertEqual(collection.update_calls, [])


if __name__ == "__main__":
    unittest.main()

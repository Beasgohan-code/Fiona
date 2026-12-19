"""Behavior tests for the cross-subsystem sudo mirror.

The mirror bridges two Mongo stores across two packages, so everything here
runs against in-memory fakes: no MongoDB, no Telegram, no pyrogram import.
"""
import asyncio
import importlib.util
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIRROR = ROOT / "waifu/aoiwaifu/unit/sudo_mirror.py"


class FakeMotorCollection:
    """Minimal async stand-in for a motor collection."""

    def __init__(self):
        self.doc = None          # sudoers-style singleton doc
        self.store = {}          # sudo_users-style keyed by _id
        self.updates = []
        self.deleted = []

    async def find_one(self, query):
        if "_id" in query:
            return self.store.get(query["_id"])
        if query.get("sudo") == "sudo":
            return self.doc
        return None

    async def update_one(self, query, update, upsert=False):
        self.updates.append((query, update, upsert))
        if "_id" in query:
            existing = self.store.get(query["_id"], {"_id": query["_id"]})
            if "powers" in update.get("$set", {}):
                existing = {"_id": query["_id"], "powers": dict(update["$set"]["powers"])}
            self.store[query["_id"]] = existing
            return
        if query.get("sudo") == "sudo":
            ids = list(update["$set"].get("sudoers", []))
            self.doc = {"sudo": "sudo", "sudoers": ids}
            return
        raise AssertionError(f"unexpected update target: {query}")

    async def delete_one(self, query):
        self.deleted.append(query)
        self.store.pop(query.get("_id"), None)


class FakeWaifuDB:
    def __init__(self):
        self.collections = {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, FakeMotorCollection())


class FakeSUDOERS:
    def __init__(self):
        self.ids = set()

    def add(self, uid):
        self.ids.add(uid)

    def remove(self, uid):
        self.ids.discard(uid)


def _load_mirror(waifu_db, with_aoiwaifu=True):
    saved = {name: sys.modules.get(name) for name in ("aoiwaifu", "AoiMusic", "AoiMusic.core", "AoiMusic.core.mongo", "AoiMusic.misc")}
    if with_aoiwaifu:
        fake_aoiwaifu = types.ModuleType("aoiwaifu")
        fake_aoiwaifu.db = waifu_db
        sys.modules["aoiwaifu"] = fake_aoiwaifu
    else:
        sys.modules.pop("aoiwaifu", None)
    spec = importlib.util.spec_from_file_location("sudo_mirror_under_test", MIRROR)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        # restore sys.modules immediately; the test controls what persists
        for name, original in saved.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
    return module


def _install_fake_aoimusic(sudoers_doc=None, sudoers_ids=()):
    saved = {name: sys.modules.get(name) for name in ("AoiMusic", "AoiMusic.core", "AoiMusic.core.mongo", "AoiMusic.misc")}
    music = types.ModuleType("AoiMusic")
    core = types.ModuleType("AoiMusic.core")
    mongo = types.ModuleType("AoiMusic.core.mongo")
    misc = types.ModuleType("AoiMusic.misc")
    sudoers = FakeMotorCollection()
    sudoers.doc = sudoers_doc if sudoers_doc is not None else {"sudo": "sudo", "sudoers": list(sudoers_ids)}
    mongo.mongodb = types.SimpleNamespace(sudoers=sudoers)
    misc.SUDOERS = FakeSUDOERS()
    misc.SUDOERS.ids = set(sudoers_ids)
    music.core = core
    core.mongo = mongo
    music.misc = misc
    sys.modules.update({
        "AoiMusic": music,
        "AoiMusic.core": core,
        "AoiMusic.core.mongo": mongo,
        "AoiMusic.misc": misc,
    })
    return mongo, misc, saved


def _restore(saved):
    for name, original in saved.items():
        if original is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original


class WaifuSideMirrorTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeWaifuDB()

    def test_mirror_to_waifu_grants_all_powers(self):
        module = _load_mirror(self.db)
        ok = asyncio.run(module.mirror_to_waifu(424242))
        self.assertTrue(ok)
        doc = self.db["sudo_users"].store[424242]
        self.assertEqual(
            set(doc["powers"]),
            {"add_character", "delete_character", "update_character",
             "approve_request", "approve_inventory_request", "VIP"},
        )
        self.assertTrue(all(doc["powers"].values()))

    def test_mirror_to_waifu_unavailable_without_aoiwaifu(self):
        module = _load_mirror(None, with_aoiwaifu=False)
        self.assertFalse(asyncio.run(module.mirror_to_waifu(1)))
        self.assertFalse(asyncio.run(module.unmirror_from_waifu(1)))

    def test_unmirror_from_waifu_deletes_doc(self):
        module = _load_mirror(self.db)
        self.db["sudo_users"].store[42] = {"_id": 42, "powers": {"VIP": True}}
        ok = asyncio.run(module.unmirror_from_waifu(42))
        self.assertTrue(ok)
        self.assertEqual(self.db["sudo_users"].store, {})
        self.assertEqual(self.db["sudo_users"].deleted, [{"_id": 42}])

    def test_mirror_to_music_roundtrip_and_dedup(self):
        module = _load_mirror(self.db)
        mongo, misc, saved = _install_fake_aoimusic(sudoers_ids=[7])
        try:
            self.assertTrue(asyncio.run(module.mirror_to_music(42)))
            self.assertEqual(mongo.mongodb.sudoers.doc["sudoers"], [7, 42])
            self.assertEqual(misc.SUDOERS.ids, {7, 42})
            # idempotent: second grant does not duplicate the entry
            self.assertTrue(asyncio.run(module.mirror_to_music(42)))
            self.assertEqual(mongo.mongodb.sudoers.doc["sudoers"], [7, 42])
            # revoke removes exactly one entry and the in-memory flag
            self.assertTrue(asyncio.run(module.unmirror_from_music(42)))
            self.assertEqual(mongo.mongodb.sudoers.doc["sudoers"], [7])
            self.assertEqual(misc.SUDOERS.ids, {7})
        finally:
            _restore(saved)

    def test_music_mirror_unavailable_returns_false(self):
        module = _load_mirror(self.db)
        saved = {name: sys.modules.get(name) for name in ("AoiMusic", "AoiMusic.core", "AoiMusic.core.mongo", "AoiMusic.misc")}
        for name in list(saved):
            sys.modules.pop(name, None)
        try:
            self.assertFalse(asyncio.run(module.mirror_to_music(42)))
            self.assertFalse(asyncio.run(module.unmirror_from_music(42)))
        finally:
            _restore(saved)

    def test_unmirror_from_music_without_doc_is_clean_noop(self):
        module = _load_mirror(self.db)
        mongo, misc, saved = _install_fake_aoimusic(sudoers_doc=None, sudoers_ids=[])
        try:
            mongo.mongodb.sudoers.doc = None  # no sudoers doc at all
            self.assertTrue(asyncio.run(module.unmirror_from_music(42)))
            self.assertEqual(misc.SUDOERS.ids, set())
        finally:
            _restore(saved)


class MirrorWiringTests(unittest.TestCase):
    def test_spawn_requires_vip(self):
        src = (ROOT / "waifu/aoiwaifu/admin/spawn.py").read_text(encoding="utf-8")
        self.assertIn('@require_power("VIP")', src)
        self.assertNotIn("OWNER_ID", src)

    def test_waifu_sudo_commands_mirror_music(self):
        src = (ROOT / "waifu/aoiwaifu/admin/sudo.py").read_text(encoding="utf-8")
        self.assertIn("mirror_to_music", src)
        self.assertIn("unmirror_from_music", src)
        self.assertIn("await mirror_to_music(user_id)", src)
        self.assertIn("await unmirror_from_music(user_id)", src)

    def test_music_sudo_commands_mirror_collector(self):
        src = (ROOT / "music/AoiMusic/plugins/sudo/sudoers.py").read_text(encoding="utf-8")
        self.assertIn("mirror_to_waifu", src)
        self.assertIn("unmirror_from_waifu", src)
        self.assertIn("_ensure_waifu_mirror", src)
        self.assertIn("_revoke_waifu_mirror", src)

    def test_mirror_module_exposes_directional_pairs(self):
        src = MIRROR.read_text(encoding="utf-8")
        for name in ("mirror_to_music", "unmirror_from_music", "mirror_to_waifu", "unmirror_from_waifu"):
            self.assertIn(f"async def {name}", src)


if __name__ == "__main__":
    unittest.main()

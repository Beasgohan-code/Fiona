"""Behavioral tests for the dedicated store collections in unit/store_db.py.

motor is not available in the test environment, so ``aoiwaifu`` is stubbed in
``sys.modules`` with small in-memory Mongo fakes and ``store_db`` is loaded
by path. The fakes implement exactly the operators store_db uses:
$eq/$gte/$gt/$lte/$ne/$or, $set/$inc/$unset, projections, sort and the
$match/$group aggregation.
"""
import asyncio
import importlib.util
import sys
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

import importlib.util as _ilu  # noqa: E402

_spec = _ilu.spec_from_file_location(
    "store_logic", ROOT / "waifu" / "aoiwaifu" / "unit" / "store_logic.py"
)
store_logic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(store_logic)


# --------------------------------------------------------------------------
# Minimal in-memory Mongo fakes
# --------------------------------------------------------------------------

def _match_value(doc_value, condition):
    if isinstance(condition, dict) and any(str(k).startswith("$") for k in condition):
        for op, operand in condition.items():
            if op == "$gte":
                if doc_value is None or doc_value < operand:
                    return False
            elif op == "$lte":
                if doc_value is None or doc_value > operand:
                    return False
            elif op == "$gt":
                if doc_value is None or doc_value <= operand:
                    return False
            elif op == "$ne":
                if doc_value == operand or (isinstance(doc_value, list) and operand in doc_value):
                    return False
            elif op == "$exists":
                present = doc_value is not None
                if bool(operand) != present:
                    return False
            else:
                raise NotImplementedError(op)
        return True
    return doc_value == condition


def _matches(doc, filter_doc):
    for key, condition in (filter_doc or {}).items():
        if key == "$or":
            if not any(_matches(doc, branch) for branch in condition):
                return False
            continue
        if key not in doc:
            doc_value = None
        else:
            doc_value = doc[key]
        if not _match_value(doc_value, condition):
            return False
    return True


def _apply_update(doc, update, *, inserting=False):
    if inserting:
        for key, value in (update.get("$setOnInsert") or {}).items():
            doc.setdefault(key, value)
    for key, value in (update.get("$set") or {}).items():
        doc[key] = value
    for key, inc in (update.get("$inc") or {}).items():
        doc[key] = int(doc.get(key, 0) or 0) + inc
    for key, value in (update.get("$addToSet") or {}).items():
        values = doc.setdefault(key, [])
        if not isinstance(values, list):
            values = doc[key] = [values]
        if value not in values:
            values.append(value)
    for key, value in (update.get("$pull") or {}).items():
        values = doc.get(key, [])
        if isinstance(values, list):
            doc[key] = [item for item in values if item != value]
    for key in (update.get("$unset") or {}):
        doc.pop(key, None)


class _Result(types.SimpleNamespace):
    pass


class FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        self._docs.sort(key=lambda d: (d.get(key) is None, d.get(key)), reverse=direction < 0)
        return self

    def limit(self, count):
        self._docs = self._docs[:count]
        return self

    async def to_list(self, length=None):
        return list(self._docs if length is None else self._docs[:length])


class FakeCollection:
    def __init__(self):
        self.docs = []
        self._ids = 0

    async def create_index(self, *args, **kwargs):
        return "ok"

    async def insert_one(self, doc):
        self._ids += 1
        doc = dict(doc)
        doc.setdefault("_id", f"id-{self._ids}")
        self.docs.append(doc)
        return _Result(inserted_id=doc["_id"])

    async def insert_many(self, docs):
        ids = []
        for doc in docs:
            self._ids += 1
            doc = dict(doc)
            doc.setdefault("_id", f"id-{self._ids}")
            self.docs.append(doc)
            ids.append(doc["_id"])
        return _Result(inserted_ids=ids)

    def _project(self, doc, projection):
        if not projection:
            return dict(doc)
        included = {k for k, v in projection.items() if v and k != "_id"}
        out = {"_id": doc.get("_id")}
        for key in included:
            if key in doc:
                out[key] = doc[key]
        return out

    async def find_one(self, filter_doc, projection=None, **kwargs):
        for doc in self.docs:
            if _matches(doc, filter_doc):
                return self._project(doc, projection)
        return None

    async def find_one_and_update(self, filter_doc, update, upsert=False, **kwargs):
        for doc in self.docs:
            if _matches(doc, filter_doc):
                pre = self._project(doc, None)
                _apply_update(doc, update)
                return pre
        if upsert:
            doc = {}
            for key, value in (filter_doc or {}).items():
                if not str(key).startswith("$") and not isinstance(value, dict):
                    doc[key] = value
            _apply_update(doc, update, inserting=True)
            self._ids += 1
            doc["_id"] = f"id-{self._ids}"
            self.docs.append(doc)
            return None
        return None

    def find(self, filter_doc=None, projection=None):
        matched = [self._project(doc, projection) for doc in self.docs if _matches(doc, filter_doc)]
        return FakeCursor(matched)

    async def update_one(self, filter_doc, update, upsert=False):
        for doc in self.docs:
            if _matches(doc, filter_doc):
                _apply_update(doc, update)
                return _Result(modified_count=1, matched_count=1, upserted_id=None)
        if upsert:
            doc = {}
            for key, value in (filter_doc or {}).items():
                if not str(key).startswith("$") and not isinstance(value, dict):
                    doc[key] = value
            _apply_update(doc, update, inserting=True)
            self._ids += 1
            doc.setdefault("_id", f"id-{self._ids}")
            self.docs.append(doc)
            return _Result(modified_count=0, matched_count=0, upserted_id=doc["_id"])
        return _Result(modified_count=0, matched_count=0, upserted_id=None)

    async def delete_one(self, filter_doc):
        for i, doc in enumerate(self.docs):
            if _matches(doc, filter_doc):
                del self.docs[i]
                return _Result(deleted_count=1)
        return _Result(deleted_count=0)

    async def delete_many(self, filter_doc):
        kept = [doc for doc in self.docs if not _matches(doc, filter_doc)]
        deleted = len(self.docs) - len(kept)
        self.docs = kept
        return _Result(deleted_count=deleted)

    def aggregate(self, pipeline):
        docs = list(self.docs)
        for stage in pipeline:
            if "$match" in stage:
                docs = [d for d in docs if _matches(d, stage["$match"])]
            elif "$group" in stage:
                spec = stage["$group"]
                if spec.get("_id") is None:
                    total = sum(int(d.get("uses_remaining", 0) or 0) for d in docs)
                    docs = [{"_id": None, "total": total}] if docs else []
        return FakeCursor(docs)


class FakeAoiwaifu(types.ModuleType):
    def __init__(self):
        super().__init__("aoiwaifu")
        self.user_collection = FakeCollection()
        self.user_inventory_collection = FakeCollection()
        self.premium_users_collection = FakeCollection()
        self.premium_payments_collection = FakeCollection()
        self.store_cooldowns_collection = FakeCollection()


def _load_store_db():
    for name in ("aoiwaifu", "aoiwaifu.unit", "aoiwaifu.unit.store_db", "aoiwaifu.unit.store_logic"):
        sys.modules.pop(name, None)
    fake_pkg = FakeAoiwaifu()
    fake_unit = types.ModuleType("aoiwaifu.unit")
    fake_unit.store_logic = store_logic
    fake_unit.__path__ = []
    fake_pkg.unit = fake_unit
    sys.modules["aoiwaifu"] = fake_pkg
    sys.modules["aoiwaifu.unit"] = fake_unit
    sys.modules["aoiwaifu.unit.store_logic"] = store_logic
    spec = importlib.util.spec_from_file_location(
        "aoiwaifu.unit.store_db", ROOT / "waifu" / "aoiwaifu" / "unit" / "store_db.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["aoiwaifu.unit.store_db"] = module
    spec.loader.exec_module(module)
    return module, fake_pkg


def _now():
    return datetime(2026, 11, 29, 12, 0, 0)


async def _seed_user(fake_pkg, user_id, **fields):
    doc = {"id": user_id, "balance": 0, "characters": []}
    doc.update(fields)
    await fake_pkg.user_collection.insert_one(doc)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.store_db, self.pkg = _load_store_db()

    def test_legacy_inventory_premium_and_cooldowns_migrate_once(self):
        async def scenario():
            await _seed_user(
                self.pkg,
                42,
                balance=50_000,
                inventory=[
                    {"item_id": "bomb", "uses_remaining": 1,
                     "purchased_at": _now(), "expires_at": _now() + timedelta(hours=10)},
                    {"item_id": "magnet", "uses_remaining": 2,
                     "purchased_at": _now(), "expires_at": _now() + timedelta(hours=5)},
                ],
                premium_until=_now() + timedelta(days=3),
                bomb_cd_until=_now() + timedelta(hours=2),
                steal_cd_until=_now() + timedelta(minutes=30),
            )
            await self.store_db.ensure_migrated(42)
            # legacy fields are gone, collections are populated
            user_doc = await self.pkg.user_collection.find_one({"id": 42})
            self.assertNotIn("inventory", user_doc)
            self.assertNotIn("premium_until", user_doc)
            self.assertNotIn("bomb_cd_until", user_doc)
            self.assertTrue(user_doc.get("store_migrated"))
            rows = await self.pkg.user_inventory_collection.find({"user_id": 42}).to_list(length=None)
            self.assertEqual(sorted(r["item_id"] for r in rows), ["bomb", "magnet"])
            premium = await self.pkg.premium_users_collection.find_one({"user_id": 42})
            self.assertEqual(premium["expires_at"], _now() + timedelta(days=3))
            cd = await self.pkg.store_cooldowns_collection.find_one({"user_id": 42, "command": "bomb"})
            self.assertEqual(cd["until"], _now() + timedelta(hours=2))
            # second run is a no-op — migrated rows are not duplicated
            await self.store_db.ensure_migrated(42)
            rows = await self.pkg.user_inventory_collection.find({"user_id": 42}).to_list(length=None)
            self.assertEqual(len(rows), 2)

        asyncio.run(scenario())

    def test_fresh_user_migration_is_harmless(self):
        async def scenario():
            await _seed_user(self.pkg, 7, balance=100)
            await self.store_db.ensure_migrated(7)
            self.assertEqual(await self.pkg.user_inventory_collection.find({"user_id": 7}).to_list(length=None), [])
            self.assertIsNone(await self.pkg.premium_users_collection.find_one({"user_id": 7}))
            user_doc = await self.pkg.user_collection.find_one({"id": 7})
            self.assertTrue(user_doc.get("store_migrated"))

        asyncio.run(scenario())


class BuyAndInventoryTests(unittest.TestCase):
    def setUp(self):
        self.store_db, self.pkg = _load_store_db()

    def test_buy_debits_coins_and_grants_row_in_collection(self):
        async def scenario():
            await _seed_user(self.pkg, 1, balance=20_000)
            ok, reason, cost = await self.store_db.buy_item(1, "magnet")
            self.assertTrue(ok)
            self.assertEqual(cost, 10_000)
            self.assertEqual((await self.pkg.user_collection.find_one({"id": 1}))["balance"], 10_000)
            rows = await self.store_db.get_inventory(1)
            self.assertEqual(sum(r["uses_remaining"] for r in rows), 5)
            self.assertEqual(rows[0]["item_id"], "magnet")

        asyncio.run(scenario())

    def test_buy_too_poor_and_max_owned_are_rejected(self):
        async def scenario():
            await _seed_user(self.pkg, 1, balance=100)
            ok, reason, _ = await self.store_db.buy_item(1, "bomb")
            self.assertEqual((ok, reason), (False, "too_poor"))
            # Summon-bot stacking: cap is measured in uses, so a fresh
            # magnet purchase (5 uses, cap 5) blocks a second one until drained.
            ok, reason, _ = await self.store_db.buy_item(1, "magnet", is_premium=True)
            self.assertTrue(ok)
            ok, reason, _ = await self.store_db.buy_item(1, "magnet", is_premium=True)
            self.assertEqual((ok, reason), (False, "max_owned"))

        asyncio.run(scenario())

    def test_consume_item_spans_rows_and_prunes_empty(self):
        async def scenario():
            await _seed_user(self.pkg, 1, balance=10**12)
            # Summon-bot stacking: cap is 5 uses; drain, then stock a second row
            ok, _, _ = await self.store_db.buy_item(1, "lucky", is_premium=True)
            self.assertTrue(ok)
            taken, _ = await self.store_db.consume_item(1, "lucky", 3)
            self.assertEqual(taken, 3)
            ok, _, _ = await self.store_db.buy_item(1, "lucky", is_premium=True)
            self.assertTrue(ok)  # owned 2 < cap 5, so a second row is granted
            taken, remaining = await self.store_db.consume_item(1, "lucky", 6)
            self.assertEqual((taken, remaining), (6, 1))  # 2 + 5 stocked − 6 consumed
            taken, remaining = await self.store_db.consume_item(1, "lucky", 99)
            self.assertEqual((taken, remaining), (1, 0))

        asyncio.run(scenario())


class PremiumTests(unittest.TestCase):
    def setUp(self):
        self.store_db, self.pkg = _load_store_db()

    def test_grant_revoke_and_stacking(self):
        async def scenario():
            await _seed_user(self.pkg, 9, balance=0)
            self.assertFalse(await self.store_db.is_user_premium(9))
            until1 = await self.store_db.grant_premium(9, timedelta(days=10))
            self.assertTrue(await self.store_db.is_user_premium(9))
            until2 = await self.store_db.grant_premium(9, timedelta(days=5))
            self.assertEqual(until2, until1 + timedelta(days=5))  # stacks on active term
            await self.store_db.revoke_premium(9)
            self.assertFalse(await self.store_db.is_user_premium(9))

        asyncio.run(scenario())

    def test_grant_persists_tier_and_never_demotes_active_member(self):
        async def scenario():
            await _seed_user(self.pkg, 42, balance=0)
            # fresh grant, explicit tier
            until1 = await self.store_db.grant_premium(42, timedelta(days=10), tier="diamond")
            self.assertEqual(await self.store_db.get_premium_tier(42), "diamond")
            # cheaper tier stacks time but never demotes an active member
            until2 = await self.store_db.grant_premium(42, timedelta(days=5), tier="silver")
            self.assertEqual(until2, until1 + timedelta(days=5))
            self.assertEqual(await self.store_db.get_premium_tier(42), "diamond")
            # a fresh grant after expiry resets to the requested tier
            await self.store_db.revoke_premium(42)
            await self.store_db.grant_premium(42, timedelta(days=1), tier="silver")
            self.assertEqual(await self.store_db.get_premium_tier(42), "silver")
            # a higher tier upgrades an active member mid-term
            await self.store_db.grant_premium(42, timedelta(days=1), tier="gold")
            self.assertEqual(await self.store_db.get_premium_tier(42), "gold")

        asyncio.run(scenario())

    def test_paid_premium_charge_is_idempotent(self):
        async def scenario():
            await _seed_user(self.pkg, 99, balance=0)
            metadata = {
                "telegram_payment_charge_id": "charge-99",
                "currency": "XTR",
                "total_amount": 120,
                "invoice_payload": "nyxa_premium:gold",
            }
            first = await self.store_db.grant_premium(
                99,
                timedelta(days=30),
                tier="gold",
                payment_id="charge-99",
                payment_metadata=metadata,
            )
            second = await self.store_db.grant_premium(
                99,
                timedelta(days=30),
                tier="gold",
                payment_id="charge-99",
                payment_metadata=metadata,
            )
            self.assertEqual(first, second)
            premium = await self.pkg.premium_users_collection.find_one({"user_id": 99})
            self.assertEqual(premium["expires_at"], first)
            payment = await self.pkg.premium_payments_collection.find_one({"_id": "charge-99"})
            self.assertEqual(payment["status"], "complete")
            self.assertEqual(payment["total_amount"] if "total_amount" in payment else payment["metadata"]["total_amount"], 120)

        asyncio.run(scenario())

    def test_premium_payment_recovery_finishes_account_marker_without_double_extension(self):
        async def scenario():
            until = _now() + timedelta(days=30)
            await self.pkg.premium_users_collection.insert_one(
                {"user_id": 101, "expires_at": until, "tier": "silver", "_premium_pending_ops": ["charge-101"]}
            )
            await self.pkg.premium_payments_collection.insert_one(
                {"_id": "charge-101", "user_id": 101, "tier": "silver", "delta_seconds": 30 * 86400, "metadata": {}, "status": "pending"}
            )
            result = await self.store_db.recover_premium_payments()
            self.assertEqual(result, {"completed": 1, "pending": 0})
            premium = await self.pkg.premium_users_collection.find_one({"user_id": 101})
            payment = await self.pkg.premium_payments_collection.find_one({"_id": "charge-101"})
            self.assertEqual(premium["expires_at"], until)
            self.assertEqual(premium.get("_premium_pending_ops", []), [])
            self.assertEqual(payment["status"], "complete")

        asyncio.run(scenario())

    def test_legacy_tierless_premium_doc_reads_as_gold(self):
        async def scenario():
            until = datetime(2999, 1, 1)
            await self.pkg.premium_users_collection.insert_one(
                {"user_id": 77, "expires_at": until, "granted_at": datetime(2026, 1, 1)}
            )
            self.assertEqual(await self.store_db.get_premium_tier(77), "gold")
            self.assertTrue(await self.store_db.is_user_premium(77))

        asyncio.run(scenario())

    def test_expired_doc_has_no_tier(self):
        async def scenario():
            until = datetime(2000, 1, 1)
            await self.pkg.premium_users_collection.insert_one(
                {"user_id": 78, "expires_at": until, "tier": "diamond"}
            )
            self.assertIsNone(await self.store_db.get_premium_tier(78))
            self.assertFalse(await self.store_db.is_user_premium(78))

        asyncio.run(scenario())


class CooldownTests(unittest.TestCase):
    def setUp(self):
        self.store_db, self.pkg = _load_store_db()

    def test_cooldown_roundtrip(self):
        async def scenario():
            await _seed_user(self.pkg, 3, balance=0)
            self.assertEqual(await self.store_db.cooldown_remaining(3, "bomb"), 0)
            await self.store_db.set_cooldown(3, "bomb", 3600)
            remaining = await self.store_db.cooldown_remaining(3, "bomb")
            self.assertGreater(remaining, 3500)
            self.assertLessEqual(remaining, 3600)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()

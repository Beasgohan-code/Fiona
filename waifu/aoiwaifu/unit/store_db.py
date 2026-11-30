"""Mongo plumbing for Nyxa's item store and premium (Summon-bot port).

Store state lives in dedicated collections, mirroring Summon-bot's SQL tables:

- ``user_inventory`` — one document per purchase row:
  ``{user_id, item_id, uses_remaining, purchased_at, expires_at}`` (24h expiry).
- ``premium`` — one document per user: ``{user_id, expires_at, granted_at, granted_by}``.
- ``cooldowns`` — one document per (user_id, command): ``{user_id, command, until}``.

Earlier builds embedded ``inventory`` / ``premium_until`` / ``bomb_cd_until`` /
``steal_cd_until`` on the user document; those legacy fields are migrated into
the collections lazily, the first time each user touches the store.

Inventory mutations run under a per-user in-process lock (Nyxa is a
single-process bot, the same assumption its spawn/guess state makes).
"""

import asyncio
from datetime import datetime, timedelta

from aoiwaifu import (
    user_collection,
    user_inventory_collection,
    premium_users_collection,
    store_cooldowns_collection,
)
from aoiwaifu.unit import store_logic

try:
    from aoiwaifu.unit import premium_tiers
except Exception:  # pragma: no cover - minimal/stubbed environments (tests)
    import importlib.util as _ilu
    from pathlib import Path as _Path

    _spec = _ilu.spec_from_file_location(
        "premium_tiers", _Path(__file__).with_name("premium_tiers.py")
    )
    premium_tiers = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(premium_tiers)

_locks = {}
_indexes_ready = False


def _lock_for(user_id: int) -> asyncio.Lock:
    return _locks.setdefault(int(user_id), asyncio.Lock())


def user_lock(user_id: int) -> asyncio.Lock:
    """Public per-user lock for multi-document critical sections."""
    return _lock_for(int(user_id))


def _utcnow() -> datetime:
    return datetime.utcnow()


async def _ensure_indexes() -> None:
    global _indexes_ready
    if _indexes_ready:
        return
    try:
        await user_inventory_collection.create_index([("user_id", 1), ("expires_at", 1)])
        await user_inventory_collection.create_index([("user_id", 1), ("item_id", 1)])
        await premium_users_collection.create_index("user_id", unique=True)
        await store_cooldowns_collection.create_index([("user_id", 1), ("command", 1)], unique=True)
    except Exception:
        # Index creation is best-effort; queries still work without it.
        pass
    _indexes_ready = True


# --------------------------------------------------------------------------
# Lazy migration of the legacy embedded user-document fields
# --------------------------------------------------------------------------

async def ensure_migrated(user_id: int) -> None:
    """Move legacy embedded store fields into the dedicated collections."""
    await _ensure_indexes()
    uid = int(user_id)
    # Atomically claim the migration: only the first caller proceeds.
    claim = await user_collection.find_one_and_update(
        {"id": uid, "store_migrated": {"$ne": True}},
        {"$set": {"store_migrated": True}},
    )
    if not claim:
        return
    doc = claim

    legacy_rows = doc.get("inventory") or []
    rows_to_insert = []
    for row in legacy_rows:
        if not isinstance(row, dict) or not row.get("item_id"):
            continue
        entry = dict(row)
        entry["user_id"] = uid
        try:
            entry["uses_remaining"] = int(entry.get("uses_remaining", 0) or 0)
        except (TypeError, ValueError):
            entry["uses_remaining"] = 0
        rows_to_insert.append(entry)
    if rows_to_insert:
        await user_inventory_collection.insert_many(rows_to_insert)

    premium_until = doc.get("premium_until")
    if premium_until:
        await premium_users_collection.update_one(
            {"user_id": uid},
            {
                "$set": {
                    "expires_at": premium_until,
                    "granted_at": doc.get("premium_granted_by") or _utcnow(),
                }
            },
            upsert=True,
        )

    for command, field in (("bomb", "bomb_cd_until"), ("steal", "steal_cd_until")):
        until = doc.get(field)
        if until:
            await store_cooldowns_collection.update_one(
                {"user_id": uid, "command": command},
                {"$set": {"until": until}},
                upsert=True,
            )

    await user_collection.update_one(
        {"id": uid},
        {
            "$unset": {
                "inventory": "",
                "premium_until": "",
                "premium_granted_by": "",
                "bomb_cd_until": "",
                "steal_cd_until": "",
            },
        },
    )


# --------------------------------------------------------------------------
# Inventory
# --------------------------------------------------------------------------

def _row_public(row: dict) -> dict:
    return {
        "item_id": row.get("item_id"),
        "uses_remaining": int(row.get("uses_remaining", 0) or 0),
        "purchased_at": row.get("purchased_at"),
        "expires_at": row.get("expires_at"),
    }


async def _prune_locked(user_id: int, now: datetime) -> None:
    await user_inventory_collection.delete_many(
        {"user_id": int(user_id), "$or": [
            {"expires_at": {"$lte": now}},
            {"uses_remaining": {"$lte": 0}},
        ]},
    )


async def inventory_rows(user_id: int) -> list:
    """Live (unexpired, uses > 0) rows for a user; prunes expired rows first.

    Call this while holding ``user_lock(user_id)`` for write paths, or on its
    own for reads (read-only pruning is best-effort).
    """
    now = _utcnow()
    await _prune_locked(user_id, now)
    rows = await user_inventory_collection.find(
        {"user_id": int(user_id)},
        {"item_id": 1, "uses_remaining": 1, "purchased_at": 1, "expires_at": 1},
    ).to_list(length=None)
    return [_row_public(row) for row in rows]


async def get_inventory(user_id: int) -> list:
    await ensure_migrated(user_id)
    return await inventory_rows(user_id)


async def consume_item_unlocked(user_id: int, item_id: str, qty: int = 1):
    """Consume ``qty`` uses of ``item_id``. Caller must hold ``user_lock``.

    Returns (consumed_qty, remaining_total_uses_after).
    """
    now = _utcnow()
    await _prune_locked(user_id, now)
    rows = await user_inventory_collection.find(
        {"user_id": int(user_id), "item_id": item_id, "uses_remaining": {"$gt": 0}},
        {"uses_remaining": 1, "expires_at": 1},
    ).sort("expires_at", 1).to_list(length=None)

    taken = 0
    remaining_needed = int(qty or 1)
    for row in rows:
        if remaining_needed <= 0:
            break
        available = int(row.get("uses_remaining", 0) or 0)
        take = min(available, remaining_needed)
        if take <= 0:
            continue
        updated = await user_inventory_collection.update_one(
            {"_id": row["_id"], "uses_remaining": {"$gte": take}},
            {"$inc": {"uses_remaining": -take}},
        )
        if updated.modified_count != 1:
            continue
        if available - take <= 0:
            await user_inventory_collection.delete_one({"_id": row["_id"]})
        taken += take
        remaining_needed -= take

    return taken, await _owned_locked(user_id, item_id, now)


async def consume_item(user_id: int, item_id: str, qty: int = 1):
    """Consume ``qty`` uses of ``item_id``. Returns (consumed_qty, remaining_uses)."""
    async with _lock_for(user_id):
        await ensure_migrated(user_id)
        return await consume_item_unlocked(user_id, item_id, qty)


async def _owned_locked(user_id: int, item_id: str, now: datetime | None = None) -> int:
    now = now or _utcnow()
    result = await user_inventory_collection.aggregate([
        {"$match": {"user_id": int(user_id), "item_id": item_id,
                    "expires_at": {"$gt": now}, "uses_remaining": {"$gt": 0}}},
        {"$group": {"_id": None, "total": {"$sum": "$uses_remaining"}}},
    ]).to_list(length=1)
    return int(result[0]["total"]) if result else 0


async def add_item_unlocked(user_id: int, item_id: str) -> dict:
    """Insert one purchase row for ``item_id``. Caller must hold ``user_lock``."""
    now = _utcnow()
    row = store_logic.make_inventory_row(item_id, now)
    row["user_id"] = int(user_id)
    result = await user_inventory_collection.insert_one(row)
    row["_id"] = result.inserted_id
    return _row_public(row)


async def add_item(user_id: int, item_id: str):
    async with _lock_for(user_id):
        await ensure_migrated(user_id)
        await _prune_locked(user_id, _utcnow())
        return await add_item_unlocked(user_id, item_id)


async def buy_item(user_id: int, item_id: str, *, is_premium: bool = False):
    """Atomically (per-user locked) buy one purchase of ``item_id``.

    Returns (ok: bool, reason: str, cost: int). reason is one of:
    'ok', 'unknown_item', 'too_poor', 'max_owned'.
    """
    item = store_logic.ITEMS.get(item_id)
    if not item:
        return False, "unknown_item", 0
    cost = 0 if is_premium else int(item["cost"])
    async with _lock_for(user_id):
        await ensure_migrated(user_id)
        now = _utcnow()
        await _prune_locked(user_id, now)
        owned = await _owned_locked(user_id, item_id, now)
        if owned >= int(item["max"]):
            return False, "max_owned", cost
        debited = False
        if cost > 0:
            doc = await user_collection.find_one({"id": int(user_id)}, {"balance": 1})
            balance = int((doc or {}).get("balance", 0) or 0)
            if balance < cost:
                return False, "too_poor", cost
            updated = await user_collection.find_one_and_update(
                {"id": int(user_id), "balance": {"$gte": cost}},
                {"$inc": {"balance": -cost}},
                upsert=False,
            )
            if not updated:
                return False, "too_poor", cost
            debited = True
        try:
            await add_item_unlocked(user_id, item_id)
        except Exception:
            if debited:
                # Compensate the debit so a failed grant never eats coins.
                await user_collection.update_one(
                    {"id": int(user_id)},
                    {"$inc": {"balance": cost}},
                )
            raise
        return True, "ok", cost


async def owned_uses(user_id: int, item_id: str) -> int:
    await ensure_migrated(user_id)
    return await _owned_locked(user_id, item_id)


# --------------------------------------------------------------------------
# Premium
# --------------------------------------------------------------------------

async def get_premium(user_id: int):
    """Return ``(expires_at|None, tier|None)``.

    Legacy documents with no ``tier`` are reported as the default (gold) tier —
    their perks were at least that good. Expired/absent docs → ``(None, None)``.
    """
    await ensure_migrated(user_id)
    doc = await premium_users_collection.find_one({"user_id": int(user_id)}, {"expires_at": 1, "tier": 1})
    until = (doc or {}).get("expires_at")
    if isinstance(until, str):
        try:
            until = datetime.fromisoformat(until)
        except ValueError:
            return None, None
    if not isinstance(until, datetime):
        return None, None
    tier = premium_tiers.normalize_tier((doc or {}).get("tier"))
    if doc and tier is None:
        tier = premium_tiers.DEFAULT_TIER
    return until, tier


async def get_premium_until(user_id: int):
    until, _tier = await get_premium(user_id)
    return until


async def get_premium_tier(user_id: int):
    """Active tier string ('gold', …) or None when not currently premium."""
    until, tier = await get_premium(user_id)
    if until and until > _utcnow():
        return tier or premium_tiers.DEFAULT_TIER
    return None


async def is_user_premium(user_id: int) -> bool:
    until = await get_premium_until(user_id)
    return bool(until and until > _utcnow())


async def grant_premium(user_id: int, delta, granted_by=None, tier=None) -> datetime:
    """Extend an active premium, otherwise start a fresh term from now.

    Stacking rule: the term always extends by ``delta``; the tier is the
    BETTER of (requested tier, currently-held tier) so a cheaper grant never
    demotes a higher active tier.
    """
    async with _lock_for(user_id):
        await ensure_migrated(user_id)
        current_until, current_tier = await get_premium(user_id)
        base = current_until if (current_until and current_until > _utcnow()) else _utcnow()
        new_until = base + delta
        requested = premium_tiers.normalize_tier(tier) or premium_tiers.DEFAULT_TIER
        new_tier = (
            premium_tiers.better_tier(requested, current_tier)
            if (current_until and current_until > _utcnow() and current_tier)
            else requested
        )
        await premium_users_collection.update_one(
            {"user_id": int(user_id)},
            {
                "$set": {
                    "expires_at": new_until,
                    "tier": new_tier,
                    "granted_at": _utcnow(),
                    **({"granted_by": int(granted_by)} if granted_by is not None else {}),
                }
            },
            upsert=True,
        )
        return new_until


async def revoke_premium(user_id: int) -> None:
    await ensure_migrated(user_id)
    await premium_users_collection.delete_one({"user_id": int(user_id)})


# --------------------------------------------------------------------------
# Cooldowns
# --------------------------------------------------------------------------

_COOLDOWN_COMMANDS = {"bomb", "steal"}


async def cooldown_remaining(user_id: int, kind: str) -> int:
    if kind not in _COOLDOWN_COMMANDS:
        return 0
    await ensure_migrated(user_id)
    doc = await store_cooldowns_collection.find_one(
        {"user_id": int(user_id), "command": kind}, {"until": 1}
    )
    until = (doc or {}).get("until")
    if isinstance(until, str):
        try:
            until = datetime.fromisoformat(until)
        except ValueError:
            return 0
    if not isinstance(until, datetime):
        return 0
    return max(0, int((until - _utcnow()).total_seconds()))


async def set_cooldown(user_id: int, kind: str, seconds: int) -> None:
    if kind not in _COOLDOWN_COMMANDS:
        return
    await ensure_migrated(user_id)
    until = _utcnow() + timedelta(seconds=int(seconds))
    await store_cooldowns_collection.update_one(
        {"user_id": int(user_id), "command": kind},
        {"$set": {"until": until}},
        upsert=True,
    )

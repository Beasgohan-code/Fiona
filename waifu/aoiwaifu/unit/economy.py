"""Durable idempotent wallet operations and restart-safe transfers.

Every wallet write stores its operation key in the same Mongo user-document
update as the currency delta. A durable operation record is written first;
retries can therefore distinguish an unapplied write from an uncertain Mongo
acknowledgement. The temporary marker is removed only after the operation is
marked complete, so markers stay bounded to in-flight work.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from aoiwaifu import db, user_collection

logger = logging.getLogger(__name__)
wallet_operations = db["wallet_operations"]
wallet_transfers = db["wallet_transfers"]
_user_locks: dict[int, asyncio.Lock] = {}
_transfer_locks: dict[str, asyncio.Lock] = {}
_MARKER_FIELD = "_wallet_pending_ops"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean_mapping(value: dict | None) -> dict:
    if not isinstance(value, dict):
        return {}
    return {str(key): item for key, item in value.items() if isinstance(key, str) and key and not key.startswith("$") and "." not in key}


def _user_lock(user_id: int) -> asyncio.Lock:
    return _user_locks.setdefault(int(user_id), asyncio.Lock())


def _transfer_lock(operation_id: str) -> asyncio.Lock:
    return _transfer_locks.setdefault(operation_id, asyncio.Lock())


def _operation_id(value: object) -> str:
    operation_id = str(value or "").strip()
    if not operation_id or len(operation_id) > 240 or operation_id.startswith("$"):
        raise ValueError("A stable wallet operation key is required.")
    return operation_id


async def _save_wallet_operation(
    operation_id: str,
    user_id: int,
    coins: int,
    tokens: int,
    require_coins: int,
    extra_inc: dict,
    extra_set: dict,
    extra_add_to_set: dict,
) -> dict:
    payload = {
        "user_id": int(user_id),
        "coins": int(coins),
        "tokens": int(tokens),
        "require_coins": int(require_coins),
        "extra_inc": extra_inc,
        "extra_set": extra_set,
        "extra_add_to_set": extra_add_to_set,
    }
    await wallet_operations.update_one(
        {"_id": operation_id},
        {"$setOnInsert": {**payload, "status": "pending", "created_at": _now()}},
        upsert=True,
    )
    operation = await wallet_operations.find_one({"_id": operation_id})
    if not operation:
        raise RuntimeError("Wallet operation could not be read after preparation.")
    for key, expected in payload.items():
        existing = operation.get(key)
        if existing != expected:
            raise ValueError("Wallet operation key was reused with different data.")
    return operation


async def _finish_wallet_operation(operation_id: str, user_id: int) -> None:
    await wallet_operations.update_one(
        {"_id": operation_id, "status": {"$ne": "complete"}},
        {"$set": {"status": "complete", "completed_at": _now()}},
    )
    # The marker is safe to remove only after the durable ledger is complete.
    await user_collection.update_one(
        {"id": int(user_id)},
        {"$pull": {_MARKER_FIELD: operation_id}},
    )


async def _apply_prepared_wallet_operation(operation: dict) -> dict:
    operation_id = str(operation["_id"])
    user_id = int(operation["user_id"])
    coins = int(operation.get("coins", 0) or 0)
    tokens = int(operation.get("tokens", 0) or 0)
    required = int(operation.get("require_coins", 0) or 0)
    extra_inc = _clean_mapping(operation.get("extra_inc"))
    extra_set = _clean_mapping(operation.get("extra_set"))
    extra_add_to_set = _clean_mapping(operation.get("extra_add_to_set"))

    async with _user_lock(user_id):
        current = await user_collection.find_one(
            {"id": user_id},
            {"balance": 1, "tokens": 1, _MARKER_FIELD: 1},
        )
        if current and operation_id in (current.get(_MARKER_FIELD) or []):
            await _finish_wallet_operation(operation_id, user_id)
            current = await user_collection.find_one({"id": user_id}, {"balance": 1, "tokens": 1}) or {}
            return {
                "ok": True,
                "applied": True,
                "already_applied": True,
                "reason": "ok",
                "balance": int(current.get("balance", 0) or 0),
                "tokens": int(current.get("tokens", 0) or 0),
            }

        if current is None:
            await user_collection.update_one(
                {"id": user_id},
                {"$setOnInsert": {"id": user_id, "balance": 0, "tokens": 0}},
                upsert=True,
            )

        update: dict[str, dict] = {}
        inc = {"balance": coins, "tokens": tokens}
        inc.update({key: int(value) for key, value in extra_inc.items()})
        inc = {key: value for key, value in inc.items() if value}
        if inc:
            update["$inc"] = inc
        update["$addToSet"] = {_MARKER_FIELD: operation_id}
        for key, value in extra_add_to_set.items():
            update["$addToSet"][key] = value
        if extra_set:
            update["$set"] = extra_set

        wallet_filter: dict[str, Any] = {"id": user_id, _MARKER_FIELD: {"$ne": operation_id}}
        if required > 0:
            wallet_filter["balance"] = {"$gte": required}

        try:
            result = await user_collection.update_one(wallet_filter, update, upsert=False)
        except Exception:
            # A network timeout may happen after Mongo applied the atomic write.
            # Keep the ledger pending; a retry will find the marker and finish.
            raise

        if not result.matched_count:
            current = await user_collection.find_one(
                {"id": user_id},
                {"balance": 1, "tokens": 1, _MARKER_FIELD: 1},
            )
            if current and operation_id in (current.get(_MARKER_FIELD) or []):
                await _finish_wallet_operation(operation_id, user_id)
                return {
                    "ok": True,
                    "applied": True,
                    "already_applied": True,
                    "reason": "ok",
                    "balance": int(current.get("balance", 0) or 0),
                    "tokens": int(current.get("tokens", 0) or 0),
                }
            if required > 0 and int((current or {}).get("balance", 0) or 0) < required:
                await wallet_operations.update_one(
                    {"_id": operation_id, "status": {"$ne": "complete"}},
                    {"$set": {"status": "failed", "reason": "insufficient_balance", "completed_at": _now()}},
                )
                return {
                    "ok": False,
                    "applied": False,
                    "already_applied": False,
                    "reason": "insufficient_balance",
                    "balance": int((current or {}).get("balance", 0) or 0),
                    "tokens": int((current or {}).get("tokens", 0) or 0),
                }
            # A user document can disappear between our initial read and the
            # conditional write (for example, account deletion). Recreate the
            # empty wallet once, then retry without recursively acquiring the
            # same per-user lock.
            if current is None:
                await user_collection.update_one(
                    {"id": user_id},
                    {"$setOnInsert": {"id": user_id, "balance": 0, "tokens": 0}},
                    upsert=True,
                )
                result = await user_collection.update_one(wallet_filter, update, upsert=False)
                if result.matched_count:
                    await _finish_wallet_operation(operation_id, user_id)
                    current = await user_collection.find_one({"id": user_id}, {"balance": 1, "tokens": 1}) or {}
                    return {
                        "ok": True,
                        "applied": True,
                        "already_applied": False,
                        "reason": "ok",
                        "balance": int(current.get("balance", 0) or 0),
                        "tokens": int(current.get("tokens", 0) or 0),
                    }
            raise RuntimeError("Wallet operation did not match its account document.")

        await _finish_wallet_operation(operation_id, user_id)
        current = await user_collection.find_one({"id": user_id}, {"balance": 1, "tokens": 1}) or {}
        return {
            "ok": True,
            "applied": True,
            "already_applied": False,
            "reason": "ok",
            "balance": int(current.get("balance", 0) or 0),
            "tokens": int(current.get("tokens", 0) or 0),
        }


async def apply_wallet_delta(
    user_id: int,
    operation_id: str,
    *,
    coins: int = 0,
    tokens: int = 0,
    require_coins: int = 0,
    extra_inc: dict | None = None,
    extra_set: dict | None = None,
    extra_add_to_set: dict | None = None,
) -> dict:
    """Apply an idempotent, durable wallet mutation using a stable key.

    ``require_coins`` makes a negative transfer debit conditional. Optional
    profile fields are updated atomically with the wallet delta (useful for
    rewards that also increment a counter or append a one-time history row).
    """
    uid = int(user_id)
    operation_id = _operation_id(operation_id)
    coins = int(coins or 0)
    tokens = int(tokens or 0)
    require_coins = int(require_coins or 0)
    if uid <= 0:
        raise ValueError("Wallet user id must be positive.")
    if not coins and not tokens and not extra_inc and not extra_set and not extra_add_to_set:
        raise ValueError("Wallet operation must change at least one field.")
    if require_coins < 0:
        raise ValueError("Required coin balance cannot be negative.")

    operation = await _save_wallet_operation(
        operation_id,
        uid,
        coins,
        tokens,
        require_coins,
        _clean_mapping(extra_inc),
        _clean_mapping(extra_set),
        _clean_mapping(extra_add_to_set),
    )
    if operation.get("status") == "complete":
        await user_collection.update_one(
            {"id": uid}, {"$pull": {_MARKER_FIELD: operation_id}}
        )
        current = await user_collection.find_one({"id": uid}, {"balance": 1, "tokens": 1}) or {}
        return {
            "ok": True,
            "applied": False,
            "already_applied": True,
            "reason": "ok",
            "balance": int(current.get("balance", 0) or 0),
            "tokens": int(current.get("tokens", 0) or 0),
        }
    if operation.get("status") == "failed":
        current = await user_collection.find_one({"id": uid}, {"balance": 1, "tokens": 1}) or {}
        return {
            "ok": False,
            "applied": False,
            "already_applied": False,
            "reason": operation.get("reason", "failed"),
            "balance": int(current.get("balance", 0) or 0),
            "tokens": int(current.get("tokens", 0) or 0),
        }
    return await _apply_prepared_wallet_operation(operation)


async def claim_wallet_reward(
    user_id: int,
    operation_id: str,
    *,
    claim_field: str,
    window_start: datetime,
    claimed_at: datetime,
    coins: int,
    tokens: int = 0,
    extra_set: dict | None = None,
) -> dict:
    """Atomically claim a time window and its reward, with a durable retry key."""
    uid = int(user_id)
    operation_id = _operation_id(operation_id)
    if uid <= 0 or not claim_field or claim_field.startswith("$") or "." in claim_field:
        raise ValueError("Invalid wallet claim identity.")
    extra_set = _clean_mapping(extra_set)
    payload = {
        "user_id": uid,
        "coins": int(coins),
        "tokens": int(tokens),
        "claim_field": claim_field,
        "window_start": window_start,
        "extra_set": extra_set,
    }
    await wallet_operations.update_one(
        {"_id": operation_id},
        {
            "$setOnInsert": {
                **payload,
                "claim_at": claimed_at,
                "status": "pending",
                "created_at": _now(),
            }
        },
        upsert=True,
    )
    operation = await wallet_operations.find_one({"_id": operation_id})
    if not operation:
        raise RuntimeError("Wallet claim could not be read after preparation.")
    if any(operation.get(key) != value for key, value in payload.items()):
        raise ValueError("Wallet claim key was reused with different data.")
    if operation.get("status") == "complete":
        current = await user_collection.find_one({"id": uid}, {"balance": 1, "tokens": 1}) or {}
        return {
            "ok": True,
            "claimed": False,
            "already_claimed": True,
            "reason": "already_claimed",
            "balance": int(current.get("balance", 0) or 0),
            "tokens": int(current.get("tokens", 0) or 0),
        }
    if operation.get("status") == "failed":
        current = await user_collection.find_one({"id": uid}, {"balance": 1, "tokens": 1}) or {}
        return {
            "ok": False,
            "claimed": False,
            "already_claimed": True,
            "reason": operation.get("reason", "already_claimed"),
            "balance": int(current.get("balance", 0) or 0),
            "tokens": int(current.get("tokens", 0) or 0),
        }

    async with _user_lock(uid):
        current = await user_collection.find_one(
            {"id": uid}, {"balance": 1, "tokens": 1, _MARKER_FIELD: 1}
        )
        if current and operation_id in (current.get(_MARKER_FIELD) or []):
            await _finish_wallet_operation(operation_id, uid)
            current = await user_collection.find_one({"id": uid}, {"balance": 1, "tokens": 1}) or {}
            return {
                "ok": True,
                "claimed": True,
                "already_claimed": True,
                "reason": "ok",
                "balance": int(current.get("balance", 0) or 0),
                "tokens": int(current.get("tokens", 0) or 0),
            }
        if current is None:
            await user_collection.update_one(
                {"id": uid},
                {"$setOnInsert": {"id": uid, "balance": 0, "tokens": 0}},
                upsert=True,
            )

        claim_filter = {
            "id": uid,
            _MARKER_FIELD: {"$ne": operation_id},
            "$or": [
                {claim_field: {"$lt": window_start}},
                {claim_field: None},
            ],
        }
        inc = {key: value for key, value in {"balance": int(coins), "tokens": int(tokens)}.items() if value}
        update = {
            "$set": {claim_field: operation.get("claim_at"), **_clean_mapping(operation.get("extra_set"))},
            "$addToSet": {_MARKER_FIELD: operation_id},
        }
        if inc:
            update["$inc"] = inc
        result = await user_collection.update_one(claim_filter, update, upsert=False)
        if result.matched_count:
            await _finish_wallet_operation(operation_id, uid)
            current = await user_collection.find_one({"id": uid}, {"balance": 1, "tokens": 1}) or {}
            return {
                "ok": True,
                "claimed": True,
                "already_claimed": False,
                "reason": "ok",
                "balance": int(current.get("balance", 0) or 0),
                "tokens": int(current.get("tokens", 0) or 0),
            }

        current = await user_collection.find_one(
            {"id": uid}, {"balance": 1, "tokens": 1, _MARKER_FIELD: 1}
        ) or {}
        if operation_id in (current.get(_MARKER_FIELD) or []):
            await _finish_wallet_operation(operation_id, uid)
            return {
                "ok": True,
                "claimed": True,
                "already_claimed": True,
                "reason": "ok",
                "balance": int(current.get("balance", 0) or 0),
                "tokens": int(current.get("tokens", 0) or 0),
            }
        await wallet_operations.update_one(
            {"_id": operation_id, "status": {"$ne": "complete"}},
            {"$set": {"status": "failed", "reason": "already_claimed", "completed_at": _now()}},
        )
        return {
            "ok": False,
            "claimed": False,
            "already_claimed": True,
            "reason": "already_claimed",
            "balance": int(current.get("balance", 0) or 0),
            "tokens": int(current.get("tokens", 0) or 0),
        }


async def _recover_claim_operation(operation: dict) -> dict:
    """Replay the exact saved claim payload after a timeout or process restart."""
    return await claim_wallet_reward(
        int(operation["user_id"]),
        str(operation["_id"]),
        claim_field=str(operation["claim_field"]),
        window_start=operation["window_start"],
        claimed_at=operation["claim_at"],
        coins=int(operation.get("coins", 0) or 0),
        tokens=int(operation.get("tokens", 0) or 0),
        extra_set=operation.get("extra_set") or {},
    )


async def create_wallet_transfer(operation_id: str, sender_id: int, recipient_id: int, amount: int) -> dict:
    """Prepare or resume a retry-safe coin transfer."""
    operation_id = _operation_id(operation_id)
    sender_id, recipient_id, amount = int(sender_id), int(recipient_id), int(amount)
    if sender_id <= 0 or recipient_id <= 0 or sender_id == recipient_id or amount <= 0:
        raise ValueError("Invalid wallet transfer.")
    payload = {"sender_id": sender_id, "recipient_id": recipient_id, "amount": amount}
    await wallet_transfers.update_one(
        {"_id": operation_id},
        {"$setOnInsert": {**payload, "status": "pending", "created_at": _now()}},
        upsert=True,
    )
    transfer = await wallet_transfers.find_one({"_id": operation_id})
    if not transfer or any(transfer.get(key) != value for key, value in payload.items()):
        raise ValueError("Transfer key was reused with different data.")
    return await settle_wallet_transfer(operation_id)


async def settle_wallet_transfer(operation_id: str) -> dict:
    operation_id = _operation_id(operation_id)
    async with _transfer_lock(operation_id):
        transfer = await wallet_transfers.find_one({"_id": operation_id})
        if not transfer:
            return {"ok": False, "status": "missing"}
        if transfer.get("status") in {"complete", "failed"}:
            return {"ok": transfer.get("status") == "complete", "status": transfer["status"], "reason": transfer.get("reason")}
        sender_id = int(transfer["sender_id"])
        recipient_id = int(transfer["recipient_id"])
        amount = int(transfer["amount"])
        debit = await apply_wallet_delta(
            sender_id,
            f"{operation_id}:debit",
            coins=-amount,
            require_coins=amount,
        )
        if not debit["ok"]:
            await wallet_transfers.update_one(
                {"_id": operation_id, "status": {"$ne": "complete"}},
                {"$set": {"status": "failed", "reason": debit.get("reason", "insufficient_balance"), "completed_at": _now()}},
            )
            return {"ok": False, "status": "failed", "reason": debit.get("reason", "insufficient_balance")}

        credit = await apply_wallet_delta(
            recipient_id,
            f"{operation_id}:credit",
            coins=amount,
        )
        if not credit["ok"]:
            return {"ok": False, "status": "pending", "reason": credit.get("reason", "pending")}
        await wallet_transfers.update_one(
            {"_id": operation_id, "status": {"$ne": "complete"}},
            {"$set": {"status": "complete", "completed_at": _now()}},
        )
        return {"ok": True, "status": "complete", "reason": "ok"}


async def recover_wallet_operations(limit: int = 500) -> dict[str, int]:
    """Retry unfinished idempotent wallet deltas after timeouts or restarts."""
    cursor = wallet_operations.find({"status": "pending"}).limit(max(1, int(limit)))
    operations = await cursor.to_list(length=max(1, int(limit)))
    completed = 0
    failed = 0
    for operation in operations:
        try:
            if operation.get("claim_field"):
                result = await _recover_claim_operation(operation)
                if result.get("ok") and result.get("claimed"):
                    completed += 1
                elif result.get("reason") == "already_claimed":
                    failed += 1
                continue
            result = await apply_wallet_delta(
                int(operation["user_id"]),
                str(operation["_id"]),
                coins=int(operation.get("coins", 0) or 0),
                tokens=int(operation.get("tokens", 0) or 0),
                require_coins=int(operation.get("require_coins", 0) or 0),
                extra_inc=operation.get("extra_inc") or {},
                extra_set=operation.get("extra_set") or {},
                extra_add_to_set=operation.get("extra_add_to_set") or {},
            )
            if result.get("ok"):
                completed += 1
            elif result.get("reason") == "insufficient_balance":
                failed += 1
        except Exception as exc:
            logger.warning("Wallet operation recovery remains pending (%s).", type(exc).__name__)

    cursor = wallet_transfers.find({"status": "pending"}).limit(max(1, int(limit)))
    transfers = await cursor.to_list(length=max(1, int(limit)))
    transfer_done = 0
    for transfer in transfers:
        try:
            result = await settle_wallet_transfer(str(transfer["_id"]))
            transfer_done += result.get("status") == "complete"
        except Exception as exc:
            logger.warning("Wallet transfer recovery remains pending (%s).", type(exc).__name__)
    return {"wallet_operations": completed, "failed_operations": failed, "transfers": transfer_done}


__all__ = [
    "apply_wallet_delta",
    "create_wallet_transfer",
    "recover_wallet_operations",
    "settle_wallet_transfer",
    "wallet_operations",
    "wallet_transfers",
]

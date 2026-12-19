"""Mongo-backed per-group karma votes with one replaceable vote per voter/target."""
from __future__ import annotations

import inspect
import time
from typing import Any

_COLLECTION = "group_karma_votes"
_INDEXES_READY = False


def _collection():
    # Lazy import keeps the adapter testable without the application bootstrapped.
    from aoiwaifu import db

    return db[_COLLECTION]


async def _ensure_indexes(collection) -> None:
    global _INDEXES_READY
    if _INDEXES_READY:
        return
    await collection.create_index(
        [("chat_id", 1), ("voter_id", 1), ("target_id", 1)],
        unique=True,
        name="group_karma_one_vote_per_pair",
    )
    await collection.create_index(
        [("chat_id", 1), ("target_id", 1), ("updated_at", -1)],
        name="group_karma_target_lookup",
    )
    _INDEXES_READY = True


async def _aggregate(collection, pipeline: list[dict[str, Any]], limit: int) -> list[dict]:
    cursor = collection.aggregate(pipeline)
    if inspect.isawaitable(cursor):
        cursor = await cursor
    result = cursor.to_list(length=int(limit))
    if inspect.isawaitable(result):
        result = await result
    return list(result or [])


async def apply_vote(
    *,
    chat_id: int,
    voter_id: int,
    target_id: int,
    target_name: str,
    vote: int,
    now: float | None = None,
) -> dict[str, int | bool | None]:
    """Set a voter's current +/-1 vote; repeating the same vote is a no-op."""
    chat_id = int(chat_id)
    voter_id = int(voter_id)
    target_id = int(target_id)
    vote = int(vote)
    if vote not in {-1, 1}:
        raise ValueError("vote must be +1 or -1")
    if voter_id <= 0 or target_id <= 0:
        raise ValueError("voter and target IDs must be positive")
    if voter_id == target_id:
        raise ValueError("users cannot vote on their own karma")

    collection = _collection()
    await _ensure_indexes(collection)
    key = {"chat_id": chat_id, "voter_id": voter_id, "target_id": target_id}
    existing = await collection.find_one(key, {"vote": 1})
    previous = int(existing["vote"]) if existing and existing.get("vote") in {-1, 1} else None
    if previous == vote:
        return {"changed": False, "previous_vote": previous, "vote": vote}

    update = {
        "$set": {
            "chat_id": chat_id,
            "voter_id": voter_id,
            "target_id": target_id,
            "target_name": str(target_name or "User").replace("\n", " ")[:64],
            "vote": vote,
            "updated_at": float(time.time() if now is None else now),
        }
    }
    try:
        await collection.update_one(key, update, upsert=True)
    except Exception as exc:
        if type(exc).__name__ != "DuplicateKeyError" and getattr(exc, "code", None) != 11000:
            raise
        # Another process may have inserted the unique vote between find_one
        # and update_one. Retry as an update; never create a second vote.
        result = await collection.update_one(key, update, upsert=False)
        if not getattr(result, "matched_count", 0):
            raise
    return {"changed": True, "previous_vote": previous, "vote": vote}


async def get_karma(*, chat_id: int, user_id: int) -> int:
    """Return the net group karma for a member."""
    collection = _collection()
    await _ensure_indexes(collection)
    docs = await _aggregate(
        collection,
        [
            {"$match": {"chat_id": int(chat_id), "target_id": int(user_id)}},
            {"$group": {"_id": None, "karma": {"$sum": "$vote"}}},
            {"$limit": 1},
        ],
        1,
    )
    return int(docs[0].get("karma") or 0) if docs else 0


async def top_karma(*, chat_id: int, limit: int = 10) -> list[dict]:
    """Return a bounded, group-scoped karma leaderboard."""
    limit = max(1, min(25, int(limit)))
    collection = _collection()
    await _ensure_indexes(collection)
    docs = await _aggregate(
        collection,
        [
            {"$match": {"chat_id": int(chat_id)}},
            {"$sort": {"updated_at": -1}},
            {
                "$group": {
                    "_id": "$target_id",
                    "name": {"$first": "$target_name"},
                    "karma": {"$sum": "$vote"},
                }
            },
            {"$sort": {"karma": -1, "name": 1}},
            {"$limit": limit},
        ],
        limit,
    )
    return [
        {
            "user_id": int(doc["_id"]),
            "name": str(doc.get("name") or "User")[:64],
            "karma": int(doc.get("karma") or 0),
        }
        for doc in docs
    ]

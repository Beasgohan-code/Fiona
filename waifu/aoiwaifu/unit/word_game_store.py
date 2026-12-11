"""Mongo-backed history and score events for Nyxa's group arcade games."""
from __future__ import annotations

import inspect
import time
from datetime import datetime, timedelta, timezone

_SCORE_COLLECTION = "word_game_score_events"
_HISTORY_COLLECTION = "wordseek_history"
_SUGGESTIONS_COLLECTION = "wordseek_suggestions"
_INDEXES_READY = False
_HISTORY_INDEX_READY = False
_SUGGESTIONS_INDEX_READY = False


def _collection(name: str = _SCORE_COLLECTION):
    # Lazy import keeps pure game mechanics and offline tests independent from
    # Nyxa's configured Mongo client.
    from aoiwaifu import db

    return db[name]


def period_cutoff(period: str, now: datetime | None = None) -> float | None:
    """Return a UTC timestamp cutoff for a leaderboard period, or None for all time."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    if period == "today":
        return current.astimezone(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).timestamp()
    durations = {
        "week": timedelta(days=7),
        "month": timedelta(days=30),
        "year": timedelta(days=365),
    }
    if period in durations:
        return (current - durations[period]).timestamp()
    if period == "all":
        return None
    raise ValueError(f"unsupported leaderboard period: {period}")


async def _ensure_indexes(collection) -> None:
    global _INDEXES_READY
    if _INDEXES_READY:
        return
    await collection.create_index(
        [("chat_id", 1), ("game", 1), ("length", 1), ("ts", -1)],
        name="arcade_chat_game_time",
    )
    await collection.create_index(
        [("game", 1), ("length", 1), ("ts", -1)],
        name="arcade_global_game_time",
    )
    await collection.create_index(
        [("user_id", 1), ("chat_id", 1), ("game", 1), ("ts", -1)],
        name="arcade_user_game_time",
    )
    _INDEXES_READY = True


async def _ensure_history_index(collection) -> None:
    global _HISTORY_INDEX_READY
    if _HISTORY_INDEX_READY:
        return
    await collection.create_index(
        "chat_id",
        unique=True,
        name="wordseek_chat_history",
    )
    _HISTORY_INDEX_READY = True


async def record_score_event(
    *,
    chat_id: int,
    user_id: int,
    name: str,
    points: int,
    game: str,
    length: int | None = None,
    ts: float | None = None,
) -> None:
    """Persist one awarded score event."""
    game = str(game).strip().lower()
    if not game or len(game) > 32:
        raise ValueError("game must be a short non-empty name")
    score = max(0, int(points))
    if score == 0:
        return
    collection = _collection()
    await _ensure_indexes(collection)
    event = {
        "chat_id": int(chat_id),
        "user_id": int(user_id),
        "name": str(name or "Player")[:48],
        "points": score,
        "game": game,
        "ts": float(time.time() if ts is None else ts),
    }
    if length is not None:
        event["length"] = int(length)
    await collection.insert_one(event)


async def _aggregate(collection, pipeline: list[dict], limit: int) -> list[dict]:
    cursor = collection.aggregate(pipeline)
    if inspect.isawaitable(cursor):
        cursor = await cursor
    result = cursor.to_list(length=int(limit))
    if inspect.isawaitable(result):
        result = await result
    return list(result or [])


async def leaderboard(
    *,
    chat_id: int,
    period: str = "all",
    scope: str = "chat",
    limit: int = 10,
    game: str | None = None,
    length: int | None = None,
) -> list[dict]:
    """Aggregate points by player for a chat or across all chats."""
    if scope not in {"chat", "global"}:
        raise ValueError(f"unsupported leaderboard scope: {scope}")
    limit = max(1, min(50, int(limit)))
    match = {}
    if scope == "chat":
        match["chat_id"] = int(chat_id)
    if game is not None:
        match["game"] = str(game).strip().lower()
    if length is not None:
        match["length"] = int(length)
    cutoff = period_cutoff(period)
    if cutoff is not None:
        match["ts"] = {"$gte": cutoff}
    pipeline = [
        {"$match": match},
        {"$sort": {"ts": -1}},
        {
            "$group": {
                "_id": "$user_id",
                "name": {"$first": "$name"},
                "points": {"$sum": "$points"},
            }
        },
        {"$sort": {"points": -1, "name": 1}},
        {"$limit": limit},
    ]
    docs = await _aggregate(_collection(), pipeline, limit)
    return [
        {
            "user_id": int(doc["_id"]),
            "name": str(doc.get("name") or "Player"),
            "points": int(doc.get("points") or 0),
        }
        for doc in docs
    ]


async def user_score(
    *,
    chat_id: int,
    user_id: int,
    game: str | None = None,
    length: int | None = None,
) -> int:
    """Return one player's all-time arcade points, optionally by game/length."""
    match = {"chat_id": int(chat_id), "user_id": int(user_id)}
    if game is not None:
        match["game"] = str(game).strip().lower()
    if length is not None:
        match["length"] = int(length)
    pipeline = [
        {"$match": match},
        {"$group": {"_id": None, "points": {"$sum": "$points"}}},
        {"$limit": 1},
    ]
    docs = await _aggregate(_collection(), pipeline, 1)
    return int(docs[0].get("points") or 0) if docs else 0


async def user_stats(
    *,
    chat_id: int,
    user_id: int,
    game: str | None = None,
    length: int | None = None,
) -> dict:
    """Return all-time solve count, points, average, and best score for a user."""
    match = {"chat_id": int(chat_id), "user_id": int(user_id)}
    if game is not None:
        match["game"] = str(game).strip().lower()
    if length is not None:
        match["length"] = int(length)
    pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": None,
                "points": {"$sum": "$points"},
                "solves": {"$sum": 1},
                "average": {"$avg": "$points"},
                "best": {"$max": "$points"},
            }
        },
        {"$limit": 1},
    ]
    collection = _collection()
    await _ensure_indexes(collection)
    docs = await _aggregate(collection, pipeline, 1)
    if not docs:
        return {"points": 0, "solves": 0, "average": 0.0, "best": 0}
    doc = docs[0]
    return {
        "points": int(doc.get("points") or 0),
        "solves": int(doc.get("solves") or 0),
        "average": float(doc.get("average") or 0.0),
        "best": int(doc.get("best") or 0),
    }


async def wordseek_get_history(chat_id: int) -> list[str]:
    """Return the most recent target words used in a group."""
    collection = _collection(_HISTORY_COLLECTION)
    await _ensure_history_index(collection)
    document = await collection.find_one({"chat_id": int(chat_id)}, {"words": 1})
    return [str(word) for word in (document or {}).get("words", []) if isinstance(word, str)]


async def wordseek_add_history(chat_id: int, word: str) -> None:
    """Append a target while retaining only the last dozen words."""
    collection = _collection(_HISTORY_COLLECTION)
    await _ensure_history_index(collection)
    await collection.update_one(
        {"chat_id": int(chat_id)},
        {
            "$push": {"words": {"$each": [str(word)], "$slice": -12}},
            "$set": {"updated_at": time.time()},
        },
        upsert=True,
    )


async def _ensure_suggestion_indexes(collection) -> None:
    global _SUGGESTIONS_INDEX_READY
    if _SUGGESTIONS_INDEX_READY:
        return
    await collection.create_index(
        "word",
        unique=True,
        name="wordseek_suggestion_word",
    )
    await collection.create_index(
        [("status", 1), ("created_at", 1)],
        name="wordseek_suggestion_queue",
    )
    await collection.create_index(
        [("status", 1), ("length", 1), ("created_at", -1)],
        name="wordseek_approved_answers",
    )
    _SUGGESTIONS_INDEX_READY = True


def _normalize_suggestion(word: str) -> str:
    normalized = str(word or "").strip().casefold()
    if (
        len(normalized) not in {4, 5, 6}
        or not normalized.isascii()
        or not normalized.isalpha()
    ):
        raise ValueError("suggestion must be a 4–6 letter ASCII word")
    return normalized


async def submit_wordseek_suggestion(
    *,
    word: str,
    user_id: int,
    now: float | None = None,
) -> dict[str, str | bool]:
    """Store one unique pending word suggestion, retaining only its submitter ID."""
    normalized = _normalize_suggestion(word)
    user_id = int(user_id)
    if user_id <= 0:
        raise ValueError("submitter ID must be positive")
    collection = _collection(_SUGGESTIONS_COLLECTION)
    await _ensure_suggestion_indexes(collection)
    document = {
        "_id": normalized,
        "word": normalized,
        "length": len(normalized),
        "suggested_by": user_id,
        "status": "pending",
        "created_at": float(time.time() if now is None else now),
    }
    try:
        await collection.insert_one(document)
        return {"created": True, "status": "pending"}
    except Exception as exc:
        if type(exc).__name__ != "DuplicateKeyError" and getattr(exc, "code", None) != 11000:
            raise
        existing = await collection.find_one({"_id": normalized}, {"status": 1}) or {}
        return {"created": False, "status": str(existing.get("status") or "unknown")}


async def pending_wordseek_suggestions(limit: int = 10) -> list[dict]:
    """Return the oldest pending suggestions for the private owner review queue."""
    limit = max(1, min(25, int(limit)))
    collection = _collection(_SUGGESTIONS_COLLECTION)
    await _ensure_suggestion_indexes(collection)
    cursor = collection.find(
        {"status": "pending"},
        {"word": 1, "length": 1, "suggested_by": 1, "created_at": 1},
    ).sort("created_at", 1).limit(limit)
    result = cursor.to_list(length=limit)
    if inspect.isawaitable(result):
        result = await result
    return list(result or [])


async def review_wordseek_suggestion(
    *,
    word: str,
    status: str,
    reviewed_by: int,
    now: float | None = None,
) -> bool:
    """Atomically move a pending suggestion to approved or rejected."""
    normalized = _normalize_suggestion(word)
    status = str(status or "").strip().lower()
    if status not in {"approved", "rejected"}:
        raise ValueError("status must be approved or rejected")
    reviewed_by = int(reviewed_by)
    if reviewed_by <= 0:
        raise ValueError("reviewer ID must be positive")
    collection = _collection(_SUGGESTIONS_COLLECTION)
    await _ensure_suggestion_indexes(collection)
    result = await collection.update_one(
        {"_id": normalized, "status": "pending"},
        {
            "$set": {
                "status": status,
                "reviewed_by": reviewed_by,
                "reviewed_at": float(time.time() if now is None else now),
            }
        },
    )
    return bool(getattr(result, "modified_count", 0))


async def approved_wordseek_suggestions(length: int, limit: int = 500) -> list[str]:
    """Return approved candidate answers for one supported WordSeek length."""
    length = int(length)
    if length not in {4, 5, 6}:
        raise ValueError("WordSeek supports 4-, 5-, and 6-letter suggestions")
    limit = max(1, min(1000, int(limit)))
    collection = _collection(_SUGGESTIONS_COLLECTION)
    await _ensure_suggestion_indexes(collection)
    cursor = collection.find(
        {"status": "approved", "length": length},
        {"word": 1, "_id": 0},
    ).sort("created_at", -1).limit(limit)
    result = cursor.to_list(length=limit)
    if inspect.isawaitable(result):
        result = await result
    words = []
    for document in result or []:
        word = str(document.get("word") or "").casefold()
        if len(word) == length and word.isascii() and word.isalpha():
            words.append(word)
    return list(dict.fromkeys(words))

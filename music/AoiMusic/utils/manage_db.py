"""
Async MongoDB persistence layer for AoiMusic Group Management modules.
Uses the existing Motor client (`AoiMusic.core.mongo.mongodb`) with lightweight
in-memory caching for hot read paths (locks, settings, AFK, approved users).
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from cachetools import TTLCache

from AoiMusic.core.mongo import mongodb

# Collections (all namespaced under mgmt_* to stay cleanly isolated from music collections)
warns_col = mongodb.mgmt_warns
locks_col = mongodb.mgmt_locks
welcome_col = mongodb.mgmt_welcome
rules_col = mongodb.mgmt_rules
notes_col = mongodb.mgmt_notes
filters_col = mongodb.mgmt_filters
blacklist_col = mongodb.mgmt_blacklists
blsticker_col = mongodb.mgmt_blstickers
flood_col = mongodb.mgmt_antiflood
approve_col = mongodb.mgmt_approve
settings_col = mongodb.mgmt_settings
afk_col = mongodb.mgmt_afk
connect_col = mongodb.mgmt_connections
scheduled_deletions_col = mongodb.mgmt_scheduled_deletions

# Bounded hot-read caches. TTLs keep local writes responsive while allowing
# changes made by another bot process to become visible without a restart.
_SETTINGS_CACHE = TTLCache(maxsize=15_000, ttl=300.0)
_LOCKS_CACHE = TTLCache(maxsize=15_000, ttl=120.0)
_LOCK_EXCEPTIONS_CACHE = TTLCache(maxsize=15_000, ttl=120.0)
_AFK_CACHE = TTLCache(maxsize=50_000, ttl=300.0)
_APPROVED_CACHE = TTLCache(maxsize=15_000, ttl=300.0)
_FLOOD_CACHE = TTLCache(maxsize=15_000, ttl=60.0)


# ---------------------------------------------------------------------------
# Generic per-chat settings (biolink, antiedit, antieditdelay, Guardian settings,
# abuse, nsfw, mediadelete, msgdelete, autodemote, joinrequest, cleanblue, reports, logchannel,
# nightmode, lockdown, disabled_cmds, warn_limit, warn_mode, etc.)
# ---------------------------------------------------------------------------
async def get_chat_settings(chat_id: int) -> Dict[str, Any]:
    cached = _SETTINGS_CACHE.get(chat_id)
    if cached is not None:
        return cached
    doc = await settings_col.find_one({"chat_id": chat_id}) or {"chat_id": chat_id}
    _SETTINGS_CACHE[chat_id] = doc
    return doc


async def set_chat_setting(chat_id: int, key: str, value: Any) -> None:
    await settings_col.update_one(
        {"chat_id": chat_id},
        {"$set": {key: value}},
        upsert=True,
    )
    # Update only a complete cached document; do not seed a partial settings
    # dict that could mask unrelated keys on the next read.
    cached = _SETTINGS_CACHE.get(chat_id)
    if cached is not None:
        cached[key] = value


async def update_chat_settings(chat_id: int, updates: Dict[str, Any]) -> None:
    await settings_col.update_one(
        {"chat_id": chat_id},
        {"$set": updates},
        upsert=True,
    )
    cached = _SETTINGS_CACHE.get(chat_id)
    if cached is not None:
        cached.update(updates)


async def add_to_setting_set(chat_id: int, key: str, item: Any) -> None:
    await settings_col.update_one(
        {"chat_id": chat_id},
        {"$addToSet": {key: item}},
        upsert=True,
    )
    _SETTINGS_CACHE.pop(chat_id, None)


async def remove_from_setting_set(chat_id: int, key: str, item: Any) -> None:
    await settings_col.update_one(
        {"chat_id": chat_id},
        {"$pull": {key: item}},
    )
    _SETTINGS_CACHE.pop(chat_id, None)


# ---------------------------------------------------------------------------
# Warnings
# ---------------------------------------------------------------------------
async def add_warn(chat_id: int, user_id: int, reason: str = "") -> int:
    await warns_col.update_one(
        {"chat_id": chat_id, "user_id": user_id},
        {"$push": {"reasons": reason or "No reason provided"}, "$inc": {"count": 1}},
        upsert=True,
    )
    doc = await warns_col.find_one({"chat_id": chat_id, "user_id": user_id})
    return int(doc.get("count", 1)) if doc else 1


async def get_warns(chat_id: int, user_id: int) -> Dict[str, Any]:
    doc = await warns_col.find_one({"chat_id": chat_id, "user_id": user_id})
    if not doc:
        return {"count": 0, "reasons": []}
    return {"count": int(doc.get("count", 0)), "reasons": list(doc.get("reasons", []))}


async def remove_last_warn(chat_id: int, user_id: int) -> int:
    doc = await warns_col.find_one({"chat_id": chat_id, "user_id": user_id})
    if not doc or int(doc.get("count", 0)) <= 0:
        return 0
    new_count = max(0, int(doc.get("count", 0)) - 1)
    reasons = list(doc.get("reasons", []))
    if reasons:
        reasons.pop()
    if new_count == 0:
        await warns_col.delete_one({"chat_id": chat_id, "user_id": user_id})
    else:
        await warns_col.update_one(
            {"chat_id": chat_id, "user_id": user_id},
            {"$set": {"count": new_count, "reasons": reasons}},
        )
    return new_count


async def reset_warns(chat_id: int, user_id: int) -> None:
    await warns_col.delete_one({"chat_id": chat_id, "user_id": user_id})


# ---------------------------------------------------------------------------
# Locks
# ---------------------------------------------------------------------------
async def get_locks(chat_id: int) -> Dict[str, bool]:
    cached = _LOCKS_CACHE.get(chat_id)
    if cached is not None:
        return cached
    doc = await locks_col.find_one({"chat_id": chat_id})
    locks = dict(doc.get("locks", {})) if doc else {}
    _LOCKS_CACHE[chat_id] = locks
    return locks


async def set_lock(chat_id: int, lock_type: str, state: bool) -> None:
    await locks_col.update_one(
        {"chat_id": chat_id},
        {"$set": {f"locks.{lock_type}": state}},
        upsert=True,
    )
    cached = _LOCKS_CACHE.get(chat_id)
    if cached is not None:
        cached[lock_type] = state


async def get_lock_exceptions(chat_id: int) -> set[str]:
    """Return content types exempted while the catch-all ``all`` lock is on."""
    cached = _LOCK_EXCEPTIONS_CACHE.get(chat_id)
    if cached is not None:
        return cached
    doc = await locks_col.find_one({"chat_id": chat_id})
    exceptions = {str(value) for value in (doc or {}).get("unlocks", [])}
    _LOCK_EXCEPTIONS_CACHE[chat_id] = exceptions
    return exceptions


async def set_lock_exception(chat_id: int, lock_type: str, state: bool) -> None:
    """Add/remove a per-type exception for a chat's ``all`` lock."""
    operator = "$addToSet" if state else "$pull"
    await locks_col.update_one(
        {"chat_id": chat_id},
        {operator: {"unlocks": lock_type}},
        upsert=True,
    )
    cached = _LOCK_EXCEPTIONS_CACHE.get(chat_id)
    if cached is not None:
        if state:
            cached.add(lock_type)
        else:
            cached.discard(lock_type)


async def set_all_lock(chat_id: int, enabled: bool) -> None:
    """Atomically replace direct locks and exceptions with the all-lock state."""
    locks = {"all": True} if enabled else {}
    await locks_col.update_one(
        {"chat_id": chat_id},
        {"$set": {"locks": locks, "unlocks": []}},
        upsert=True,
    )
    _LOCKS_CACHE[chat_id] = locks
    _LOCK_EXCEPTIONS_CACHE[chat_id] = set()


async def clear_locks(chat_id: int) -> None:
    """Remove every direct lock and catch-all exception for this chat."""
    await set_all_lock(chat_id, False)


# ---------------------------------------------------------------------------
# Restart-recoverable message deletions
# ---------------------------------------------------------------------------
async def schedule_deletion_add(chat_id: int, message_id: int, delete_at: float) -> float:
    """Store the earliest deadline and return the effective persisted value."""
    chat_id, message_id = int(chat_id), int(message_id)
    record_id = f"{chat_id}:{message_id}"
    query = {"_id": record_id}
    update = {
        "$set": {"chat_id": chat_id, "message_id": message_id},
        "$min": {"delete_at": float(delete_at)},
    }
    try:
        await scheduled_deletions_col.update_one(query, update, upsert=True)
    except Exception as exc:
        # Two bot workers can race their first upsert for the same deterministic
        # _id. The winner creates the row; retry the atomic minimum update on it.
        if getattr(exc, "code", None) != 11000 and "E11000" not in str(exc):
            raise
        await scheduled_deletions_col.update_one(query, update, upsert=False)

    row = await scheduled_deletions_col.find_one(query)
    try:
        return float(row["delete_at"]) if row else float(delete_at)
    except (KeyError, TypeError, ValueError):
        return float(delete_at)


async def schedule_deletion_remove(
    chat_id: int,
    message_id: int,
    expected_delete_at: float | None = None,
) -> None:
    """Remove a row only if its deadline still belongs to the completing task."""
    chat_id, message_id = int(chat_id), int(message_id)
    query = {"_id": f"{chat_id}:{message_id}"}
    if expected_delete_at is not None:
        query["delete_at"] = float(expected_delete_at)
    await scheduled_deletions_col.delete_one(query)


async def schedule_deletion_list_pending() -> List[Dict[str, Any]]:
    cursor = scheduled_deletions_col.find({})
    return await cursor.to_list(length=None)


# ---------------------------------------------------------------------------
# Approved Users
# ---------------------------------------------------------------------------
async def get_approved_users(chat_id: int) -> set:
    cached = _APPROVED_CACHE.get(chat_id)
    if cached is not None:
        return cached
    doc = await approve_col.find_one({"chat_id": chat_id})
    users = set(doc.get("users", [])) if doc else set()
    _APPROVED_CACHE[chat_id] = users
    return users


async def is_approved(chat_id: int, user_id: int) -> bool:
    return user_id in await get_approved_users(chat_id)


async def approve_user(chat_id: int, user_id: int) -> None:
    await approve_col.update_one(
        {"chat_id": chat_id},
        {"$addToSet": {"users": user_id}},
        upsert=True,
    )
    cached = _APPROVED_CACHE.get(chat_id)
    if cached is not None:
        cached.add(user_id)


async def unapprove_user(chat_id: int, user_id: int) -> None:
    await approve_col.update_one(
        {"chat_id": chat_id},
        {"$pull": {"users": user_id}},
    )
    cached = _APPROVED_CACHE.get(chat_id)
    if cached is not None:
        cached.discard(user_id)


async def unapprove_all(chat_id: int) -> None:
    await approve_col.delete_one({"chat_id": chat_id})
    _APPROVED_CACHE[chat_id] = set()


# ---------------------------------------------------------------------------
# Welcome & Goodbye
# ---------------------------------------------------------------------------
async def get_welcome(chat_id: int) -> Dict[str, Any]:
    doc = await welcome_col.find_one({"chat_id": chat_id})
    return doc or {
        "chat_id": chat_id,
        "welcome_on": False,
        "goodbye_on": False,
        "welcome_text": None,
        "welcome_media": None,
        "goodbye_text": None,
        "goodbye_media": None,
        "clean_welcome": False,
        "clean_goodbye": False,
        "clean_service": False,
        "welcome_mute": False,
        "last_welcome_id": None,
        "last_goodbye_id": None,
    }


async def update_welcome(chat_id: int, updates: Dict[str, Any]) -> None:
    await welcome_col.update_one(
        {"chat_id": chat_id},
        {"$set": updates},
        upsert=True,
    )


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------
async def get_rules(chat_id: int) -> Optional[str]:
    doc = await rules_col.find_one({"chat_id": chat_id})
    return doc.get("rules") if doc else None


async def set_rules(chat_id: int, text: str) -> None:
    await rules_col.update_one(
        {"chat_id": chat_id},
        {"$set": {"rules": text}},
        upsert=True,
    )


async def clear_rules(chat_id: int) -> None:
    await rules_col.delete_one({"chat_id": chat_id})


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------
async def save_note(
    chat_id: int,
    name: str,
    text: str = "",
    file_id: Optional[str] = None,
    media_type: Optional[str] = None,
    text_html: Optional[str] = None,
    buttons: Optional[list] = None,
) -> None:
    key = name.lower().strip()
    await notes_col.update_one(
        {"chat_id": chat_id, "name": key},
        {"$set": {"text": text, "file_id": file_id, "media_type": media_type, "text_html": text_html, "buttons": buttons}},
        upsert=True,
    )


async def get_note(chat_id: int, name: str) -> Optional[Dict[str, Any]]:
    return await notes_col.find_one({"chat_id": chat_id, "name": name.lower().strip()})


async def delete_note(chat_id: int, name: str) -> bool:
    res = await notes_col.delete_one({"chat_id": chat_id, "name": name.lower().strip()})
    return res.deleted_count > 0


async def list_notes(chat_id: int) -> List[str]:
    cursor = notes_col.find({"chat_id": chat_id}, {"name": 1})
    return sorted([d["name"] async for d in cursor])


async def clear_all_notes(chat_id: int) -> int:
    res = await notes_col.delete_many({"chat_id": chat_id})
    return res.deleted_count


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------
async def save_filter(
    chat_id: int,
    keyword: str,
    text: str = "",
    file_id: Optional[str] = None,
    media_type: Optional[str] = None,
    text_html: Optional[str] = None,
    buttons: Optional[list] = None,
) -> None:
    key = keyword.lower().strip()
    await filters_col.update_one(
        {"chat_id": chat_id, "keyword": key},
        {"$set": {"text": text, "file_id": file_id, "media_type": media_type, "text_html": text_html, "buttons": buttons}},
        upsert=True,
    )


async def get_all_filters(chat_id: int) -> List[Dict[str, Any]]:
    cursor = filters_col.find({"chat_id": chat_id})
    return [d async for d in cursor]


async def delete_filter(chat_id: int, keyword: str) -> bool:
    res = await filters_col.delete_one({"chat_id": chat_id, "keyword": keyword.lower().strip()})
    return res.deleted_count > 0


async def clear_all_filters(chat_id: int) -> int:
    res = await filters_col.delete_many({"chat_id": chat_id})
    return res.deleted_count


# ---------------------------------------------------------------------------
# Blacklists (Words & Stickers)
# ---------------------------------------------------------------------------
async def get_blacklists(chat_id: int) -> Dict[str, Any]:
    doc = await blacklist_col.find_one({"chat_id": chat_id})
    return doc or {"chat_id": chat_id, "words": [], "mode": "delete"}


async def add_blacklist_words(chat_id: int, words: List[str]) -> None:
    cleaned = [w.lower().strip() for w in words if w.strip()]
    if not cleaned:
        return
    await blacklist_col.update_one(
        {"chat_id": chat_id},
        {"$addToSet": {"words": {"$each": cleaned}}, "$setOnInsert": {"mode": "delete"}},
        upsert=True,
    )


async def remove_blacklist_words(chat_id: int, words: List[str]) -> None:
    cleaned = [w.lower().strip() for w in words if w.strip()]
    if not cleaned:
        return
    await blacklist_col.update_one(
        {"chat_id": chat_id},
        {"$pull": {"words": {"$in": cleaned}}},
    )


async def set_blacklist_mode(chat_id: int, mode: str) -> None:
    await blacklist_col.update_one(
        {"chat_id": chat_id},
        {"$set": {"mode": mode}},
        upsert=True,
    )


async def get_blstickers(chat_id: int) -> Dict[str, Any]:
    doc = await blsticker_col.find_one({"chat_id": chat_id})
    return doc or {"chat_id": chat_id, "sets": [], "mode": "delete"}


async def add_blsticker(chat_id: int, set_name: str) -> None:
    await blsticker_col.update_one(
        {"chat_id": chat_id},
        {"$addToSet": {"sets": set_name.lower()}, "$setOnInsert": {"mode": "delete"}},
        upsert=True,
    )


async def remove_blsticker(chat_id: int, set_name: str) -> None:
    await blsticker_col.update_one(
        {"chat_id": chat_id},
        {"$pull": {"sets": set_name.lower()}},
    )


async def set_blsticker_mode(chat_id: int, mode: str) -> None:
    await blsticker_col.update_one(
        {"chat_id": chat_id},
        {"$set": {"mode": mode}},
        upsert=True,
    )


# ---------------------------------------------------------------------------
# Anti-Flood
# ---------------------------------------------------------------------------
_FLOOD_DEFAULTS = {
    "limit": 0,
    "timer_count": 0,
    "timer_secs": 0,
    "mode": "mute",
    "mode_secs": 0,
    "clear": False,
}


async def get_flood_config(chat_id: int) -> Dict[str, Any]:
    cached = _FLOOD_CACHE.get(chat_id)
    if cached is not None:
        return dict(cached)
    doc = await flood_col.find_one({"chat_id": chat_id}) or {}
    config = {"chat_id": chat_id, **_FLOOD_DEFAULTS, **doc}
    _FLOOD_CACHE[chat_id] = config
    return dict(config)


async def set_flood_config(chat_id: int, **updates: Any) -> None:
    unknown = set(updates) - set(_FLOOD_DEFAULTS)
    if unknown:
        raise ValueError(f"unsupported flood settings: {', '.join(sorted(unknown))}")
    if not updates:
        return
    update = {"$set": updates}
    # Avoid overlapping Mongo update paths when the caller sets mode itself.
    if "mode" not in updates:
        update["$setOnInsert"] = {"mode": "mute"}
    await flood_col.update_one({"chat_id": chat_id}, update, upsert=True)
    cached = _FLOOD_CACHE.get(chat_id)
    if cached is not None:
        cached.update(updates)


async def set_flood_limit(chat_id: int, limit: int) -> None:
    await set_flood_config(chat_id, limit=max(0, int(limit)))


async def set_flood_timer(chat_id: int, count: int, seconds: int) -> None:
    count = int(count)
    seconds = int(seconds)
    if not ((count == 0 and seconds == 0) or (2 <= count <= 50 and 2 <= seconds <= 60)):
        raise ValueError("timed flood must be disabled or use 2–50 messages in 2–60 seconds")
    await set_flood_config(chat_id, timer_count=count, timer_secs=seconds)


async def set_flood_mode(chat_id: int, mode: str, mode_secs: int = 0) -> None:
    mode = str(mode or "").strip().lower()
    modes = {"mute", "kick", "ban", "tban", "tmute", "delete"}
    if mode not in modes:
        raise ValueError(f"flood mode must be one of: {', '.join(sorted(modes))}")
    mode_secs = int(mode_secs or 0)
    if mode in {"tban", "tmute"}:
        if not 35 <= mode_secs <= 366 * 24 * 60 * 60:
            raise ValueError("temporary flood punishment must last 35 seconds to 366 days")
    else:
        mode_secs = 0
    await set_flood_config(chat_id, mode=mode, mode_secs=mode_secs)


async def set_flood_clear(chat_id: int, enabled: bool) -> None:
    """Configure whether the burst of messages that triggered a flood is removed."""
    await set_flood_config(chat_id, clear=bool(enabled))


# ---------------------------------------------------------------------------
# AFK (Global per user)
# ---------------------------------------------------------------------------
async def set_afk(user_id: int, reason: str = "") -> None:
    data = {"user_id": user_id, "reason": reason.strip(), "since": int(time.time())}
    await afk_col.update_one({"user_id": user_id}, {"$set": data}, upsert=True)
    _AFK_CACHE[user_id] = data


async def get_afk(user_id: int) -> Optional[Dict[str, Any]]:
    if user_id in _AFK_CACHE:
        return _AFK_CACHE[user_id]
    doc = await afk_col.find_one({"user_id": user_id})
    _AFK_CACHE[user_id] = doc
    return doc


async def clear_afk(user_id: int) -> Optional[Dict[str, Any]]:
    old = await get_afk(user_id)
    if old:
        await afk_col.delete_one({"user_id": user_id})
    _AFK_CACHE[user_id] = None
    return old


# ---------------------------------------------------------------------------
# Remote Group Connection
# ---------------------------------------------------------------------------
async def set_connection(user_id: int, chat_id: int) -> None:
    await connect_col.update_one(
        {"user_id": user_id},
        {"$set": {"chat_id": chat_id}},
        upsert=True,
    )


async def get_connection(user_id: int) -> Optional[int]:
    doc = await connect_col.find_one({"user_id": user_id})
    return int(doc["chat_id"]) if doc and doc.get("chat_id") else None


async def clear_connection(user_id: int) -> None:
    await connect_col.delete_one({"user_id": user_id})

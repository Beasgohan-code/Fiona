"""Restart-safe, idempotent character swaps.

An accepted offer is recorded as a durable settlement plan before either
collection is changed. Each user's character-array compare-and-set and trade
marker are one Mongo update. If the process stops between the two writes, the
plan remains in ``trade_operations`` and the recovery worker safely finishes
it (or rolls back a definite recipient conflict). Gift history is deliberately
not written; only completed trades enter the private 10-item history.
"""

from __future__ import annotations

import asyncio
import html
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup
from pyrogram.enums import ParseMode

from aoiwaifu import user_collection, ZYRO, db
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.aoi_lang import get_effective_lang, t, tr
from aoiwaifu.unit.rich_ui import (
    reply_panel,
    edit_panel,
    premium_button,
    premium_text,
    rich_card,
    reply_notice,
    user_mention,
)

logger = logging.getLogger(__name__)
trade_operations = db["trade_operations"]
trade_log = db["trade_log"]
pending_trades: dict[str, dict] = {}
# Kept as a list for compatibility with the moderation/trade UI helpers.
lock: list[int] = []
_processing_trades: set[str] = set()
_participant_locks: dict[int, asyncio.Lock] = {}
_trade_locks: dict[str, asyncio.Lock] = {}
_indexes_ready = False
_TERMINAL_STATUSES = {"complete", "cancelled", "declined", "expired", "failed"}
_PLAN_FIELDS = (
    "sender_before",
    "sender_after",
    "receiver_before",
    "receiver_after",
    "offered_character",
    "requested_character",
    "settlement_started_at",
    "participants",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _take_copy(characters, char_id):
    for i, char in enumerate(characters, start=0):
        if isinstance(char, dict) and str(char.get("id")) == str(char_id):
            return char, characters[:i] + characters[i + 1 :]
    return None, characters


def _participant_lock(user_id: int) -> asyncio.Lock:
    return _participant_locks.setdefault(int(user_id), asyncio.Lock())


def _trade_lock(trade_id: str) -> asyncio.Lock:
    return _trade_locks.setdefault(str(trade_id), asyncio.Lock())


@asynccontextmanager
async def _lock_participants(*user_ids: int):
    locks = [_participant_lock(uid) for uid in sorted(set(map(int, user_ids)))]
    for user_lock in locks:
        await user_lock.acquire()
    try:
        yield
    finally:
        for user_lock in reversed(locks):
            user_lock.release()


async def _ensure_indexes() -> bool:
    """Ensure settlement indexes; return False when new offers cannot be made safely."""
    global _indexes_ready
    if _indexes_ready:
        return True
    try:
        await trade_operations.create_index([("status", 1), ("expires_at", 1)])
        await trade_operations.create_index([("sender_id", 1), ("status", 1)])
        await trade_operations.create_index([("receiver_id", 1), ("status", 1)])
        # Backfill every active legacy offer before building the unique
        # multikey index. A limited backfill could leave older overlapping
        # offers outside the index and let a new conflicting trade through.
        legacy = await trade_operations.find(
            {"status": {"$in": ["pending", "settling"]}, "participants": {"$exists": False}}
        ).to_list(length=None)
        for operation in legacy:
            await trade_operations.update_one(
                {"_id": operation["_id"], "status": {"$in": ["pending", "settling"]}},
                {"$set": {"participants": [int(operation["sender_id"]), int(operation["receiver_id"])]}},
            )
        # A unique multikey index on both participants blocks overlapping
        # pending/settling trades even when two bot workers race.
        await trade_operations.create_index(
            "participants",
            unique=True,
            partialFilterExpression={"status": {"$in": ["pending", "settling"]}},
            name="active_trade_participants",
        )
        await trade_operations.create_index("purge_at", expireAfterSeconds=0)
        await trade_log.create_index([("sender_id", 1), ("ts", -1)])
        await trade_log.create_index([("receiver_id", 1), ("ts", -1)])
    except Exception as exc:
        _indexes_ready = False
        logger.warning(
            "Trade index creation was incomplete (%s); new offers are disabled until it succeeds.",
            type(exc).__name__,
        )
        return False
    _indexes_ready = True
    return True


def _terminal_updates(status: str, reason: str | None = None) -> dict:
    fields = {
        "status": status,
        "completed_at": _utcnow(),
        "purge_at": _utcnow() + timedelta(days=30),
    }
    if reason:
        fields["reason"] = str(reason)[:120]
    unset = {field: "" for field in _PLAN_FIELDS}
    return {"$set": fields, "$unset": unset}


async def _finish_terminal(trade_id: str, status: str, reason: str | None = None) -> None:
    op = await trade_operations.find_one({"_id": str(trade_id)}, {"sender_id": 1, "receiver_id": 1})
    try:
        await trade_operations.update_one(
            {"_id": str(trade_id), "status": {"$in": ["pending", "settling"]}},
            _terminal_updates(status, reason),
        )
        if op:
            await _clear_trade_markers(trade_id, int(op["sender_id"]), int(op["receiver_id"]))
    finally:
        _release_local_trade(str(trade_id), op)


async def _clear_trade_markers(trade_id: str, sender_id: int, receiver_id: int) -> None:
    await user_collection.update_many(
        {"id": {"$in": [int(sender_id), int(receiver_id)]}},
        {"$pull": {"_trade_pending_ops": str(trade_id)}},
    )


def _release_local_trade(trade_id: str, operation: dict | None) -> None:
    pending_trades.pop(str(trade_id), None)
    _processing_trades.discard(str(trade_id))
    if operation:
        for uid in (operation.get("sender_id"), operation.get("receiver_id")):
            if uid is not None:
                try:
                    lock.remove(int(uid))
                except ValueError:
                    pass


def _chars(user: dict) -> list:
    characters = user.get("characters") or []
    if not isinstance(characters, list):
        raise ValueError("invalid character data")
    return list(characters)


def _snapshot_filter(user: dict, characters: list) -> dict:
    if "characters" in user:
        return {"characters": characters}
    return {"characters": {"$exists": False}}


async def _apply_snapshot(user_id: int, before: list, after: list, trade_id: str) -> str:
    """Return applied/already/conflict for one atomic document replacement."""
    user = await user_collection.find_one(
        {"id": int(user_id)}, {"characters": 1, "_trade_pending_ops": 1}
    )
    if not user:
        return "conflict"
    if trade_id in (user.get("_trade_pending_ops") or []):
        return "already"
    if _chars(user) != before:
        return "conflict"
    result = await user_collection.update_one(
        {"_id": user["_id"], **_snapshot_filter(user, before), "_trade_pending_ops": {"$ne": trade_id}},
        {
            "$set": {"characters": after},
            "$addToSet": {"_trade_pending_ops": trade_id},
        },
    )
    if result.matched_count:
        return "applied"
    current = await user_collection.find_one(
        {"_id": user["_id"]}, {"characters": 1, "_trade_pending_ops": 1}
    )
    if current and trade_id in (current.get("_trade_pending_ops") or []):
        return "already"
    return "conflict"


async def _rollback_snapshot(user_id: int, before: list, after: list, trade_id: str) -> bool:
    """Undo our sender-side replacement only if its exact post-image is intact."""
    user = await user_collection.find_one(
        {"id": int(user_id)}, {"characters": 1, "_trade_pending_ops": 1}
    )
    if not user:
        return False
    if trade_id not in (user.get("_trade_pending_ops") or []):
        return _chars(user) == before
    if _chars(user) != after:
        return False
    result = await user_collection.update_one(
        {
            "_id": user["_id"],
            **_snapshot_filter(user, after),
            "_trade_pending_ops": trade_id,
        },
        {
            "$set": {"characters": before},
            "$pull": {"_trade_pending_ops": trade_id},
        },
    )
    return bool(result.matched_count)


async def _record_trade(trade_id: str, sender_id: int, receiver_id: int, offered: dict, requested: dict) -> None:
    # Trade history only. Gifts are intentionally never recorded.
    await trade_log.update_one(
        {"_id": str(trade_id)},
        {
            "$setOnInsert": {
                "sender_id": int(sender_id),
                "receiver_id": int(receiver_id),
                "sender_char_id": str(offered.get("id")),
                "receiver_char_id": str(requested.get("id")),
                "sender_char_name": str(offered.get("name") or "Unknown")[:80],
                "receiver_char_name": str(requested.get("name") or "Unknown")[:80],
                "ts": _utcnow(),
            }
        },
        upsert=True,
    )


async def _settle_trade(trade_id: str) -> dict:
    """Idempotently settle a persisted offer, completing or safely rolling it back."""
    trade_id = str(trade_id)
    async with _trade_lock(trade_id):
        await _ensure_indexes()
        operation = await trade_operations.find_one({"_id": trade_id})
        if not operation:
            return {"status": "missing", "reason": "offer_missing"}
        status = operation.get("status")
        if status == "complete":
            try:
                await _clear_trade_markers(trade_id, int(operation["sender_id"]), int(operation["receiver_id"]))
            finally:
                _release_local_trade(trade_id, operation)
            return {"status": "complete"}
        if status in _TERMINAL_STATUSES:
            _release_local_trade(trade_id, operation)
            return {"status": status, "reason": operation.get("reason")}
        if status == "pending":
            expires_at = _as_utc(operation.get("expires_at"))
            if expires_at and expires_at <= _utcnow():
                await _finish_terminal(trade_id, "expired", "offer_expired")
                return {"status": "expired"}
            if await is_user_blocklisted(int(operation["sender_id"])) or await is_user_blocklisted(int(operation["receiver_id"])):
                await _finish_terminal(trade_id, "cancelled", "participant_blocklisted")
                return {"status": "cancelled", "reason": "participant_blocklisted"}

            sender = await user_collection.find_one({"id": int(operation["sender_id"])})
            receiver = await user_collection.find_one({"id": int(operation["receiver_id"])})
            if not sender or not receiver:
                await _finish_terminal(trade_id, "failed", "participant_missing")
                return {"status": "failed", "reason": "participant_missing"}
            sender_before = _chars(sender)
            receiver_before = _chars(receiver)
            offered, sender_remaining = _take_copy(sender_before, operation.get("sender_char_id"))
            requested, receiver_remaining = _take_copy(receiver_before, operation.get("receiver_char_id"))
            if offered is None or requested is None:
                await _finish_terminal(trade_id, "failed", "character_unavailable")
                return {"status": "failed", "reason": "character_unavailable"}
            plan = {
                "status": "settling",
                "settlement_started_at": _utcnow(),
                "sender_before": sender_before,
                "sender_after": sender_remaining + [requested],
                "receiver_before": receiver_before,
                "receiver_after": receiver_remaining + [offered],
                "offered_character": offered,
                "requested_character": requested,
            }
            saved = await trade_operations.update_one(
                {"_id": trade_id, "status": "pending", "expires_at": {"$gt": _utcnow()}},
                {"$set": plan},
            )
            if not saved.matched_count:
                operation = await trade_operations.find_one({"_id": trade_id}) or {}
                if operation.get("status") != "settling":
                    return {"status": operation.get("status", "missing"), "reason": operation.get("reason")}
            else:
                operation.update(plan)
        elif status != "settling":
            return {"status": status or "missing", "reason": operation.get("reason")}

        # Re-read to ensure the plan is durable and complete before mutation.
        operation = await trade_operations.find_one({"_id": trade_id}) or operation
        required = (*_PLAN_FIELDS[:6],)
        if any(field not in operation for field in required):
            logger.error("Trade %s has an incomplete durable settlement plan.", trade_id)
            return {"status": "settling", "reason": "plan_incomplete"}
        sender_id = int(operation["sender_id"])
        receiver_id = int(operation["receiver_id"])
        sender_before = operation["sender_before"]
        sender_after = operation["sender_after"]
        receiver_before = operation["receiver_before"]
        receiver_after = operation["receiver_after"]

        sender_result = await _apply_snapshot(sender_id, sender_before, sender_after, trade_id)
        if sender_result == "conflict":
            await _finish_terminal(trade_id, "failed", "sender_collection_changed")
            return {"status": "failed", "reason": "sender_collection_changed"}

        receiver_result = await _apply_snapshot(receiver_id, receiver_before, receiver_after, trade_id)
        if receiver_result == "conflict":
            if await _rollback_snapshot(sender_id, sender_before, sender_after, trade_id):
                await _finish_terminal(trade_id, "failed", "receiver_collection_changed")
                return {"status": "failed", "reason": "receiver_collection_changed"}
            logger.error("Trade %s is partially settled and requires safe recovery.", trade_id)
            return {"status": "settling", "reason": "partial_swap_recovery"}

        await _record_trade(
            trade_id,
            sender_id,
            receiver_id,
            operation["offered_character"],
            operation["requested_character"],
        )
        await trade_operations.update_one(
            {"_id": trade_id, "status": "settling"},
            _terminal_updates("complete"),
        )
        try:
            await _clear_trade_markers(trade_id, sender_id, receiver_id)
        finally:
            _release_local_trade(trade_id, operation)
        return {"status": "complete"}


async def auto_cancel_trade(trade_id, sender_id, receiver_id):
    await asyncio.sleep(600)
    now = _utcnow()
    result = await trade_operations.update_one(
        {"_id": str(trade_id), "status": "pending", "expires_at": {"$lte": now}},
        _terminal_updates("expired", "offer_expired"),
    )
    if result.matched_count:
        operation = {"sender_id": int(sender_id), "receiver_id": int(receiver_id)}
        _release_local_trade(str(trade_id), operation)
        logger.info("Trade %s expired.", trade_id)


async def recover_trade_operations(limit: int = 200) -> dict[str, int]:
    """Recover interrupted swaps and expire stale offers after a restart."""
    await _ensure_indexes()
    now = _utcnow()
    await trade_operations.update_many(
        {"status": "pending", "expires_at": {"$lte": now}},
        _terminal_updates("expired", "offer_expired"),
    )
    cursor = trade_operations.find({"status": "settling"}).limit(max(1, int(limit)))
    operations = await cursor.to_list(length=max(1, int(limit)))
    complete = 0
    pending = 0
    for operation in operations:
        try:
            result = await _settle_trade(str(operation["_id"]))
        except Exception as exc:
            logger.warning("Trade recovery %s remains pending (%s).", operation.get("_id"), type(exc).__name__)
            pending += 1
            continue
        if result.get("status") == "complete":
            complete += 1
        elif result.get("status") == "settling":
            pending += 1
    return {"completed": complete, "pending": pending}


async def _open_trade_for_user(user_id: int) -> dict | None:
    now = _utcnow()
    await trade_operations.update_many(
        {"status": "pending", "expires_at": {"$lte": now}},
        _terminal_updates("expired", "offer_expired"),
    )
    return await trade_operations.find_one(
        {
            "status": {"$in": ["pending", "settling"]},
            "$or": [{"sender_id": int(user_id)}, {"receiver_id": int(user_id)}],
        }
    )


@ZYRO.on_message(filters.command("trade"))
async def trade(client, message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    sender_id = int(message.from_user.id)
    if await is_user_blocklisted(sender_id):
        return await reply_notice(message, tr("🚫 Blocklisted users cannot trade characters.", lang))
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return await reply_notice(message, tr("Reply to a user's message to offer a character trade.", lang), parse_mode=ParseMode.HTML)
    receiver_user = message.reply_to_message.from_user
    receiver_id = int(receiver_user.id)
    if await is_user_blocklisted(receiver_id):
        return await reply_notice(message, tr("🚫 This user is blocklisted and cannot trade characters.", lang))
    if sender_id == receiver_id:
        return await reply_notice(message, tr("You can't trade a character with yourself!", lang), parse_mode=ParseMode.HTML)
    if len(message.command or []) != 3:
        return await reply_notice(message, tr("Usage: reply with /trade <my_char_id> <their_char_id>.", lang), parse_mode=ParseMode.HTML)

    sender_char_id, receiver_char_id = (message.command[1], message.command[2])
    async with _lock_participants(sender_id, receiver_id):
        existing_sender = await _open_trade_for_user(sender_id)
        existing_receiver = await _open_trade_for_user(receiver_id)
        if existing_sender:
            return await reply_notice(message, tr("You already have a trade in progress. Finish or cancel it before starting another.", lang))
        if existing_receiver:
            safe_name = html.escape(receiver_user.first_name or "Collector")
            return await reply_notice(message, tr(f"{safe_name} already has a trade in progress. Please wait.", lang))

        sender = await user_collection.find_one({"id": sender_id})
        receiver = await user_collection.find_one({"id": receiver_id})
        if not sender or not receiver:
            return await reply_notice(message, tr("One of the users is not found in the database!", lang), parse_mode=ParseMode.HTML)
        try:
            sender_characters = _chars(sender)
            receiver_characters = _chars(receiver)
        except ValueError:
            return await reply_notice(message, tr("⚠️ One user's character collection data is invalid. Please contact support.", lang), parse_mode=ParseMode.HTML)
        sender_char, _ = _take_copy(sender_characters, sender_char_id)
        receiver_char, _ = _take_copy(receiver_characters, receiver_char_id)
        if not sender_char:
            return await reply_notice(message, tr(f"You don't have the character with ID <b>{html.escape(str(sender_char_id))}</b> in your collection!", lang), parse_mode=ParseMode.HTML)
        if not receiver_char:
            other = user_mention(receiver_user)
            return await reply_notice(message, tr(f"{other} doesn't have the character with ID <b>{html.escape(str(receiver_char_id))}</b> in their collection!", lang), parse_mode=ParseMode.HTML)

        if not await _ensure_indexes():
            return await reply_notice(
                message,
                tr("Character trades are temporarily unavailable while secure storage is being prepared. Please try again later.", lang),
            )
        trade_id = str(uuid.uuid4())
        now = _utcnow()
        operation = {
            "_id": trade_id,
            "status": "pending",
            "sender_id": sender_id,
            "participants": [sender_id, receiver_id],
            "sender_first_name": str(message.from_user.first_name or "Collector")[:80],
            "sender_char_id": str(sender_char_id),
            "receiver_id": receiver_id,
            "receiver_first_name": str(receiver_user.first_name or "Collector")[:80],
            "receiver_char_id": str(receiver_char_id),
            "receiver_username": str(receiver_user.username or "")[:80],
            "created_at": now,
            "expires_at": now + timedelta(minutes=10),
            "message_chat_id": int(message.chat.id),
        }
        try:
            await trade_operations.insert_one(operation)
        except Exception as exc:
            if type(exc).__name__ in {"DuplicateKeyError", "BulkWriteError"}:
                return await reply_notice(
                    message,
                    tr("You or the other collector already has a trade in progress. Finish or cancel it before starting another.", lang),
                )
            raise
        lock.extend((sender_id, receiver_id))
        pending_trades[trade_id] = operation

        keyboard = InlineKeyboardMarkup(
            [[
                premium_button("Accept trade", emoji="CHECK_CIRCLE", style="SUCCESS", callback_data=f"confirm_trade_{trade_id}"),
                premium_button("Decline", emoji="CLOSE", style="DANGER", callback_data=f"cancel_trade_{trade_id}"),
            ]]
        )
        receiver_mention = user_mention(receiver_user)
        sender_mention = user_mention(message.from_user)
        trade_body = (
            f"{receiver_mention}, review this swap before confirming.\n"
            f"You receive character <code>{html.escape(str(receiver_char_id))}</code>; "
            f"{sender_mention} offers <code>{html.escape(str(sender_char_id))}</code>.\n"
            "Only the recipient can accept. This offer expires in 10 minutes."
        )
        try:
            trade_message = await reply_panel(
                message,
                premium_text(rich_card("Character trade offer", tr(trade_body, lang), "🔁")),
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
        except Exception:
            await _finish_terminal(trade_id, "cancelled", "offer_message_failed")
            raise
        if trade_message is None or not getattr(trade_message, "id", None):
            await _finish_terminal(trade_id, "cancelled", "offer_message_failed")
            return
        operation["message_id"] = int(trade_message.id)
        pending_trades[trade_id] = operation
        await trade_operations.update_one(
            {"_id": trade_id, "status": "pending"},
            {"$set": {"message_id": int(trade_message.id)}},
        )
        asyncio.create_task(auto_cancel_trade(trade_id, sender_id, receiver_id))


@ZYRO.on_callback_query(
    filters.create(
        lambda _, __, query: isinstance(getattr(query, "data", None), str)
        and query.data.startswith(("confirm_trade_", "cancel_trade_"))
    )
)
async def on_trade_callback(client, callback_query):
    lang = await get_effective_lang(callback_query)
    user = getattr(callback_query, "from_user", None)
    if user is None:
        return await callback_query.answer(tr("This trade button is no longer available.", lang), show_alert=True)
    user_id = int(user.id)
    data = str(callback_query.data)
    is_confirm = data.startswith("confirm_trade_")
    trade_id = data.split("_", 2)[-1]
    operation = pending_trades.get(trade_id)
    if operation is None:
        operation = await trade_operations.find_one({"_id": trade_id})
    if not operation:
        return await callback_query.answer(tr("This trade is no longer available.", lang), show_alert=True)
    pending_trades.setdefault(trade_id, operation)
    status = operation.get("status")

    if is_confirm:
        if user_id != int(operation["receiver_id"]):
            return await callback_query.answer(tr("Only the trade recipient can confirm this trade!", lang), show_alert=True)
        if status in _TERMINAL_STATUSES:
            note = "This trade has already been processed." if status != "expired" else "This trade offer has expired."
            return await callback_query.answer(tr(note, lang), show_alert=True)
        if trade_id in _processing_trades:
            return await callback_query.answer(tr("This trade is already being securely processed.", lang), show_alert=True)
        _processing_trades.add(trade_id)
        try:
            outcome = await _settle_trade(trade_id)
        except Exception as exc:
            logger.exception("Could not confirm completion of trade %s (%s).", trade_id, type(exc).__name__)
            _processing_trades.discard(trade_id)
            return await callback_query.answer(
                tr("Trade settlement is safely recorded and will be retried. Please do not start another trade yet.", lang),
                show_alert=True,
            )
        status = outcome.get("status")
        if status == "complete":
            await callback_query.answer(tr("Trade complete.", lang))
            success = (
                f"<b>Trade complete</b>\n"
                f"<a href='tg://user?id={operation['sender_id']}'>{html.escape(str(operation.get('sender_first_name') or 'Collector'))}</a> and "
                f"<a href='tg://user?id={operation['receiver_id']}'>{html.escape(str(operation.get('receiver_first_name') or 'Collector'))}</a> swapped characters."
            )
            await edit_panel(callback_query.message, tr(success, lang), reply_markup=None)
            return
        if status in _TERMINAL_STATUSES:
            _release_local_trade(trade_id, operation)
            note = "A character or collection changed. No trade was made; please offer a new trade." if status == "failed" else "This trade could not be completed."
            await callback_query.answer(tr(note, lang), show_alert=True)
            if callback_query.message:
                await edit_panel(callback_query.message, rich_card("Trade closed", tr(note, lang), "❌"), reply_markup=None)
            return
        _processing_trades.discard(trade_id)
        return await callback_query.answer(
            tr("Trade settlement is still in progress and will be retried safely. Please wait before trading again.", lang),
            show_alert=True,
        )

    # Declines are limited to the two participants and only apply before
    # settlement starts; a partial swap can never be cancelled by a button.
    if user_id not in {int(operation["sender_id"]), int(operation["receiver_id"])}:
        return await callback_query.answer(tr("This is not your trade!", lang), show_alert=True)
    if status != "pending":
        return await callback_query.answer(tr("This trade can no longer be cancelled.", lang), show_alert=True)
    changed = await trade_operations.update_one(
        {"_id": trade_id, "status": "pending"},
        _terminal_updates("declined", "participant_declined"),
    )
    if not changed.matched_count:
        return await callback_query.answer(tr("This trade is already being processed.", lang), show_alert=True)
    _release_local_trade(trade_id, operation)
    await callback_query.answer(tr("Trade cancelled.", lang))
    await edit_panel(callback_query.message, rich_card("Trade cancelled", "This offer has been closed.", "❌"), reply_markup=None)

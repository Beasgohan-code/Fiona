"""Sudo-managed global message deletion, with owner-confirmed bulk removal."""
from __future__ import annotations

import logging
import secrets
from cachetools import TTLCache
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

import config
from AoiMusic import app
from AoiMusic.core.mongo import mongodb
from AoiMusic.misc import SUDOERS
from AoiMusic.utils.manage_helpers import mgmt_reply
from fiona_shared.replies import fetch_replied_message

log = logging.getLogger(__name__)
_collection = mongodb.global_mutes
_cache = TTLCache(maxsize=16384, ttl=10)
_confirmations = TTLCache(maxsize=256, ttl=120)


def _is_owner(user_id):
    return user_id is not None and user_id in config.OWNER_ID


def _protected(user_id):
    return user_id is None or int(user_id) <= 0 or _is_owner(user_id) or user_id in SUDOERS or user_id == getattr(app, "id", None)


async def _resolve_target(client, message):
    reply = await fetch_replied_message(client, message)
    if reply is not None:
        return getattr(reply, "from_user", None)
    command = getattr(message, "command", None) or []
    if len(command) != 2:
        return None
    target = command[1]
    if target.isdecimal():
        target = int(target)
    try:
        return await client.get_users(target)
    except Exception:
        return None


async def _muted(user_id):
    cached = _cache.get(user_id)
    if cached is not None:
        return cached
    value = bool(await _collection.find_one({"_id": user_id}, {"_id": 1}))
    _cache[user_id] = value
    return value


@app.on_message(filters.command(["gmute", "ungmute"]) & SUDOERS)
async def global_mute_command(client, message: Message):
    target = await _resolve_target(client, message)
    user_id = getattr(target, "id", None)
    if not user_id:
        return await mgmt_reply(message, "<b>Global mute</b> · Reply to a user or supply an ID or username.")
    if _protected(user_id):
        return await mgmt_reply(message, "<b>Global mute</b> · The bot, owners and sudo users are protected.")
    cmd = message.command[0].casefold()
    try:
        if cmd == "gmute":
            await _collection.update_one({"_id": user_id}, {"$set": {"by": message.from_user.id}}, upsert=True)
            _cache[user_id] = True
            return await mgmt_reply(message, f"<b>Global mute enabled</b> · <code>{user_id}</code>\nMessages will be deleted where the bot has permission.")
        result = await _collection.delete_one({"_id": user_id})
        _cache.pop(user_id, None)
        state = "removed" if result.deleted_count else "not found"
        return await mgmt_reply(message, f"<b>Global mute {state}</b> · <code>{user_id}</code>")
    except Exception as exc:
        log.warning("Global mute update failed (%s)", type(exc).__name__)
        return await mgmt_reply(message, "<b>Global mute</b> · Storage is unavailable; no successful change can be confirmed.")


@app.on_message(filters.command(["gmuted"]) & SUDOERS)
async def list_global_mutes(client, message: Message):
    try:
        ids = [str(doc["_id"]) async for doc in _collection.find({}, {"_id": 1}).limit(100)]
        count = await _collection.count_documents({})
    except Exception as exc:
        log.warning("Global mute list failed (%s)", type(exc).__name__)
        return await mgmt_reply(message, "<b>Global mute</b> · Storage is unavailable.")
    body = "\n".join(f"• <code>{int(uid)}</code>" for uid in ids) or "No users are globally muted."
    suffix = "\n<i>Showing the first 100.</i>" if count > len(ids) else ""
    await mgmt_reply(message, f"<b>Global mutes · {count}</b>\n\n{body}{suffix}")


@app.on_message(filters.command(["ungmuteall"]) & SUDOERS)
async def clear_global_mutes_prompt(client, message: Message):
    user_id = getattr(getattr(message, "from_user", None), "id", None)
    if not _is_owner(user_id):
        return await mgmt_reply(message, "<b>Owner only.</b>")
    token = secrets.token_hex(8)
    _confirmations[token] = (user_id, message.chat.id)
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("Confirm clear all", callback_data=f"gmclear:{token}"),
                                    InlineKeyboardButton("Cancel", callback_data=f"gmcancel:{token}")]])
    await mgmt_reply(message, "<b>Clear all global mutes?</b> This removes every global mute record.", reply_markup=markup)


@app.on_callback_query(filters.regex(r"^gm(clear|cancel):[0-9a-f]{16}$"))
async def clear_global_mutes_callback(client, query):
    action, token = query.data.split(":", 1)
    user_id = getattr(getattr(query, "from_user", None), "id", None)
    chat_id = getattr(getattr(getattr(query, "message", None), "chat", None), "id", None)
    if not _is_owner(user_id) or _confirmations.get(token) != (user_id, chat_id):
        return await query.answer("This confirmation is not yours or has expired.", show_alert=True)
    _confirmations.pop(token, None)
    if action == "gmcancel":
        await query.answer("Cancelled.")
        return await query.message.edit_text("Global mute clear cancelled.")
    try:
        result = await _collection.delete_many({})
        _cache.clear()
    except Exception as exc:
        log.warning("Global mute bulk clear failed (%s)", type(exc).__name__)
        return await query.answer("Storage error. Check the list before retrying.", show_alert=True)
    await query.answer("Global mutes cleared.")
    await query.message.edit_text(f"Cleared {result.deleted_count} global mute record(s).")


@app.on_message(filters.group & ~filters.service, group=20)
async def enforce_global_mute(client, message: Message):
    user = getattr(message, "from_user", None)
    user_id = getattr(user, "id", None)
    if _protected(user_id) or getattr(user, "is_bot", False):
        return
    try:
        if not await _muted(user_id):
            return
        # Never override a group's own administrators, including anonymous admins.
        member = await client.get_chat_member(message.chat.id, user_id)
        status = getattr(getattr(member, "status", None), "value", getattr(member, "status", ""))
        if str(status).casefold() in {"owner", "creator", "administrator", "admin"}:
            return
        await message.delete()
    except Exception as exc:
        log.warning("Global mute enforcement failed in chat %s (%s)", getattr(getattr(message, "chat", None), "id", None), type(exc).__name__)

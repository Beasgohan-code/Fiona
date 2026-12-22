"""Sudo global bans, with conservative, durable per-chat unban tracking."""
import asyncio
import logging

from pyrogram.types import Message

from config import BANNED_USERS
from strings import command
from AoiMusic import app
from AoiMusic.core.mongo import mongodb
from AoiMusic.misc import SUDOERS
from AoiMusic.utils.database import (
    add_banned_user, get_banned_count, get_banned_users, get_served_chats,
    is_banned_user, remove_banned_user,
)
from AoiMusic.utils.decorators.language import language
from AoiMusic.utils.rich_msg import reply_note, rich_user_link
from fiona_shared.replies import fetch_replied_message

log = logging.getLogger(__name__)
_ledger = mongodb.global_ban_actions
# Bounded lock stripes serialize commands for a user in this bot process.
_locks = tuple(asyncio.Lock() for _ in range(128))


def _status(member):
    value = getattr(member, "status", None)
    return str(getattr(value, "value", value) or "").casefold()


async def _target(client, message):
    reply = await fetch_replied_message(client, message)
    if reply:
        return getattr(reply, "from_user", None)
    args = getattr(message, "command", None) or []
    if len(args) != 2:
        return None
    value = int(args[1]) if args[1].isdecimal() else args[1]
    try:
        return await client.get_users(value)
    except Exception:
        return None


async def _ban_one(client, chat_id, user_id):
    """Only record ownership for a ban known not to have pre-existed.

    A pending record is written first; ambiguous Telegram/storage failures remain
    pending and are never automatically reversed.
    """
    key = f"{user_id}:{chat_id}"
    if await _ledger.find_one({"_id": key}):
        return "skipped"
    try:
        member = await client.get_chat_member(chat_id, user_id)
    except Exception:
        return "skipped"
    if _status(member) not in {"member", "restricted", "left"}:
        return "skipped"
    try:
        await _ledger.insert_one({"_id": key, "user_id": user_id, "chat_id": chat_id, "state": "pending"})
    except Exception:
        log.warning("Could not reserve global ban record for chat %s", chat_id)
        return "failed"
    try:
        await client.ban_chat_member(chat_id, user_id)
        await _ledger.update_one({"_id": key, "state": "pending"}, {"$set": {"state": "confirmed"}})
    except Exception as exc:
        log.warning("Global ban outcome uncertain for chat %s (%s)", chat_id, type(exc).__name__)
        return "uncertain"
    return "banned"


@app.on_message(command("GBAN_COMMAND") & SUDOERS)
@language
async def gbanuser(client, message: Message, _):
    user = await _target(client, message)
    if not user:
        return await reply_note(message, "Reply to a user or provide an ID or username.")
    user_id = user.id
    if user_id == getattr(message.from_user, "id", None) or user_id == app.id or user_id in SUDOERS:
        return await reply_note(message, "You cannot globally ban yourself, the bot, or a sudo user.")
    async with _locks[user_id % len(_locks)]:
        if await is_banned_user(user_id):
            return await reply_note(message, _["gban_4"].format(rich_user_link(user)))
        try:
            # Persist the global block before touching any group.
            await add_banned_user(user_id)
            BANNED_USERS.add(user_id)
            chats = await get_served_chats()
        except Exception as exc:
            log.warning("Global ban setup failed (%s)", type(exc).__name__)
            return await reply_note(message, "Could not complete setup. Check the global ban list before retrying.")
        counts = {"banned": 0, "skipped": 0, "failed": 0, "uncertain": 0}
        for chat_id in {int(chat["chat_id"]) for chat in chats}:
            try:
                result = await _ban_one(client, chat_id, user_id)
            except Exception as exc:
                log.warning("Global ban tracking failed (%s)", type(exc).__name__)
                result = "failed"
            counts[result] += 1
        await reply_note(message, f"Global ban for <code>{user_id}</code>: {counts['banned']} confirmed; "
                         f"{counts['skipped']} skipped (already banned, protected, or unverifiable); "
                         f"{counts['failed']} failed; {counts['uncertain']} uncertain. "
                         "Uncertain results require manual group review.")


@app.on_message(command("UNGBAN_COMMAND") & SUDOERS)
@language
async def gungabn(client, message: Message, _):
    user = await _target(client, message)
    if not user:
        return await reply_note(message, "Reply to a user or provide an ID or username.")
    user_id = user.id
    async with _locks[user_id % len(_locks)]:
        try:
            active = await is_banned_user(user_id)
            records = [item async for item in _ledger.find({"user_id": user_id})]
            if not active and not records:
                return await reply_note(message, _["gban_7"].format(rich_user_link(user)))
            # Remove the bot-wide block even when some group actions need retry.
            if active:
                await remove_banned_user(user_id)
                BANNED_USERS.discard(user_id)
        except Exception as exc:
            log.warning("Global unban setup failed (%s)", type(exc).__name__)
            return await reply_note(message, "Storage unavailable. No group unban was attempted.")
        removed = 0
        failed_chats, uncertain_chats = [], []
        for record in records:
            if record.get("state") != "confirmed":
                uncertain_chats.append(record["chat_id"])
                continue
            try:
                await client.unban_chat_member(record["chat_id"], user_id)
                await _ledger.delete_one({"_id": record["_id"], "state": "confirmed"})
                removed += 1
            except Exception as exc:
                log.warning("Global unban failed in chat %s (%s)", record.get("chat_id"), type(exc).__name__)
                failed_chats.append(record["chat_id"])
        note = ""
        if not records:
            note = " No tracked groups exist (including legacy bans); check groups manually."
        if uncertain_chats:
            note += " Uncertain bans are never automatically undone; check those groups manually."
        for label, ids in (("Retry", failed_chats), ("Manual review", uncertain_chats)):
            if ids:
                shown = ", ".join(str(int(chat_id)) for chat_id in ids[:15])
                note += f"\n{label}: <code>{shown}</code>" + (" …" if len(ids) > 15 else "")
        await reply_note(message, f"Global block removed for <code>{user_id}</code>. "
                         f"Unbanned in {removed} tracked groups; {len(failed_chats)} failed and can be retried; "
                         f"{len(uncertain_chats)} uncertain.{note}")


@app.on_message(command("GBANNED_COMMAND") & SUDOERS)
@language
async def gbanned_list(client, message: Message, _):
    if not await get_banned_count():
        return await reply_note(message, _["gban_10"])
    users = await get_banned_users()
    lines = []
    for number, user_id in enumerate(users, 1):
        try:
            label = rich_user_link(await client.get_users(user_id))
        except Exception:
            label = f"<code>{int(user_id)}</code>"
        lines.append(f"{number}➤ {label}")
    await reply_note(message, "Globally banned users:\n\n" + "\n".join(lines))

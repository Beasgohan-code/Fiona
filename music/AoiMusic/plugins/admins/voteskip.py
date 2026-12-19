"""Member vote-skip, bound to the current group and current queue entry."""
import asyncio
import re
from html import escape as _html_escape
from weakref import WeakValueDictionary

from cachetools import TTLCache
from pyrogram import filters

import config
from strings import command as _command
from AoiMusic import app
from AoiMusic.core.call import AoiCall
from AoiMusic.misc import SUDOERS, db
from AoiMusic.utils.database import group_assistant
from AoiMusic.utils.rich_msg import pemoji, reply_note, send_note

# Entries hold the exact queue-head object, so repeated songs do not share votes.
VS_VOTES = TTLCache(maxsize=4096, ttl=6 * 60 * 60)
_VOTE_LOCKS = WeakValueDictionary()


def _vote_lock(chat_id):
    lock = _VOTE_LOCKS.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        _VOTE_LOCKS[chat_id] = lock
    return lock


async def _member_and_admin(client, chat_id, uid):
    if not isinstance(uid, int) or uid <= 0:
        return False, False
    try:
        member = await client.get_chat_member(chat_id, uid)
        status = getattr(getattr(member, "status", None), "value", getattr(member, "status", None))
        status = str(status or "").casefold()
        if status not in {"owner", "creator", "administrator", "member", "restricted"}:
            return False, False
        if status == "restricted" and not getattr(member, "is_member", False):
            return False, False
        privileges = getattr(member, "privileges", None)
        admin = uid in SUDOERS or status in {"owner", "creator"} or bool(
            status == "administrator" and getattr(privileges, "can_manage_video_chats", False)
        )
        return True, admin
    except Exception:
        return False, False


async def _cast_vote(chat_id, uid, head):
    check = db.get(chat_id)
    if not check or check[0] is not head:
        VS_VOTES.pop(chat_id, None)
        return 0, 0, False
    state = VS_VOTES.get(chat_id)
    if not state or state[0] is not head:
        state = (head, set())
        VS_VOTES[chat_id] = state
    voters = state[1]
    need = max(2, int(config.VOTE_SKIP_LIMIT or 3))
    if uid in voters:
        return len(voters), need, True
    voters.add(uid)
    return len(voters), need, False


async def _run_vote_skip(chat_id, head, voters=1):
    try:
        assistant = await group_assistant(AoiCall, chat_id)
        accepted = await AoiCall.change_stream(assistant, chat_id, manual=True, expected_head=head)
    except Exception:
        return False
    if not accepted:
        return False
    title = _html_escape(str(head.get("title") or "Unknown")[:100])
    try:
        await send_note(chat_id, f"{pemoji('🚫')} ꜱᴋɪᴘ ʀᴇǫᴜᴇꜱᴛᴇᴅ · <b>{title}</b>" +
                        (f" <i>({voters} ᴠᴏᴛᴇꜱ)</i>" if voters > 1 else ""))
    except Exception:
        pass
    return True


@app.on_callback_query(filters.regex(r"^VSkip\|-?\d+$") & ~config.BANNED_USERS)
async def vskip_callback(client, query):
    match = re.fullmatch(r"VSkip\|(-?\d+)", str(getattr(query, "data", "") or ""))
    message = getattr(query, "message", None)
    chat = getattr(message, "chat", None)
    user = getattr(query, "from_user", None)
    uid = getattr(user, "id", None)
    chat_type = getattr(getattr(chat, "type", None), "value", getattr(chat, "type", None))
    if (not match or not chat or getattr(chat, "id", None) != int(match.group(1))
            or str(chat_type).casefold() not in {"group", "supergroup"}
            or not user or getattr(user, "is_bot", False)):
        return await query.answer("This control is not valid in this chat.", show_alert=True)
    chat_id = chat.id
    member, admin = await _member_and_admin(client, chat_id, uid)
    if not member:
        return await query.answer("Couldn't verify your group membership.", show_alert=True)
    async with _vote_lock(chat_id):
        check = db.get(chat_id)
        if not check:
            VS_VOTES.pop(chat_id, None)
            return await query.answer("Nothing is playing.", show_alert=True)
        head = check[0]
        # Rich player buttons belong to one specific now-playing card.
        card_id = head.get("rich_mid") or getattr(head.get("mystic"), "id", None)
        if not card_id or card_id != getattr(message, "id", None):
            return await query.answer("This player is out of date. Use the current card.", show_alert=True)
        if admin:
            VS_VOTES.pop(chat_id, None)
            ok = await _run_vote_skip(chat_id, head)
            return await query.answer("Skip requested." if ok else "Track changed or skip unavailable.", show_alert=True)
        have, need, duplicate = await _cast_vote(chat_id, uid, head)
        if duplicate:
            return await query.answer(f"You already voted · {have}/{need}.", show_alert=True)
        if not have:
            return await query.answer("Track changed. Try the current player.", show_alert=True)
        if have < need:
            return await query.answer(f"Vote counted · {have}/{need}.", show_alert=True)
        VS_VOTES.pop(chat_id, None)
        ok = await _run_vote_skip(chat_id, head, have)
        return await query.answer("Vote passed; skip requested." if ok else "Track changed or skip unavailable.", show_alert=True)


@app.on_message(_command("SKIP_COMMAND") & filters.group & ~config.BANNED_USERS, group=-2)
async def nonadmin_skip_vote(client, message):
    chat_id = message.chat.id
    user = getattr(message, "from_user", None)
    member, admin = await _member_and_admin(client, chat_id, getattr(user, "id", None))
    if admin:
        return  # Normal administrator /skip handler remains responsible.
    if not member or getattr(user, "is_bot", False):
        await reply_note(message, "Couldn't verify your group membership.")
        return message.stop_propagation()
    async with _vote_lock(chat_id):
        check = db.get(chat_id)
        if not check:
            VS_VOTES.pop(chat_id, None)
            await reply_note(message, f"{pemoji('🔕')} Nothing is playing.")
        else:
            head = check[0]
            have, need, duplicate = await _cast_vote(chat_id, user.id, head)
            if duplicate:
                await reply_note(message, f"You already voted · {have}/{need}.")
            elif not have:
                await reply_note(message, "Track changed; try again.")
            elif have < need:
                await reply_note(message, f"Vote counted · {have}/{need}.")
            else:
                VS_VOTES.pop(chat_id, None)
                if not await _run_vote_skip(chat_id, head, have):
                    await reply_note(message, "Track changed or skip unavailable.")
    message.stop_propagation()

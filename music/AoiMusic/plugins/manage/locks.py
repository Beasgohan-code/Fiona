"""
Chat Locks & Nightmode management module for AoiMusic.
Uses cbgram 3.1.9 + Motor MongoDB + Musiciconis premium emojis.
"""

from __future__ import annotations

from pyrogram import filters
from pyrogram.types import ChatPermissions, Message

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.manage_lock_types import (
    LOCK_TYPE_DESCRIPTIONS,
    LOCK_TYPES,
    matches_lock,
)
from AoiMusic.utils.manage_db import (
    get_chat_settings,
    get_lock_exceptions,
    get_locks,
    is_approved,
    set_chat_setting,
    set_all_lock,
    set_lock,
    set_lock_exception,
)
from AoiMusic.utils.manage_helpers import (
    check_admin_and_bot,
    esc,
    is_user_admin,
    mgmt_reply,
)
from AoiMusic.utils.premium_emoji import pe

__MODULE__ = "Locks"
__HELP__ = f"""
{pe('LOCK')} <b>ʟᴏᴄᴋs &amp; ɴɪɢʜᴛᴍᴏᴅᴇ</b>

<code>/lock</code> &lt;type(s)&gt; — Lock one or more message types
<code>/unlock</code> &lt;type(s)&gt; — Unlock types, or clear locks with <code>all</code>
<code>/lock all</code> then <code>/unlock text</code> — Exempt a type from the catch-all lock
<code>/locks</code> — Show active locks and catch-all exceptions
<code>/locktypes</code> — List 34 granular types plus the legacy <code>media</code> lock
<code>/nightmode</code> — Lock group messaging (night mode ON)
<code>/rmnight</code> — Restore group messaging (night mode OFF)
"""


@app.on_message(filters.command("locktypes") & ~BANNED_USERS)
async def locktypes_cmd(client, message: Message):
    items = "\n".join(
        f"• <code>{kind}</code> — {LOCK_TYPE_DESCRIPTIONS[kind]}"
        for kind in sorted(LOCK_TYPES)
    )
    await mgmt_reply(
        message,
        f"<blockquote>{pe('LOCK')} <b>ᴀᴠᴀɪʟᴀʙʟᴇ ʟᴏᴄᴋ ᴛʏᴘᴇs ({len(LOCK_TYPES)})</b>\n\n{items}</blockquote>",
    )


@app.on_message(filters.command(["lock", "unlock"]) & filters.group & ~BANNED_USERS)
async def toggle_lock_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/{message.command[0]} &lt;type&gt;</code>\n"
            f"ᴜsᴇ <code>/locktypes</code> ᴛᴏ sᴇᴇ ᴀʟʟ ᴛʏᴘᴇs.</blockquote>",
        )
    state = message.command[0].lower() == "lock"
    targets = []
    for raw_type in message.command[1:]:
        for part in raw_type.split(","):
            lock_type = part.strip().lower()
            if lock_type in LOCK_TYPES and lock_type not in targets:
                targets.append(lock_type)
    if not targets:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ɪɴᴠᴀʟɪᴅ ʟᴏᴄᴋ ᴛʏᴘᴇ. ᴜsᴇ <code>/locktypes</code>.</blockquote>",
        )

    if "all" in targets:
        targets = ["all"]
        await set_all_lock(chat_id, state)
    elif state:
        for lock_type in targets:
            await set_lock(chat_id, lock_type, True)
            await set_lock_exception(chat_id, lock_type, False)
    elif (await get_locks(chat_id)).get("all"):
        for lock_type in targets:
            await set_lock_exception(chat_id, lock_type, True)
    else:
        for lock_type in targets:
            await set_lock(chat_id, lock_type, False)
            await set_lock_exception(chat_id, lock_type, False)

    icon = pe("LOCK") if state else pe("UNLOCK")
    word = "ʟᴏᴄᴋᴇᴅ" if state else "ᴜɴʟᴏᴄᴋᴇᴅ / ᴇxᴇᴍᴘᴛᴇᴅ"
    joined = ", ".join(f"<code>{t}</code>" for t in targets)
    await mgmt_reply(
        message,
        f"<blockquote>{icon} <b>{word}:</b> {joined}</blockquote>",
    )


@app.on_message(filters.command("locks") & filters.group & ~BANNED_USERS)
async def list_locks_cmd(client, message: Message):
    chat_id = message.chat.id
    locks = await get_locks(chat_id)
    active = [k for k, v in sorted(locks.items()) if v]
    exceptions = sorted(await get_lock_exceptions(chat_id)) if locks.get("all") else []
    if not active:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('UNLOCK')} ɴᴏ ʟᴏᴄᴋs ᴀʀᴇ ᴀᴄᴛɪᴠᴇ ɪɴ ᴛʜɪs ɢʀᴏᴜᴘ.</blockquote>",
        )
    body = "\n".join(f"• <code>{k}</code>" for k in active)
    if exceptions:
        body += "\n\n<b>ᴀʟʟ-ʟᴏᴄᴋ ᴇxᴄᴇᴘᴛɪᴏɴs:</b> " + ", ".join(
            f"<code>{kind}</code>" for kind in exceptions
        )
    await mgmt_reply(
        message,
        f"<blockquote>{pe('LOCK')} <b>ᴀᴄᴛɪᴠᴇ ʟᴏᴄᴋs</b>\n\n{body}</blockquote>",
    )


@app.on_message(filters.command(["nightmode", "rmnight"]) & filters.group & ~BANNED_USERS)
async def nightmode_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_restrict_members"):
        return
    enable = message.command[0].lower() == "nightmode"
    try:
        if enable:
            await client.set_chat_permissions(chat_id, ChatPermissions())
            await set_chat_setting(chat_id, "nightmode", True)
            await mgmt_reply(
                message,
                f"<blockquote>{pe('LOCK')} <b>ɴɪɢʜᴛᴍᴏᴅᴇ ᴇɴᴀʙʟᴇᴅ</b>\n"
                f"ɢʀᴏᴜᴘ ᴍᴇssᴀɢɪɴɢ ɪs ʟᴏᴄᴋᴇᴅ ᴜɴᴛɪʟ <code>/rmnight</code>.</blockquote>",
            )
        else:
            await client.set_chat_permissions(
                chat_id,
                ChatPermissions(
                    can_send_messages=True,
                    can_send_media_messages=True,
                    can_send_polls=True,
                    can_send_other_messages=True,
                    can_add_web_page_previews=True,
                    can_invite_users=True,
                ),
            )
            await set_chat_setting(chat_id, "nightmode", False)
            await mgmt_reply(
                message,
                f"<blockquote>{pe('UNLOCK')} <b>ɴɪɢʜᴛᴍᴏᴅᴇ ᴅɪsᴀʙʟᴇᴅ</b>\n"
                f"ɢʀᴏᴜᴘ ᴍᴇssᴀɢɪɴɢ ʜᴀs ʙᴇᴇɴ ʀᴇsᴛᴏʀᴇᴅ.</blockquote>",
            )
    except Exception as exc:
        await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} <b>ғᴀɪʟᴇᴅ:</b> <code>{esc(exc)}</code></blockquote>",
        )


@app.on_message(filters.group & ~filters.service, group=15)
async def enforce_locks_watcher(client, message: Message):
    chat_id = message.chat.id
    sender_chat = getattr(message, "sender_chat", None)
    # Messages posted anonymously on behalf of this group are admin actions.
    if sender_chat and getattr(sender_chat, "id", None) == chat_id:
        return
    sender = getattr(message, "from_user", None)
    if not sender and not sender_chat:
        return

    locks = await get_locks(chat_id)
    if not any(locks.values()):
        return
    exceptions = await get_lock_exceptions(chat_id) if locks.get("all") else set()
    if not matches_lock(
        message,
        locks,
        exceptions,
        chat_id=chat_id,
        chat_username=getattr(message.chat, "username", None),
    ):
        return
    if sender:
        if await is_user_admin(client, chat_id, sender.id):
            return
        if await is_approved(chat_id, sender.id):
            return
    try:
        await message.delete()
    except Exception:
        pass

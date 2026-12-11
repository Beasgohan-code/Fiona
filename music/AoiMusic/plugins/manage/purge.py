"""
Purge, Delete & Auto-Delete (Media / Messages) module for AoiMusic.
Uses cbgram 3.1.9 + Motor MongoDB + Musiciconis premium emojis.
"""

from __future__ import annotations

import asyncio
from pyrogram import filters
from pyrogram.types import Message

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.manage_db import (
    get_chat_settings,
    is_approved,
    set_chat_setting,
    update_chat_settings,
)
from AoiMusic.utils.manage_helpers import (
    can_manage_guardian,
    check_admin_and_bot,
    esc,
    fetch_replied_message,
    is_user_admin,
    mgmt_reply,
    parse_guardian_delay,
)
from AoiMusic.utils.premium_emoji import pe
from AoiMusic.utils.background import spawn
from AoiMusic.utils.deferred_deletions import schedule_message_deletion

__MODULE__ = "Purge"
__HELP__ = f"""
{pe('TRASH_DELETE')} <b>ᴘᴜʀɢᴇ &amp; ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ</b>

Reply directly to the target message, then send <code>/del</code> to delete it.
Reply to the first message, then send <code>/purge</code> to clear through your command.

<b>• ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ ᴍᴇᴅɪᴀ</b>
<code>/mediadelete</code> &lt;on|off&gt; — Auto-delete media in group
<code>/setmediadelay</code> &lt;seconds&gt; — Set delay (5–3600s, default 60s)
<code>/mediastatus</code> — Check media auto-delete settings
Media deletion includes voice, audio, video notes, and survives bot restarts.

<b>• ᴅᴇʟᴀʏᴇᴅ ᴀɴᴛɪ-ᴇᴅɪᴛ</b>
<code>/editdelay</code> or <code>.editdelay</code> &lt;1m–6h|off&gt; — Set only edited-message deletion delay (<code>off</code> = immediate)

<b>• ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ ᴍᴇssᴀɢᴇs</b>
<code>/msgdelete</code> &lt;on|off&gt; — Auto-delete all non-admin messages
<code>/setmsgdelay</code> &lt;seconds&gt; — Set delay (5–3600s, default 60s)
<code>/msgstatus</code> — Check message auto-delete settings
"""


async def _delayed_delete(client, chat_id: int, msg_id: int, delay: int) -> None:
    try:
        await asyncio.sleep(max(5, int(delay)))
        await client.delete_messages(chat_id, msg_id)
    except Exception:
        pass


@app.on_message(filters.command("del") & filters.group & ~BANNED_USERS)
async def del_message_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    replied = await fetch_replied_message(client, message)
    if not replied:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} Reply directly to the message you want removed, then send "
            "<code>/del</code> as the reply, not as a new chat message.</blockquote>",
        )
    try:
        await replied.delete()
        await message.delete()
    except Exception as exc:
        await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} <b>ᴅᴇʟᴇᴛᴇ ғᴀɪʟᴇᴅ:</b> <code>{esc(exc)}</code></blockquote>",
        )


@app.on_message(filters.command("purge") & filters.group & ~BANNED_USERS)
async def purge_messages_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    replied = await fetch_replied_message(client, message)
    if not replied:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} Reply directly to the first message to remove, then send "
            "<code>/purge</code> as the reply.</blockquote>",
        )
    start_id = replied.id
    end_id = message.id
    ids = list(range(start_id, end_id + 1))
    deleted = 0
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        try:
            await client.delete_messages(chat_id, chunk)
            deleted += len(chunk)
        except Exception:
            pass
    notice = await mgmt_reply(
        message,
        f"<blockquote>{pe('TRASH_DELETE')} <b>ᴘᴜʀɢᴇ ᴄᴏᴍᴘʟᴇᴛᴇᴅ</b> — <code>{deleted}</code> ᴍᴇssᴀɢᴇs ᴄʟᴇᴀʀᴇᴅ.</blockquote>",
    )
    if notice:
        spawn(_delayed_delete(client, chat_id, notice.id, 5))


@app.on_message(filters.command("mediadelete") & filters.group & ~BANNED_USERS)
async def mediadelete_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2 or message.command[1].lower() not in ("on", "off"):
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/mediadelete on</code> ᴏʀ <code>off</code></blockquote>",
        )
    state = message.command[1].lower() == "on"
    await set_chat_setting(chat_id, "mediadelete", state)
    status = "ᴇɴᴀʙʟᴇᴅ" if state else "ᴅɪsᴀʙʟᴇᴅ"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>ᴍᴇᴅɪᴀ ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ {status}.</b></blockquote>",
    )


@app.on_message(filters.command("setmediadelay") & filters.group & ~BANNED_USERS)
async def setmediadelay_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2 or not message.command[1].isdigit():
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setmediadelay 60</code> (5–3600s)</blockquote>",
        )
    sec = max(5, min(3600, int(message.command[1])))
    await set_chat_setting(chat_id, "mediadelay", sec)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('TIMER_COOLDOWN')} <b>ᴍᴇᴅɪᴀ ᴅᴇʟᴇᴛᴇ ᴅᴇʟᴀʏ sᴇᴛ ᴛᴏ:</b> <code>{sec}s</code></blockquote>",
    )


@app.on_message(
    filters.command("editdelay", prefixes=["/", "."]) & filters.group & ~BANNED_USERS
)
async def editdelay_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await can_manage_guardian(client, message):
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('LOCK')} Guardian configuration requires the bot owner, group owner, or an admin with both Ban Users and Add Admins rights.</blockquote>",
        )
    raw = message.command[1] if len(message.command) > 1 else ""
    seconds = parse_guardian_delay(raw)
    if seconds is None:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/editdelay 1m</code> (1m–6h) ᴏʀ <code>/editdelay off</code>.\n"
            "<code>off</code> removes the wait and deletes immediately.</blockquote>",
        )
    await update_chat_settings(
        chat_id,
        {"antieditdelay": seconds, "guardian_edit_delay": seconds},
    )
    if seconds == 0:
        label = "off (immediate)"
    elif seconds % 3600 == 0:
        label = f"{seconds // 3600}h"
    else:
        label = f"{seconds // 60}m"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} ᴇᴅɪᴛᴇᴅ-ᴍᴇssᴀɢᴇ ᴅᴇʟᴀʏ sᴇᴛ ᴛᴏ <code>{esc(label)}</code>. "
        "This changes edited messages only.</blockquote>",
    )


@app.on_message(filters.command("mediastatus") & filters.group & ~BANNED_USERS)
async def mediastatus_cmd(client, message: Message):
    s = await get_chat_settings(message.chat.id)
    on = "ᴏɴ" if s.get("mediadelete") else "ᴏғғ"
    delay = int(s.get("mediadelay", 60))
    await mgmt_reply(
        message,
        f"<blockquote>{pe('IMAGE_PHOTO')} <b>ᴍᴇᴅɪᴀ ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ sᴛᴀᴛᴜs</b>\n"
        f"• <b>sᴛᴀᴛᴇ:</b> <code>{on}</code>\n"
        f"• <b>ᴅᴇʟᴀʏ:</b> <code>{delay}s</code></blockquote>",
    )


@app.on_message(filters.command("msgdelete") & filters.group & ~BANNED_USERS)
async def msgdelete_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2 or message.command[1].lower() not in ("on", "off"):
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/msgdelete on</code> ᴏʀ <code>off</code></blockquote>",
        )
    state = message.command[1].lower() == "on"
    await set_chat_setting(chat_id, "msgdelete", state)
    status = "ᴇɴᴀʙʟᴇᴅ" if state else "ᴅɪsᴀʙʟᴇᴅ"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>ᴍᴇssᴀɢᴇ ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ {status}.</b></blockquote>",
    )


@app.on_message(filters.command("setmsgdelay") & filters.group & ~BANNED_USERS)
async def setmsgdelay_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2 or not message.command[1].isdigit():
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setmsgdelay 60</code> (5–3600s)</blockquote>",
        )
    sec = max(5, min(3600, int(message.command[1])))
    await set_chat_setting(chat_id, "msgdelay", sec)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('TIMER_COOLDOWN')} <b>ᴍᴇssᴀɢᴇ ᴅᴇʟᴇᴛᴇ ᴅᴇʟᴀʏ sᴇᴛ ᴛᴏ:</b> <code>{sec}s</code></blockquote>",
    )


@app.on_message(filters.command("msgstatus") & filters.group & ~BANNED_USERS)
async def msgstatus_cmd(client, message: Message):
    s = await get_chat_settings(message.chat.id)
    on = "ᴏɴ" if s.get("msgdelete") else "ᴏғғ"
    delay = int(s.get("msgdelay", 60))
    await mgmt_reply(
        message,
        f"<blockquote>{pe('TRASH_DELETE')} <b>ᴍᴇssᴀɢᴇ ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ sᴛᴀᴛᴜs</b>\n"
        f"• <b>sᴛᴀᴛᴇ:</b> <code>{on}</code>\n"
        f"• <b>ᴅᴇʟᴀʏ:</b> <code>{delay}s</code></blockquote>",
    )


@app.on_message(filters.group & ~filters.service, group=16)
async def auto_delete_watcher(client, message: Message):
    if not message.from_user:
        return
    chat_id = message.chat.id
    s = await get_chat_settings(chat_id)
    media_on = bool(s.get("mediadelete"))
    msg_on = bool(s.get("msgdelete"))
    if not media_on and not msg_on:
        return
    if await is_user_admin(client, chat_id, message.from_user.id):
        return
    if await is_approved(chat_id, message.from_user.id):
        return
    if s.get("guardian_on"):
        guardian_permitted = set()
        for value in s.get("guardian_permitted") or []:
            try:
                guardian_permitted.add(int(value))
            except (TypeError, ValueError, OverflowError):
                continue
        if int(message.from_user.id) in guardian_permitted:
            return
    is_media = any(
        getattr(message, field, None)
        for field in (
            "photo",
            "video",
            "audio",
            "voice",
            "animation",
            "sticker",
            "document",
            "video_note",
            "paid_media",
        )
    )
    if s.get("guardian_on") and is_media:
        # The Guardian watcher owns media timing and the permit list while on.
        media_on = False
    if media_on and is_media:
        await schedule_message_deletion(
            client, chat_id, message.id, int(s.get("mediadelay", 60))
        )
    elif msg_on:
        await schedule_message_deletion(
            client, chat_id, message.id, int(s.get("msgdelay", 60))
        )

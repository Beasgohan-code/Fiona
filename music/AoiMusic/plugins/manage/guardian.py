"""Guardian: delayed edited-message and media deletion with a trusted allowlist."""

from __future__ import annotations

from pyrogram import filters
from pyrogram.types import Message

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.deferred_deletions import schedule_message_deletion
from AoiMusic.utils.manage_db import (
    add_to_setting_set,
    get_chat_settings,
    is_approved,
    remove_from_setting_set,
    set_chat_setting,
    update_chat_settings,
)
from AoiMusic.utils.manage_helpers import (
    can_manage_guardian,
    esc,
    fetch_replied_message,
    is_user_admin,
    mgmt_reply,
    parse_guardian_delay,
    user_mention,
)
from AoiMusic.utils.premium_emoji import pe

__MODULE__ = "Guardian"
__HELP__ = f"""
{pe('SHIELD_CHECK')} <b>ɢᴜᴀʀᴅɪᴀɴ</b>

<code>/guard on|off</code> or <code>.guard on|off</code> — Toggle edited-message and media protection
<code>/setdelay 1m</code> or <code>.setdelay 1m</code> — Set both delays (1m–6h; <code>off</code> means immediate)
<code>/editdelay 2m</code> or <code>.editdelay 2m</code> — Set only the edited-message delay
<code>/mediadelay 30m</code> or <code>.mediadelay 30m</code> — Set only the media delay
<code>/permit</code> / <code>.permit</code> — Reply to a user to trust them
<code>/unpermit</code> / <code>.unpermit</code> — Reply to a user to remove their trust
<code>/permitlist</code> or <code>.permitlist</code> — Show trusted users

Supported media: photos, videos, voice notes, audio, documents, animations, stickers, and video notes.
Only the bot owner, group owner, or admins with both Ban Users and Add Admins rights can configure Guardian.
"""

_GUARDIAN_PREFIXES = ["/", "."]
_GUARDIAN_EDIT_DELAY = "guardian_edit_delay"
_GUARDIAN_MEDIA_DELAY = "guardian_media_delay"
_GUARDIAN_PERMITTED = "guardian_permitted"
_DEFAULT_DELAY_SECONDS = 60
_MAX_DELAY_SECONDS = 6 * 60 * 60
_MEDIA_FIELDS = (
    "photo",
    "video",
    "voice",
    "audio",
    "document",
    "animation",
    "sticker",
    "video_note",
    "paid_media",
)


def _delay_seconds(settings: dict, key: str) -> int:
    """Read a bounded delay; an unset Guardian delay defaults to one minute."""
    value = settings.get(key, _DEFAULT_DELAY_SECONDS)
    try:
        seconds = int(value)
    except (TypeError, ValueError, OverflowError):
        return _DEFAULT_DELAY_SECONDS
    if seconds < 0 or seconds > _MAX_DELAY_SECONDS:
        return _DEFAULT_DELAY_SECONDS
    return seconds


def _permitted_ids(settings: dict) -> set[int]:
    permitted = set()
    for value in settings.get(_GUARDIAN_PERMITTED) or ():
        try:
            user_id = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if user_id > 0:
            permitted.add(user_id)
    return permitted


def _has_guardian_media(message: Message) -> bool:
    return any(getattr(message, field, None) for field in _MEDIA_FIELDS)


async def _authorize(client, message: Message) -> bool:
    if await can_manage_guardian(client, message):
        return True
    await mgmt_reply(
        message,
        f"<blockquote>{pe('LOCK')} <b>ɢᴜᴀʀᴅɪᴀɴ ᴀᴄᴄᴇss ᴅᴇɴɪᴇᴅ.</b> Only the bot owner, group owner, or an admin with both Ban Users and Add Admins rights can configure it.</blockquote>",
    )
    return False


def _parse_command_delay(message: Message) -> int | None:
    args = getattr(message, "command", None) or ()
    if len(args) < 2:
        return None
    return parse_guardian_delay(args[1])


def _format_delay(seconds: int) -> str:
    if seconds == 0:
        return "off (immediate)"
    minutes, remainder = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    pieces = []
    if hours:
        pieces.append(f"{hours}h")
    if minutes:
        pieces.append(f"{minutes}m")
    if remainder:
        pieces.append(f"{remainder}s")
    return " ".join(pieces)


@app.on_message(
    filters.command("guard", prefixes=_GUARDIAN_PREFIXES) & filters.group & ~BANNED_USERS
)
async def guard_cmd(client, message: Message):
    if not await _authorize(client, message):
        return
    chat_id = message.chat.id
    settings = await get_chat_settings(chat_id)
    args = getattr(message, "command", None) or ()
    if len(args) < 2:
        state = "on" if settings.get("guardian_on") else "off"
        edit_delay = _format_delay(_delay_seconds(settings, _GUARDIAN_EDIT_DELAY))
        media_delay = _format_delay(_delay_seconds(settings, _GUARDIAN_MEDIA_DELAY))
        permitted = len(_permitted_ids(settings))
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('SHIELD_CHECK')} <b>ɢᴜᴀʀᴅɪᴀɴ:</b> <code>{state}</code>\n"
            f"• ᴇᴅɪᴛ ᴅᴇʟᴀʏ: <code>{esc(edit_delay)}</code>\n"
            f"• ᴍᴇᴅɪᴀ ᴅᴇʟᴀʏ: <code>{esc(media_delay)}</code>\n"
            f"• ᴛʀᴜsᴛᴇᴅ ᴜsᴇʀs: <code>{permitted}</code>\n"
            "Usage: <code>/guard on</code> or <code>/guard off</code></blockquote>",
        )
    value = str(args[1]).strip().casefold()
    if value not in {"on", "off"}:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} ᴜsᴇ <code>/guard on</code> ᴏʀ <code>/guard off</code>.</blockquote>",
        )
    enabled = value == "on"
    await set_chat_setting(chat_id, "guardian_on", enabled)
    status = "ᴇɴᴀʙʟᴇᴅ" if enabled else "ᴅɪsᴀʙʟᴇᴅ"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>ɢᴜᴀʀᴅɪᴀɴ {status}.</b></blockquote>",
    )


@app.on_message(
    filters.command("setdelay", prefixes=_GUARDIAN_PREFIXES) & filters.group & ~BANNED_USERS
)
async def setdelay_cmd(client, message: Message):
    if not await _authorize(client, message):
        return
    seconds = _parse_command_delay(message)
    if seconds is None:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setdelay 1m</code> (1m–6h) ᴏʀ <code>/setdelay off</code>.\n"
            "<code>off</code> removes the wait and deletes immediately.</blockquote>",
        )
    await update_chat_settings(
        message.chat.id,
        {
            _GUARDIAN_EDIT_DELAY: seconds,
            _GUARDIAN_MEDIA_DELAY: seconds,
        },
    )
    label = esc(_format_delay(seconds))
    await mgmt_reply(
        message,
        f"<blockquote>{pe('TIMER_COOLDOWN')} ɢᴜᴀʀᴅɪᴀɴ ᴇᴅɪᴛ ᴀɴᴅ ᴍᴇᴅɪᴀ ᴅᴇʟᴀʏs sᴇᴛ ᴛᴏ <code>{label}</code>.</blockquote>",
    )


@app.on_message(
    filters.command("mediadelay", prefixes=_GUARDIAN_PREFIXES) & filters.group & ~BANNED_USERS
)
async def mediadelay_cmd(client, message: Message):
    if not await _authorize(client, message):
        return
    seconds = _parse_command_delay(message)
    if seconds is None:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/mediadelay 30m</code> (1m–6h) ᴏʀ <code>/mediadelay off</code>.</blockquote>",
        )
    await set_chat_setting(message.chat.id, _GUARDIAN_MEDIA_DELAY, seconds)
    label = esc(_format_delay(seconds))
    await mgmt_reply(
        message,
        f"<blockquote>{pe('TIMER_COOLDOWN')} ɢᴜᴀʀᴅɪᴀɴ ᴍᴇᴅɪᴀ ᴅᴇʟᴀʏ sᴇᴛ ᴛᴏ <code>{label}</code>.</blockquote>",
    )


@app.on_message(
    filters.command("permit", prefixes=_GUARDIAN_PREFIXES) & filters.group & ~BANNED_USERS
)
async def permit_cmd(client, message: Message):
    if not await _authorize(client, message):
        return
    reply = await fetch_replied_message(client, message)
    user = getattr(reply, "from_user", None) if reply else None
    if user is None:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} Reply to a user's message with <code>/permit</code>.</blockquote>",
        )
    user_id = int(user.id)
    await add_to_setting_set(message.chat.id, _GUARDIAN_PERMITTED, user_id)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} {user_mention(user)} (<code>{user_id}</code>) is now trusted by Guardian.</blockquote>",
    )


@app.on_message(
    filters.command("unpermit", prefixes=_GUARDIAN_PREFIXES) & filters.group & ~BANNED_USERS
)
async def unpermit_cmd(client, message: Message):
    if not await _authorize(client, message):
        return
    reply = await fetch_replied_message(client, message)
    user = getattr(reply, "from_user", None) if reply else None
    if user is None:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} Reply to a user's message with <code>/unpermit</code>.</blockquote>",
        )
    user_id = int(user.id)
    await remove_from_setting_set(message.chat.id, _GUARDIAN_PERMITTED, user_id)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} {user_mention(user)} (<code>{user_id}</code>) removed from Guardian's trusted list.</blockquote>",
    )


@app.on_message(
    filters.command("permitlist", prefixes=_GUARDIAN_PREFIXES) & filters.group & ~BANNED_USERS
)
async def permitlist_cmd(client, message: Message):
    if not await _authorize(client, message):
        return
    settings = await get_chat_settings(message.chat.id)
    user_ids = sorted(_permitted_ids(settings))
    if not user_ids:
        body = "ɴᴏ ᴛʀᴜsᴛᴇᴅ ᴜsᴇʀs."
    else:
        rows = []
        for user_id in user_ids[:40]:
            try:
                user = await client.get_users(user_id)
                display = user_mention(user)
            except Exception:
                display = f"<code>{user_id}</code>"
            rows.append(f"• {display} — <code>{user_id}</code>")
        if len(user_ids) > len(rows):
            rows.append(f"…and <code>{len(user_ids) - len(rows)}</code> more")
        body = "\n".join(rows)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('SHIELD_CHECK')} <b>ɢᴜᴀʀᴅɪᴀɴ ᴘᴇʀᴍɪᴛ ʟɪsᴛ ({len(user_ids)})</b>\n\n{body}</blockquote>",
    )


async def _is_exempt(client, chat_id: int, settings: dict, user_id: int) -> bool:
    if user_id in _permitted_ids(settings):
        return True
    if await is_approved(chat_id, user_id):
        return True
    return await is_user_admin(client, chat_id, user_id)


@app.on_message(
    filters.group & ~filters.service,
    group=17,
)
async def guardian_media_watcher(client, message: Message):
    user = getattr(message, "from_user", None)
    if user is None or getattr(user, "is_bot", False) or not _has_guardian_media(message):
        return
    chat_id = message.chat.id
    settings = await get_chat_settings(chat_id)
    if not settings.get("guardian_on"):
        return
    if await _is_exempt(client, chat_id, settings, int(user.id)):
        return
    delay = _delay_seconds(settings, _GUARDIAN_MEDIA_DELAY)
    await schedule_message_deletion(client, chat_id, message.id, delay)


@app.on_edited_message(
    filters.group & ~filters.service,
    group=17,
)
async def guardian_edit_watcher(client, message: Message):
    user = getattr(message, "from_user", None)
    if user is None or getattr(user, "is_bot", False):
        return
    chat_id = message.chat.id
    settings = await get_chat_settings(chat_id)
    if not settings.get("guardian_on"):
        return
    if await _is_exempt(client, chat_id, settings, int(user.id)):
        return
    delay = _delay_seconds(settings, _GUARDIAN_EDIT_DELAY)
    await schedule_message_deletion(client, chat_id, message.id, delay)

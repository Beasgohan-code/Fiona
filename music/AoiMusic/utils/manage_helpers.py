"""
Shared cbgram 3.x helpers for AoiMusic Group Management plugins.
All responses use ParseMode.HTML + Musiciconis premium custom emojis (`pe()`, `pbtn()`).
"""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from pyrogram import Client
from pyrogram.enums import ChatMemberStatus, ChatType, ParseMode
from pyrogram.types import (
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    User,
)

import config
from AoiMusic.misc import SUDOERS
from AoiMusic.utils.manage_db import get_chat_settings, get_connection
from AoiMusic.utils.manage_ui import notice_block
from AoiMusic.utils.premium_emoji import pbtn, pe
from fiona_shared.replies import fetch_replied_message

LOGGER = logging.getLogger(__name__)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def esc(text: object) -> str:
    return html.escape(str(text or ""))


def user_mention(user: User) -> str:
    name = esc(user.first_name or "User")
    return f'<a href="tg://user?id={user.id}">{name}</a>'


async def mgmt_reply(
    message: Message,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Optional[Message]:
    """Send a compact HTML card with Musiciconis premium emojis and disabled link preview."""
    try:
        return await message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            link_preview_options=NO_PREVIEW,
        )
    except Exception as exc:
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        LOGGER.warning(
            "Could not send management response in chat %s (%s); retrying without reply markup",
            chat_id,
            type(exc).__name__,
        )
        # A normal (non-reply) plain-text send is more robust for inaccessible
        # replied-to messages and malformed rich text than silently dropping the response.
        plain_text = html.unescape(re.sub(r"<[^>]*>", "", text))
        try:
            return await message.reply_text(
                plain_text,
                parse_mode=ParseMode.DISABLED,
                reply_markup=reply_markup,
                link_preview_options=NO_PREVIEW,
                quote=False,
            )
        except Exception as fallback_exc:
            LOGGER.warning(
                "Could not send fallback management response in chat %s (%s)",
                chat_id,
                type(fallback_exc).__name__,
            )
            return None


async def resolve_chat_id(message: Message) -> Optional[int]:
    """Return group chat_id, or connected group chat_id when invoked in private chat."""
    if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        return message.chat.id
    if message.from_user:
        return await get_connection(message.from_user.id)
    return None


async def is_user_admin(client: Client, chat_id: int, user_id: int) -> bool:
    if user_id in config.OWNER_ID or user_id in SUDOERS:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR)
    except Exception:
        return False


async def is_user_owner(client: Client, chat_id: int, user_id: int) -> bool:
    if user_id in config.OWNER_ID or user_id in SUDOERS:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
        return member.status == ChatMemberStatus.OWNER
    except Exception:
        return False


async def can_manage_guardian(client: Client, message: Message) -> bool:
    """Allow bot owner, chat owner, or admins with Ban Users and Add Admins."""
    if getattr(message, "sender_chat", None):
        # Anonymous admins cannot be tied to an account whose exact rights we
        # can verify; don't let the group identity bypass Guardian's gate.
        return False
    user = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    if user is None or chat is None:
        return False
    try:
        user_id = int(user.id)
        chat_id = int(chat.id)
    except (TypeError, ValueError, AttributeError):
        return False
    if user_id in config.OWNER_ID:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
    except Exception:
        return False
    if member.status == ChatMemberStatus.OWNER:
        return True
    if member.status != ChatMemberStatus.ADMINISTRATOR:
        return False
    privileges = getattr(member, "privileges", None)
    return bool(
        privileges
        and getattr(privileges, "can_restrict_members", False)
        and getattr(privileges, "can_promote_members", False)
    )


async def has_admin_perm(
    client: Client,
    chat_id: int,
    user_id: int,
    perm: Optional[str] = None,
) -> bool:
    if user_id in config.OWNER_ID or user_id in SUDOERS:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
        if member.status == ChatMemberStatus.OWNER:
            return True
        if member.status != ChatMemberStatus.ADMINISTRATOR:
            return False
        if not perm:
            return True
        return bool(getattr(member.privileges, perm, False))
    except Exception:
        return False


async def check_admin_and_bot(
    client: Client,
    message: Message,
    chat_id: int,
    perm: Optional[str] = None,
) -> bool:
    """Verify both caller and bot have the required admin permission."""
    # Anonymous admin in same group
    caller_ok = False
    if message.sender_chat and message.sender_chat.id == chat_id:
        caller_ok = True
    elif message.from_user:
        caller_ok = await has_admin_perm(client, chat_id, message.from_user.id, perm)

    if not caller_ok:
        await mgmt_reply(
            message,
            notice_block(f"{pe('LOCK')} <b>ᴀᴄᴄᴇss ᴅᴇɴɪᴇᴅ</b> — ɴᴇᴇᴅ <code>{perm or 'admin'}</code>", "err"),
        )
        return False

    try:
        me = await client.get_me()
        bot_member = await client.get_chat_member(chat_id, me.id)
        if bot_member.status != ChatMemberStatus.ADMINISTRATOR:
            await mgmt_reply(
                message,
                notice_block(f"{pe('WARNING')} <b>ʙᴏᴛ ɪs ɴᴏᴛ ᴀᴅᴍɪɴ</b> — ᴘʀᴏᴍᴏᴛᴇ ᴍᴇ ᴡɪᴛʜ <code>{perm or 'admin'}</code>", "warn"),
            )
            return False
        if perm and not getattr(bot_member.privileges, perm, False):
            await mgmt_reply(
                message,
                notice_block(f"{pe('WARNING')} <b>ᴍɪssɪɴɢ ʙᴏᴛ ᴘᴇʀᴍɪssɪᴏɴ</b> — ɪ ɴᴇᴇᴅ <code>{perm}</code>", "warn"),
            )
            return False
    except Exception as exc:
        LOGGER.warning("Could not verify bot permissions in chat %s (%s)", chat_id, type(exc).__name__)
        await mgmt_reply(message, notice_block("Could not verify my admin permissions. Please check that I am an admin and try again.", "warn"))
        return False

    return True


async def extract_user_and_reason(
    client: Client,
    message: Message,
) -> Tuple[Optional[User], str]:
    """Extract target User and optional reason from reply, @username, or numeric user_id."""
    args = message.command[1:] if message.command and len(message.command) > 1 else []
    target: Optional[User] = None
    reason = ""

    replied = await fetch_replied_message(client, message)
    if replied and replied.from_user:
        target = replied.from_user
        reason = " ".join(args).strip()
        return target, reason

    if not args:
        return None, ""

    first = args[0]
    reason = " ".join(args[1:]).strip()
    try:
        if first.isdigit():
            target = await client.get_users(int(first))
        elif first.startswith("@"):
            target = await client.get_users(first)
        else:
            # Check text_mention entity
            for ent in message.entities or []:
                if getattr(ent, "user", None):
                    target = ent.user
                    break
    except Exception:
        target = None

    return target, reason


_TIME_RE = re.compile(r"^(\d+)([smhdw])$", re.IGNORECASE)
_GUARDIAN_DELAY_RE = re.compile(r"^([1-9]\d*)([mh])$", re.IGNORECASE)
_MAX_TIMED_ACTION_SECONDS = 366 * 24 * 60 * 60


def parse_guardian_delay(value: str) -> Optional[int]:
    """Parse Guardian delays from 1 minute through 6 hours; ``off`` means immediate."""
    raw = str(value or "").strip().casefold()
    if raw == "off":
        return 0
    match = _GUARDIAN_DELAY_RE.fullmatch(raw)
    if not match:
        return None
    try:
        amount = int(match.group(1))
    except (TypeError, ValueError, OverflowError):
        return None
    seconds = amount * (60 if match.group(2).casefold() == "m" else 3600)
    return seconds if 60 <= seconds <= 6 * 60 * 60 else None


def parse_time(time_str: str) -> Tuple[Optional[datetime], int, str]:
    """Parse a bounded duration like '30m'; invalid input never escapes as an exception."""
    if not time_str:
        return None, 0, ""
    m = _TIME_RE.fullmatch(str(time_str).strip())
    if not m:
        return None, 0, ""
    raw_value = m.group(1)
    if len(raw_value) > 9:
        return None, 0, ""
    try:
        val = int(raw_value)
        unit = m.group(2).lower()
        mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
        requested_seconds = val * mult
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, 0, ""
    if requested_seconds > _MAX_TIMED_ACTION_SECONDS:
        return None, 0, ""
    secs = max(35, requested_seconds)
    try:
        until = datetime.now(timezone.utc) + timedelta(seconds=secs)
    except (OverflowError, ValueError):
        return None, 0, ""
    if requested_seconds < 35:
        label = f"{secs} secs"
    else:
        names = {"s": "sec", "m": "min", "h": "hr", "d": "day", "w": "week"}
        label = f"{val} {names[unit]}{'s' if val != 1 else ''}"
    return until, secs, label


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins:
        parts.append(f"{mins}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return " ".join(parts)


async def is_cmd_disabled(chat_id: int, cmd_name: str) -> bool:
    settings = await get_chat_settings(chat_id)
    disabled = settings.get("disabled_cmds") or []
    return cmd_name.lower() in disabled


async def log_mgmt_action(client: Client, chat_id: int, html_text: str) -> None:
    """Send moderation log to the chat's configured /setlog channel if set."""
    try:
        settings = await get_chat_settings(chat_id)
        log_chat = settings.get("log_channel")
        if not log_chat:
            return
        await client.send_message(
            int(log_chat),
            html_text,
            parse_mode=ParseMode.HTML,
            link_preview_options=NO_PREVIEW,
        )
    except Exception:
        pass

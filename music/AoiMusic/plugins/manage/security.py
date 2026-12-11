"""
Group Security Suite for AoiMusic:
Anti-Flood, Anti-Edit, Bio-Link Guard, Anti-Abuse, NSFW Guard,
Auto-Demote, Anti-Banall Lockdown Trap, and Bluetext Cleaner.
Uses cbgram 3.1.9 + Motor MongoDB + Musiciconis premium emojis.
"""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from cachetools import TTLCache
from pyrogram import filters
from pyrogram.enums import ChatMembersFilter
from pyrogram.types import ChatPermissions, ChatPrivileges, Message

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.manage_db import (
    add_to_setting_set,
    get_chat_settings,
    get_flood_config,
    is_approved,
    remove_from_setting_set,
    set_chat_setting,
    set_flood_clear,
    set_flood_limit,
    set_flood_mode,
    set_flood_timer,
)
from AoiMusic.utils.deferred_deletions import schedule_message_deletion
from AoiMusic.utils.manage_helpers import (
    check_admin_and_bot,
    esc,
    extract_user_and_reason,
    is_user_admin,
    is_user_owner,
    log_mgmt_action,
    mgmt_reply,
    parse_time,
    user_mention,
)
from AoiMusic.utils.premium_emoji import pe

logger = logging.getLogger(__name__)

__MODULE__ = "Security"
__HELP__ = f"""
{pe('SHIELD_CHECK')} <b>ɢʀᴏᴜᴘ sᴇᴄᴜʀɪᴛʏ &amp; ᴘʀᴏᴛᴇᴄᴛɪᴏɴ</b>

<b>• ᴀɴᴛɪ-ғʟᴏᴏᴅ</b>
<code>/setflood</code> &lt;count|off&gt; — Max consecutive messages (e.g. <code>5</code>)
<code>/setfloodtimer</code> &lt;count&gt; &lt;seconds&gt; — Max messages per member in a sliding window (2–50 in 2–60s); use <code>off</code> to disable
<code>/setfloodmode</code> &lt;mute|kick|ban|tban|tmute|delete&gt; [duration] — Punishment for flooders; temporary modes accept <code>30m</code>, <code>2h</code>, or <code>3d</code>
<code>/clearflood</code> &lt;on|off&gt; — Also delete the messages that triggered a flood
<code>/flood</code> — View current flood settings

<b>• ʙɪᴏ-ʟɪɴᴋ, ᴀɴᴛɪ-ᴇᴅɪᴛ &amp; ᴄʟᴇᴀɴᴇʀ</b>
<code>/antichannel</code> &lt;on|off&gt; — Ban unlinked channel profiles that post as a channel
<code>/biolink</code> &lt;on|off&gt; — Block users with links in bio
<code>/biofree</code>, <code>/biounfree</code>, <code>/biofreelist</code> — Exempt users from bio-link check
<code>/antiedit</code> &lt;on|off&gt; — Auto-delete edited messages by non-admins
<code>/editdelay</code> or <code>.editdelay</code> &lt;1m–6h|off&gt; — Set only edited-message deletion delay (<code>off</code> = immediate)
<code>/cleanblue</code> &lt;on|off&gt; — Delete bot <code>/commands</code> after use
<code>/ignoreblue</code>, <code>/unignoreblue</code>, <code>/listblue</code> — Ignore commands from cleaner

<b>• ᴀɴᴛɪ-ᴀʙᴜsᴇ, ɴsғᴡ &amp; ʟᴏᴄᴋᴅᴏᴡɴ</b>
<code>/abuse</code> &lt;on|off&gt; — Auto-delete abusive words
<code>/nsfw</code> &lt;on|off&gt; — Toggle NSFW keyword/media guard
<code>/autodemote</code> &lt;on|off&gt; — Toggle auto-demote protection
<code>/lockdown</code> &lt;on|off&gt; — Emergency chat lockdown (owner/sudo)
<i>ᴛʀɪɢɢᴇʀs:</i> <code>banall</code> (trap) &amp; <code>gcfree</code> (lift lockdown)
"""

# Bounded flood state: chat -> (last_user, consecutive_count, monotonic_ts),
# plus a per-user sliding window. Reassign window entries on every message so
# TTLCache refreshes their expiry while their deques are updated.
_FLOOD_STATE = TTLCache(maxsize=15_000, ttl=15.0)
_FLOOD_STREAK_IDS = TTLCache(maxsize=15_000, ttl=15.0)
_FLOOD_WINDOWS = TTLCache(maxsize=50_000, ttl=120.0)
_FLOOD_WINDOW_IDS = TTLCache(maxsize=50_000, ttl=120.0)
_FLOOD_ALBUMS = TTLCache(maxsize=10_000, ttl=5.0)
# Bio cache: user_id -> (has_link, checked_at), bounded to avoid long-run growth.
_BIO_CACHE = TTLCache(maxsize=50_000, ttl=600.0)


def _record_flood_window(key: tuple[int, int], now: float, window_seconds: int) -> int:
    """Record a message and return the user's count in the active time window."""
    timestamps = _FLOOD_WINDOWS.get(key)
    if timestamps is None:
        timestamps = deque()
    cutoff = now - window_seconds
    while timestamps and timestamps[0] < cutoff:
        timestamps.popleft()
    timestamps.append(now)
    _FLOOD_WINDOWS[key] = timestamps
    return len(timestamps)


def _record_flood_streak_ids(
    chat_id: int, user_id: int, now: float, message_id: int, continuing: bool
) -> list[int]:
    """Track IDs in the current consecutive-user streak for optional cleanup."""
    previous = _FLOOD_STREAK_IDS.get(chat_id) if continuing else None
    recent = previous[1] if previous and previous[0] == user_id else deque(maxlen=50)
    cutoff = now - 10.0
    while recent and recent[0][0] < cutoff:
        recent.popleft()
    recent.append((now, int(message_id)))
    _FLOOD_STREAK_IDS[chat_id] = (user_id, recent)
    return [mid for _, mid in recent]


def _record_flood_message_ids(
    key: tuple[int, int], now: float, window_seconds: int, message_id: int
) -> list[int]:
    """Track a bounded set of recent message IDs for optional burst cleanup."""
    recent = _FLOOD_WINDOW_IDS.get(key)
    if recent is None:
        recent = deque(maxlen=50)
    cutoff = now - window_seconds
    while recent and recent[0][0] < cutoff:
        recent.popleft()
    recent.append((now, int(message_id)))
    _FLOOD_WINDOW_IDS[key] = recent
    return [mid for _, mid in recent]


def _fmt_flood_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    return " ".join(
        part for part in (
            f"{days}d" if days else "",
            f"{hours}h" if hours else "",
            f"{minutes}m" if minutes else "",
            f"{secs}s" if secs or not (days or hours or minutes) else "",
        ) if part
    )


def _flood_mode_label(config: dict) -> str:
    mode = str(config.get("mode", "mute") or "mute")
    if mode in {"tban", "tmute"}:
        return f"{mode} ({_fmt_flood_duration(config.get('mode_secs', 0))})"
    return mode


async def _skip_duplicate_flood_album(client, message: Message, chat_id: int) -> bool:
    """Count one media group once; if its first item was deleted, delete later items too."""
    album_id = getattr(message, "media_group_id", None)
    if not album_id:
        return False
    key = (chat_id, str(album_id))
    if key not in _FLOOD_ALBUMS:
        _FLOOD_ALBUMS[key] = False
        return False
    if _FLOOD_ALBUMS[key]:
        message_id = int(getattr(message, "id", getattr(message, "message_id", 0)) or 0)
        if message_id:
            try:
                await client.delete_messages(chat_id, message_id)
            except Exception:
                pass
    return True


_LINK_RE = re.compile(r"(https?://\S+|t\.me/\S+|@\w{4,}|www\.\S+)", re.IGNORECASE)
_ABUSE_WORDS = {
    "madarchod", "bhenchod", "bhosdike", "bsdk", "chutiya", "gandu", "randi",
    "mc", "bc", "harami", "kutta", "kamina", "fuck", "fucker", "motherfucker",
    "bitch", "asshole", "bastard", "slut", "whore",
}
_NSFW_WORDS = {"porn", "xxx", "hentai", "nudes", "sexvideo", "xnxx", "xvideos", "pornhub"}
_ABUSE_STATS: dict[int, int] = defaultdict(int)


# ---------------------------------------------------------------------------
# Anti-Flood
# ---------------------------------------------------------------------------
@app.on_message(filters.command("setflood") & filters.group & ~BANNED_USERS)
async def set_flood_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_restrict_members"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setflood 5</code> ᴏʀ <code>/setflood off</code></blockquote>",
        )
    arg = message.command[1].lower()
    if arg in ("off", "no", "0"):
        await set_flood_limit(chat_id, 0)
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('CHECK_CIRCLE')} <b>ᴄᴏɴsᴇᴄᴜᴛɪᴠᴇ ғʟᴏᴏᴅ ʟɪᴍɪᴛ ᴅɪsᴀʙʟᴇᴅ.</b> ᴛɪᴍᴇᴅ ʟɪᴍɪᴛ ᴜɴᴄʜᴀɴɢᴇᴅ.</blockquote>",
        )
    if not arg.isdigit() or int(arg) < 2:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ᴘʀᴏᴠɪᴅᴇ ᴀ ɴᴜᴍʙᴇʀ ≥ 2 ᴏʀ <code>off</code>.</blockquote>",
        )
    val = min(50, int(arg))
    await set_flood_limit(chat_id, val)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('SHIELD_CHECK')} <b>ᴀɴᴛɪ-ғʟᴏᴏᴅ sᴇᴛ ᴛᴏ:</b> <code>{val}</code> ᴄᴏɴsᴇᴄᴜᴛɪᴠᴇ ᴍᴇssᴀɢᴇs.</blockquote>",
    )


@app.on_message(filters.command("setfloodtimer") & filters.group & ~BANNED_USERS)
async def set_flood_timer_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_restrict_members"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setfloodtimer 5 10</code> ᴏʀ <code>/setfloodtimer off</code>\n"
            "ᴛʀɪɢɢᴇʀ ᴏɴ 5 ᴍᴇssᴀɢᴇs ʙʏ ᴏɴᴇ ᴍᴇᴍʙᴇʀ ɪɴ 10 sᴇᴄᴏɴᴅs; ʟɪᴍɪᴛs: 2–50 ᴍᴇssᴀɢᴇs, 2–60 sᴇᴄᴏɴᴅs.</blockquote>",
        )
    count_arg = message.command[1].lower()
    if count_arg in {"off", "no", "0"}:
        await set_flood_timer(chat_id, 0, 0)
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('CHECK_CIRCLE')} ᴛɪᴍᴇᴅ ᴀɴᴛɪ-ғʟᴏᴏᴅ ᴅɪsᴀʙʟᴇᴅ.</blockquote>",
        )
    if len(message.command) < 3 or not count_arg.isdigit() or not message.command[2].isdigit():
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ᴜsᴇ <code>/setfloodtimer 5 10</code> ᴏʀ <code>/setfloodtimer off</code>.</blockquote>",
        )
    count, seconds = int(count_arg), int(message.command[2])
    if not (2 <= count <= 50 and 2 <= seconds <= 60):
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ᴄᴏᴜɴᴛ ᴍᴜsᴛ ʙᴇ 2–50 ᴀɴᴅ ᴡɪɴᴅᴏᴡ 2–60 sᴇᴄᴏɴᴅs.</blockquote>",
        )
    await set_flood_timer(chat_id, count, seconds)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('SHIELD_CHECK')} ᴛɪᴍᴇᴅ ᴀɴᴛɪ-ғʟᴏᴏᴅ sᴇᴛ ᴛᴏ <code>{count}</code> ᴍᴇssᴀɢᴇs ɪɴ <code>{seconds}</code> sᴇᴄᴏɴᴅs.</blockquote>",
    )


@app.on_message(filters.command("setfloodmode") & filters.group & ~BANNED_USERS)
async def set_flood_mode_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_restrict_members"):
        return
    cfg = await get_flood_config(chat_id)
    if len(message.command) < 2:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴄᴜʀʀᴇɴᴛ:</b> <code>{esc(_flood_mode_label(cfg))}</code>\n"
            "<b>ᴏᴘᴛɪᴏɴs:</b> <code>mute</code>, <code>kick</code>, <code>ban</code>, "
            "<code>delete</code>, <code>tban</code>, <code>tmute</code>. Temporary modes need a duration, e.g. <code>/setfloodmode tmute 10m</code>.</blockquote>",
        )
    mode = message.command[1].lower()
    modes = {"mute", "kick", "ban", "delete", "tban", "tmute"}
    if mode not in modes:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ᴄʜᴏᴏsᴇ ᴏɴᴇ ᴏғ: <code>mute</code>, <code>kick</code>, "
            "<code>ban</code>, <code>delete</code>, <code>tban</code>, <code>tmute</code>.</blockquote>",
        )
    mode_secs = 0
    if mode in {"tban", "tmute"}:
        if len(message.command) < 3:
            return await mgmt_reply(
                message,
                f"<blockquote>{pe('INFO')} ᴘʀᴏᴠɪᴅᴇ ᴀ ᴅᴜʀᴀᴛɪᴏɴ, ᴇ.ɢ. <code>/setfloodmode {mode} 30m</code>.</blockquote>",
            )
        _until, mode_secs, _label = parse_time(message.command[2])
        if not mode_secs or mode_secs > 366 * 24 * 60 * 60:
            return await mgmt_reply(
                message,
                f"<blockquote>{pe('WARNING')} ᴜsᴇ ᴀ ᴠᴀʟɪᴅ ᴅᴜʀᴀᴛɪᴏɴ ᴜᴘ ᴛᴏ 366 ᴅᴀʏs, sᴜᴄʜ ᴀs <code>30m</code> ᴏʀ <code>2d</code>.</blockquote>",
            )
    await set_flood_mode(chat_id, mode, mode_secs)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>ғʟᴏᴏᴅ ᴍᴏᴅᴇ sᴇᴛ ᴛᴏ:</b> <code>{esc(_flood_mode_label({'mode': mode, 'mode_secs': mode_secs}))}</code></blockquote>",
    )


@app.on_message(filters.command("clearflood") & filters.group & ~BANNED_USERS)
async def clear_flood_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2 or message.command[1].lower() not in {"on", "off", "yes", "no", "true", "false", "1", "0"}:
        cfg = await get_flood_config(chat_id)
        state = "ᴏɴ" if cfg.get("clear") else "ᴏғғ"
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ғʟᴏᴏᴅ ᴍᴇssᴀɢᴇ ᴄʟᴇᴀɴᴜᴘ:</b> <code>{state}</code>\n"
            "ᴜsᴀɢᴇ: <code>/clearflood on</code> ᴏʀ <code>/clearflood off</code>.</blockquote>",
        )
    enabled = message.command[1].lower() in {"on", "yes", "true", "1"}
    await set_flood_clear(chat_id, enabled)
    state = "ᴇɴᴀʙʟᴇᴅ" if enabled else "ᴅɪsᴀʙʟᴇᴅ"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} ғʟᴏᴏᴅ ᴍᴇssᴀɢᴇ ᴄʟᴇᴀɴᴜᴘ {state}.</blockquote>",
    )


@app.on_message(filters.command("flood") & filters.group & ~BANNED_USERS)
async def flood_status_cmd(client, message: Message):
    cfg = await get_flood_config(message.chat.id)
    lim = int(cfg.get("limit", 0) or 0)
    timer_count = int(cfg.get("timer_count", 0) or 0)
    timer_secs = int(cfg.get("timer_secs", 0) or 0)
    limits = []
    if lim >= 2:
        limits.append(f"<code>{lim}</code> ᴄᴏɴsᴇᴄᴜᴛɪᴠᴇ")
    if timer_count >= 2 and timer_secs >= 2:
        limits.append(f"<code>{timer_count}/{timer_secs}s</code> ᴛɪᴍᴇᴅ")
    status = " · ".join(limits) if limits else "<code>ᴏғғ</code>"
    cleanup = "ᴏɴ" if cfg.get("clear") else "ᴏғғ"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('SHIELD_CHECK')} <b>ᴀɴᴛɪ-ғʟᴏᴏᴅ:</b> {status}\n"
        f"<b>ᴍᴏᴅᴇ:</b> <code>{esc(_flood_mode_label(cfg))}</code> · "
        f"<b>ᴄʟᴇᴀʀ ᴛʀɪɢɢᴇʀɪɴɢ ᴍᴇssᴀɢᴇs:</b> <code>{cleanup}</code></blockquote>",
    )


def _is_unlinked_channel_profile(chat_id: int, sender_chat_id: int, linked_chat_id=None) -> bool:
    """Return true only for a channel profile that is neither the group nor its linked channel."""
    try:
        sender_chat_id = int(sender_chat_id)
        return sender_chat_id != int(chat_id) and (
            linked_chat_id is None or sender_chat_id != int(linked_chat_id)
        )
    except (TypeError, ValueError):
        return False


@app.on_message(filters.command("antichannel") & filters.group & ~BANNED_USERS)
async def antichannel_cmd(client, message: Message):
    chat_id = message.chat.id
    settings = await get_chat_settings(chat_id)
    if len(message.command) < 2 or message.command[1].lower() not in {"on", "off"}:
        current = "ᴏɴ" if settings.get("antichannel") else "ᴏғғ"
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴀɴᴛɪ-ᴄʜᴀɴɴᴇʟ:</b> <code>{current}</code>\n"
            "ᴜsᴀɢᴇ: <code>/antichannel on</code> ᴏʀ <code>/antichannel off</code>. "
            "Linked channels and messages sent as this group are always exempt.</blockquote>",
        )
    if not await check_admin_and_bot(client, message, chat_id):
        return
    enabled = message.command[1].lower() == "on"
    if enabled and not await check_admin_and_bot(client, message, chat_id, "can_restrict_members"):
        return
    await set_chat_setting(chat_id, "antichannel", enabled)
    state = "ᴇɴᴀʙʟᴇᴅ" if enabled else "ᴅɪsᴀʙʟᴇᴅ"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} ᴀɴᴛɪ-ᴄʜᴀɴɴᴇʟ ᴘʀᴏᴛᴇᴄᴛɪᴏɴ {state}. "
        "Unlinked channel profiles that post as a channel will be banned.</blockquote>",
    )


# ---------------------------------------------------------------------------
# Simple On/Off Security Toggles
# ---------------------------------------------------------------------------
async def _toggle_bool_setting(client, message: Message, key: str, label: str):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2 or message.command[1].lower() not in ("on", "off"):
        s = await get_chat_settings(chat_id)
        cur = "ᴏɴ" if s.get(key) else "ᴏғғ"
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>{label}:</b> <code>{cur}</code>\n"
            f"<b>ᴜsᴀɢᴇ:</b> <code>/{message.command[0]} on</code> ᴏʀ <code>off</code></blockquote>",
        )
    state = message.command[1].lower() == "on"
    await set_chat_setting(chat_id, key, state)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('SHIELD_CHECK')} <b>{label} {'ᴇɴᴀʙʟᴇᴅ' if state else 'ᴅɪsᴀʙʟᴇᴅ'}.</b></blockquote>",
    )


@app.on_message(filters.command("biolink") & filters.group & ~BANNED_USERS)
async def biolink_cmd(client, message: Message):
    await _toggle_bool_setting(client, message, "biolink", "ʙɪᴏ-ʟɪɴᴋ ɢᴜᴀʀᴅ")


@app.on_message(filters.command(["biofree", "biounfree"]) & filters.group & ~BANNED_USERS)
async def biofree_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    user, _ = await extract_user_and_reason(client, message)
    if not user:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ ᴏʀ ᴘʀᴏᴠɪᴅᴇ ᴜsᴇʀɴᴀᴍᴇ/ɪᴅ.</blockquote>",
        )
    if message.command[0].lower() == "biofree":
        await add_to_setting_set(chat_id, "biofree", user.id)
        await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} {user_mention(user)} ᴇxᴇᴍᴘᴛᴇᴅ ғʀᴏᴍ ʙɪᴏ-ʟɪɴᴋ ᴄʜᴇᴄᴋ.</blockquote>")
    else:
        await remove_from_setting_set(chat_id, "biofree", user.id)
        await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} {user_mention(user)} ʀᴇᴍᴏᴠᴇᴅ ғʀᴏᴍ ʙɪᴏ-ғʀᴇᴇ ʟɪsᴛ.</blockquote>")


@app.on_message(filters.command("biofreelist") & filters.group & ~BANNED_USERS)
async def biofreelist_cmd(client, message: Message):
    s = await get_chat_settings(message.chat.id)
    ids = s.get("biofree") or []
    body = "\n".join(f"• <code>{u}</code>" for u in ids) if ids else "ɴᴏ ᴇxᴇᴍᴘᴛ ᴜsᴇʀs."
    await mgmt_reply(message, f"<blockquote>{pe('SHIELD_CHECK')} <b>ʙɪᴏ-ғʀᴇᴇ ᴜsᴇʀs ({len(ids)})</b>\n\n{body}</blockquote>")


@app.on_message(filters.command("antiedit") & filters.group & ~BANNED_USERS)
async def antiedit_cmd(client, message: Message):
    await _toggle_bool_setting(client, message, "antiedit", "ᴀɴᴛɪ-ᴇᴅɪᴛ")


@app.on_message(filters.command("abuse") & filters.group & ~BANNED_USERS)
async def abuse_cmd(client, message: Message):
    await _toggle_bool_setting(client, message, "abuse", "ᴀɴᴛɪ-ᴀʙᴜsᴇ ғɪʟᴛᴇʀ")


@app.on_message(filters.command("abusestats") & filters.group & ~BANNED_USERS)
async def abusestats_cmd(client, message: Message):
    cnt = _ABUSE_STATS.get(message.chat.id, 0)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHART_STATS')} <b>ᴀʙᴜsᴇ ᴍᴇssᴀɢᴇs ʙʟᴏᴄᴋᴇᴅ (ᴛʜɪs sᴇssɪᴏɴ):</b> <code>{cnt}</code></blockquote>",
    )


@app.on_message(filters.command("nsfw") & filters.group & ~BANNED_USERS)
async def nsfw_cmd(client, message: Message):
    await _toggle_bool_setting(client, message, "nsfw", "ɴsғᴡ ɢᴜᴀʀᴅ")


@app.on_message(filters.command(["nsfwfree", "nsfwunfree"]) & filters.group & ~BANNED_USERS)
async def nsfwfree_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    user, _ = await extract_user_and_reason(client, message)
    if not user:
        return await mgmt_reply(message, f"<blockquote>{pe('WARNING')} ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ ᴏʀ ᴘʀᴏᴠɪᴅᴇ ᴜsᴇʀɴᴀᴍᴇ/ɪᴅ.</blockquote>")
    if message.command[0].lower() == "nsfwfree":
        await add_to_setting_set(chat_id, "nsfwfree", user.id)
        await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} {user_mention(user)} ᴀᴅᴅᴇᴅ ᴛᴏ ɴsғᴡ-ғʀᴇᴇ ʟɪsᴛ.</blockquote>")
    else:
        await remove_from_setting_set(chat_id, "nsfwfree", user.id)
        await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} {user_mention(user)} ʀᴇᴍᴏᴠᴇᴅ ғʀᴏᴍ ɴsғᴡ-ғʀᴇᴇ ʟɪsᴛ.</blockquote>")


@app.on_message(filters.command("nsfwlist") & filters.group & ~BANNED_USERS)
async def nsfwlist_cmd(client, message: Message):
    s = await get_chat_settings(message.chat.id)
    ids = s.get("nsfwfree") or []
    body = "\n".join(f"• <code>{u}</code>" for u in ids) if ids else "ɴᴏ ᴇxᴇᴍᴘᴛ ᴜsᴇʀs."
    await mgmt_reply(message, f"<blockquote>{pe('SHIELD_CHECK')} <b>ɴsғᴡ-ғʀᴇᴇ ᴜsᴇʀs ({len(ids)})</b>\n\n{body}</blockquote>")


@app.on_message(filters.command(["autodemote", "setautodemote"]) & filters.group & ~BANNED_USERS)
async def autodemote_cmd(client, message: Message):
    await _toggle_bool_setting(client, message, "autodemote", "ᴀᴜᴛᴏ-ᴅᴇᴍᴏᴛᴇ ᴘʀᴏᴛᴇᴄᴛɪᴏɴ")


@app.on_message(filters.command("cleanblue") & filters.group & ~BANNED_USERS)
async def cleanblue_cmd(client, message: Message):
    await _toggle_bool_setting(client, message, "cleanblue", "ʙʟᴜᴇᴛᴇxᴛ ᴄʟᴇᴀɴᴇʀ")


@app.on_message(filters.command(["ignoreblue", "unignoreblue"]) & filters.group & ~BANNED_USERS)
async def ignoreblue_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_delete_messages"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/{message.command[0]} play</code></blockquote>")
    cmd_word = message.command[1].lstrip("/").lower()
    if message.command[0].lower() == "ignoreblue":
        await add_to_setting_set(chat_id, "ignoreblue", cmd_word)
        await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} ɪɢɴᴏʀɪɴɢ <code>/{esc(cmd_word)}</code> ɪɴ ʙʟᴜᴇᴛᴇxᴛ ᴄʟᴇᴀɴᴇʀ.</blockquote>")
    else:
        await remove_from_setting_set(chat_id, "ignoreblue", cmd_word)
        await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} sᴛᴏᴘᴘᴇᴅ ɪɢɴᴏʀɪɴɢ <code>/{esc(cmd_word)}</code>.</blockquote>")


@app.on_message(filters.command("listblue") & filters.group & ~BANNED_USERS)
async def listblue_cmd(client, message: Message):
    s = await get_chat_settings(message.chat.id)
    cmds = s.get("ignoreblue") or []
    body = ", ".join(f"<code>/{esc(c)}</code>" for c in cmds) if cmds else "ɴᴏɴᴇ"
    await mgmt_reply(
        message,
        f"<blockquote>{pe('INFO')} <b>ʙʟᴜᴇᴛᴇxᴛ ᴄʟᴇᴀɴᴇʀ:</b> <code>{'ᴏɴ' if s.get('cleanblue') else 'ᴏғғ'}</code>\n"
        f"<b>ɪɢɴᴏʀᴇᴅ:</b> {body}</blockquote>",
    )


# ---------------------------------------------------------------------------
# Lockdown & Anti-Banall Trap
# ---------------------------------------------------------------------------
async def _set_lockdown(client, chat_id: int, state: bool) -> None:
    await set_chat_setting(chat_id, "lockdown", state)
    perms = (
        ChatPermissions()
        if state
        else ChatPermissions(
            can_send_messages=True,
            can_send_media_messages=True,
            can_send_polls=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True,
            can_invite_users=True,
        )
    )
    try:
        await client.set_chat_permissions(chat_id, perms)
    except Exception:
        pass


@app.on_message(filters.command("lockdown") & filters.group & ~BANNED_USERS)
async def lockdown_cmd(client, message: Message):
    chat_id = message.chat.id
    if not message.from_user or not await is_user_owner(client, chat_id, message.from_user.id):
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('LOCK')} ᴏɴʟʏ ᴛʜᴇ ɢʀᴏᴜᴘ ᴏᴡɴᴇʀ ᴏʀ ʙᴏᴛ sᴜᴅᴏ ᴄᴀɴ ᴛᴏɢɢʟᴇ ʟᴏᴄᴋᴅᴏᴡɴ.</blockquote>",
        )
    if len(message.command) < 2 or message.command[1].lower() not in ("on", "off"):
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/lockdown on</code> ᴏʀ <code>off</code></blockquote>")
    state = message.command[1].lower() == "on"
    await _set_lockdown(client, chat_id, state)
    icon = pe("LOCK") if state else pe("UNLOCK")
    await mgmt_reply(
        message,
        f"<blockquote>{icon} <b>ɢʀᴏᴜᴘ ʟᴏᴄᴋᴅᴏᴡɴ {'ᴀᴄᴛɪᴠᴀᴛᴇᴅ' if state else 'ʟɪғᴛᴇᴅ'}.</b></blockquote>",
    )


async def _apply_flood_action(
    client, message: Message, chat_id: int, user_id: int, config: dict, message_ids: set[int]
) -> tuple[str | None, bool]:
    """Apply the configured flood response and optionally remove triggering messages."""
    mode = str(config.get("mode", "mute") or "mute").lower()
    mode_secs = int(config.get("mode_secs", 0) or 0)
    action = None
    if mode != "delete":
        try:
            if mode in {"ban", "tban"}:
                kwargs = {}
                if mode == "tban":
                    kwargs["until_date"] = datetime.now(timezone.utc) + timedelta(
                        seconds=max(35, mode_secs)
                    )
                await client.ban_chat_member(chat_id, user_id, **kwargs)
                action = "ᴛᴇᴍᴘᴏʀᴀʀɪʟʏ ʙᴀɴɴᴇᴅ" if mode == "tban" else "ʙᴀɴɴᴇᴅ"
            elif mode == "kick":
                await client.ban_chat_member(chat_id, user_id)
                await client.unban_chat_member(chat_id, user_id)
                action = "ᴋɪᴄᴋᴇᴅ"
            elif mode in {"mute", "tmute"}:
                kwargs = {}
                if mode == "tmute":
                    kwargs["until_date"] = datetime.now(timezone.utc) + timedelta(
                        seconds=max(35, mode_secs)
                    )
                await client.restrict_chat_member(chat_id, user_id, ChatPermissions(), **kwargs)
                action = "ᴛᴇᴍᴘᴏʀᴀʀɪʟʏ ᴍᴜᴛᴇᴅ" if mode == "tmute" else "ᴍᴜᴛᴇᴅ"
        except Exception:
            action = None

    deleted = False
    if mode == "delete" or config.get("clear"):
        message_id = int(getattr(message, "id", getattr(message, "message_id", 0)) or 0)
        ids_to_delete = sorted(set(message_ids) | ({message_id} if message_id else set()))
        if ids_to_delete:
            try:
                await client.delete_messages(chat_id, ids_to_delete)
                deleted = True
            except Exception:
                pass

    if action or mode == "delete":
        details = action or ("ᴛʀɪɢɢᴇʀ ᴍᴇssᴀɢᴇs ᴅᴇʟᴇᴛᴇᴅ" if deleted else "ғʟᴏᴏᴅ ᴅᴇᴛᴇᴄᴛᴇᴅ")
        if deleted and action:
            details += " · ᴛʀɪɢɢᴇʀ ᴍᴇssᴀɢᴇs ᴄʟᴇᴀʀᴇᴅ"
        try:
            await mgmt_reply(
                message,
                f"<blockquote>{pe('WARNING')} <b>ᴀɴᴛɪ-ғʟᴏᴏᴅ</b> — "
                f"{user_mention(message.from_user)} ᴡᴀs <b>{details}</b> ғᴏʀ ғʟᴏᴏᴅɪɴɢ.</blockquote>",
            )
        except Exception:
            pass
    return action, deleted


# Run before the generic edit/security watchers so sender-chat posts can be
# handled even though they have no ``from_user``.
@app.on_message(filters.group & ~filters.service, group=14)
async def antichannel_watcher(client, message: Message):
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat is None:
        return
    chat_id = int(message.chat.id)
    settings = await get_chat_settings(chat_id)
    if not settings.get("antichannel"):
        return
    try:
        chat = await client.get_chat(chat_id)
    except Exception as exc:
        logger.warning("Anti-channel could not inspect group %s (%s)", chat_id, type(exc).__name__)
        return
    linked_chat_id = getattr(getattr(chat, "linked_chat", None), "id", None)
    if not _is_unlinked_channel_profile(chat_id, getattr(sender_chat, "id", None), linked_chat_id):
        return

    ban_sender_chat = getattr(client, "ban_chat_sender_chat", None)
    if not callable(ban_sender_chat):
        logger.warning("Anti-channel is enabled but the client cannot ban sender chats")
        try:
            await message.delete()
        except Exception:
            pass
        return
    banned = False
    try:
        await ban_sender_chat(chat_id, int(sender_chat.id))
        banned = True
    except Exception as exc:
        logger.warning("Could not ban sender channel in group %s (%s)", chat_id, type(exc).__name__)
    try:
        await message.delete()
    except Exception:
        pass
    title = esc(getattr(sender_chat, "title", None) or "channel profile")
    result = "banned" if banned else "could not be banned; its message was removed"
    alert = f"<blockquote>{pe('WARNING')} <b>ᴀɴᴛɪ-ᴄʜᴀɴɴᴇʟ</b> — {result}: <b>{title}</b> (<code>{int(sender_chat.id)}</code>).</blockquote>"
    await log_mgmt_action(client, chat_id, alert)


# ---------------------------------------------------------------------------
# Unified Live Security Watchers
# ---------------------------------------------------------------------------
@app.on_edited_message(filters.group & ~filters.service, group=18)
async def antiedit_watcher(client, message: Message):
    if not message.from_user:
        return
    chat_id = message.chat.id
    s = await get_chat_settings(chat_id)
    if s.get("guardian_on"):
        # Guardian owns edit deletion while enabled so its permit list and timer
        # are applied once, without the legacy anti-edit path racing it.
        return
    if not s.get("antiedit"):
        return
    if await is_user_admin(client, chat_id, message.from_user.id):
        return
    if await is_approved(chat_id, message.from_user.id):
        return
    delay = max(0, int(s.get("antieditdelay", 0) or 0))
    if delay:
        await schedule_message_deletion(client, chat_id, message.id, delay)
        return
    try:
        await message.delete()
    except Exception:
        pass


@app.on_message(filters.group & ~filters.service, group=19)
async def security_watcher(client, message: Message):
    if not message.from_user:
        return
    chat_id = message.chat.id
    uid = message.from_user.id
    text = (message.text or message.caption or "").strip()
    s = await get_chat_settings(chat_id)

    # 1. Anti-Banall Trap & gcfree
    if text:
        if re.search(r"(?i)\bgc\s?free\b", text):
            if await is_user_owner(client, chat_id, uid):
                await _set_lockdown(client, chat_id, False)
                await mgmt_reply(
                    message,
                    f"<blockquote>{pe('UNLOCK')} <b>ʟᴏᴄᴋᴅᴏᴡɴ ʟɪғᴛᴇᴅ</b> — ᴍᴇssᴀɢɪɴɢ ʀᴇsᴛᴏʀᴇᴅ.</blockquote>",
                )
            return
        if re.search(r"(?i)\bban\s?all\b", text):
            if not await is_user_owner(client, chat_id, uid):
                try:
                    await message.delete()
                except Exception:
                    pass
                await _set_lockdown(client, chat_id, True)
                # Demote non-owner admins if bot has promote rights
                try:
                    me = await client.get_me()
                    async for m in client.get_chat_members(chat_id, filter=ChatMembersFilter.ADMINISTRATORS):
                        if m.user.id == me.id or await is_user_owner(client, chat_id, m.user.id):
                            continue
                        try:
                            await client.promote_chat_member(chat_id, m.user.id, privileges=ChatPrivileges())
                        except Exception:
                            pass
                except Exception:
                    pass
                alert = (
                    f"<blockquote>{pe('WARNING')} <b>ᴀɴᴛɪ-ʙᴀɴᴀʟʟ ʟᴏᴄᴋᴅᴏᴡɴ ᴛʀɪɢɢᴇʀᴇᴅ</b>\n"
                    f"{pe('USER')} <b>ᴛʀɪɢɢᴇʀᴇᴅ ʙʏ:</b> {user_mention(message.from_user)}\n"
                    f"ᴜsᴇ <code>gcfree</code> (ᴏᴡɴᴇʀ/sᴜᴅᴏ) ᴛᴏ ʀᴇsᴛᴏʀᴇ ᴛʜᴇ ɢʀᴏᴜᴘ.</blockquote>"
                )
                await mgmt_reply(message, alert)
                await log_mgmt_action(client, chat_id, alert)
                return

    # Skip further checks for admins & approved users
    if await is_user_admin(client, chat_id, uid) or await is_approved(chat_id, uid):
        return

    # 2. Active Lockdown Watcher
    if s.get("lockdown"):
        try:
            await message.delete()
        except Exception:
            pass
        return

    # 3. Bluetext Cleaner
    if s.get("cleanblue") and text.startswith("/"):
        cmd_word = text.split()[0].lstrip("/").split("@")[0].lower()
        ignored = s.get("ignoreblue") or []
        if cmd_word not in ignored:
            try:
                await message.delete()
            except Exception:
                pass

    # 4. Anti-Abuse & NSFW keyword check
    if text:
        words_set = set(re.findall(r"[a-zA-Z0-9]+", text.lower()))
        if s.get("abuse") and (words_set & _ABUSE_WORDS):
            try:
                await message.delete()
                _ABUSE_STATS[chat_id] += 1
            except Exception:
                pass
            return
        if s.get("nsfw") and uid not in (s.get("nsfwfree") or []) and (words_set & _NSFW_WORDS):
            try:
                await message.delete()
            except Exception:
                pass
            return

    # 5. Bio-Link Guard (cached 10 min per user)
    if s.get("biolink") and uid not in (s.get("biofree") or []):
        now = time.time()
        cached = _BIO_CACHE.get(uid)
        if cached and now - cached[1] < 600:
            has_link = cached[0]
        else:
            has_link = False
            try:
                full_chat = await client.get_chat(uid)
                bio = getattr(full_chat, "bio", "") or ""
                has_link = bool(_LINK_RE.search(bio))
            except Exception:
                has_link = False
            _BIO_CACHE[uid] = (has_link, now)
        if has_link:
            try:
                await message.delete()
            except Exception:
                pass
            return

    # 6. Anti-Flood
    fcfg = await get_flood_config(chat_id)
    limit = int(fcfg.get("limit", 0) or 0)
    timer_count = int(fcfg.get("timer_count", 0) or 0)
    timer_secs = int(fcfg.get("timer_secs", 0) or 0)
    timed_flood_enabled = 2 <= timer_count <= 50 and 2 <= timer_secs <= 60
    window_key = (chat_id, uid)
    if limit < 2:
        _FLOOD_STATE.pop(chat_id, None)
        _FLOOD_STREAK_IDS.pop(chat_id, None)
    if not timed_flood_enabled:
        _FLOOD_WINDOWS.pop(window_key, None)
        _FLOOD_WINDOW_IDS.pop(window_key, None)
    if limit < 2 and not timed_flood_enabled:
        return
    if await _skip_duplicate_flood_album(client, message, chat_id):
        return
    now = time.monotonic()
    flooded = False
    flood_message_ids: set[int] = set()
    message_id = int(getattr(message, "id", getattr(message, "message_id", 0)) or 0)

    if limit >= 2:
        previous = _FLOOD_STATE.get(chat_id)
        continuing = bool(previous and previous[0] == uid and now - previous[2] < 10)
        current = (uid, previous[1] + 1, now) if continuing else (uid, 1, now)
        _FLOOD_STATE[chat_id] = current
        streak_ids = _record_flood_streak_ids(chat_id, uid, now, message_id, continuing)
        if current[1] >= limit:
            flooded = True
            flood_message_ids.update(streak_ids)
    else:
        _FLOOD_STATE.pop(chat_id, None)
        _FLOOD_STREAK_IDS.pop(chat_id, None)

    if 2 <= timer_count <= 50 and 2 <= timer_secs <= 60:
        timed_count = _record_flood_window(window_key, now, timer_secs)
        timed_ids = _record_flood_message_ids(window_key, now, timer_secs, message_id)
        if timed_count >= timer_count:
            flooded = True
            flood_message_ids.update(timed_ids)
    else:
        _FLOOD_WINDOWS.pop(window_key, None)
        _FLOOD_WINDOW_IDS.pop(window_key, None)

    if flooded:
        _FLOOD_STATE.pop(chat_id, None)
        _FLOOD_STREAK_IDS.pop(chat_id, None)
        _FLOOD_WINDOWS.pop(window_key, None)
        _FLOOD_WINDOW_IDS.pop(window_key, None)
        _action, deleted = await _apply_flood_action(
            client, message, chat_id, uid, fcfg, flood_message_ids
        )
        album_id = getattr(message, "media_group_id", None)
        if album_id:
            _FLOOD_ALBUMS[(chat_id, str(album_id))] = deleted

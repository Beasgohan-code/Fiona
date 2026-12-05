"""Nyxa group feature access controls shared by Music and Collection modules."""

from __future__ import annotations

import logging

from pyrogram import filters
try:
    from pyrogram import StopPropagation
except ImportError:  # pragma: no cover - older Pyrogram layouts
    from pyrogram.dispatcher import StopPropagation
from pyrogram.types import CallbackQuery, Message

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.manage_db import get_chat_settings, set_chat_setting
from AoiMusic.utils.manage_helpers import is_user_admin, mgmt_reply
from AoiMusic.utils.premium_emoji import pe
from AoiMusic.utils.rich_msg import edit_rich, rich_button, rich_button_row, rich_heading, send_rich

logger = logging.getLogger(__name__)

_ACCESS_MODES = ("everyone", "admins", "off")
_ACCESS_LABELS = {
    "everyone": "Everyone",
    "admins": "Admins only",
    "off": "Disabled",
}
_FEATURES = {
    "music": ("music_access", "Music playback"),
    "collection": ("collection_access", "Character collection"),
    "economy": ("economy_access", "Wallet & rewards"),
}

MUSIC_GROUP_COMMANDS = frozenset({
    "play", "vplay", "playforce", "vplayforce", "stream", "cstream",
    "streamforce", "cstreamforce", "live", "playlist", "playplaylist",
    "vplayplaylist", "deleteplaylist", "delplaylist", "addplaylist",
    "queue", "cqueue", "cplayer", "playing", "cplaying", "player",
    "skip", "cskip", "pause", "cpause", "resume", "cresume",
    "resumequeue", "end", "stop", "cstop", "cend", "seek", "seekback",
    "loop", "cloop", "shuffle", "cshuffle", "playmode", "channelplay",
    "cplay", "cvplay", "cplayforce", "cvplayforce", "instantplay",
    "streammode", "voteskip", "autoplay", "cautoplay", "radio",
    "streamstation", "radioplayforce", "cradio", "lyrics", "lyricson",
    "lyricsenable", "lyricsoff", "lyricsdisable", "lyricsstatus", "lyricsget",
    "lyricsfind", "lyricslang", "lyricslanguage", "hot", "topplayed", "song",
    "video", "auth", "unauth", "authusers", "videolimit", "vcmute", "vcunmute",
})
COLLECTION_GROUP_COMMANDS = frozenset({
    "waifu", "guess", "protecc", "collect", "grab", "hunt", "summon",
    "hclaim", "claim", "harem", "collection", "claimlist", "wishlist", "wish",
    "unwish", "search", "sips", "profile", "me", "hstats", "rank", "top",
    "rarity", "rarities", "auction", "bid", "auctionlist", "auction_list",
    "auctions", "mybids", "cancelauction", "cancel_auction", "auctioncancel",
    "auctionhistory", "auctionlog", "auctionstats", "auctionsummary",
    "collectionvalue", "colvalue", "haremvalue", "fuse", "trade", "gift",
    "sell", "sellall", "history", "milestones", "sets", "setlist",
    "achievements", "ach", "badges", "pincharacter", "hpin", "unpincharacter",
    "hunpin", "pinnedcharacters", "pinlist", "fav", "hmode", "redeem",
    "checkspawn",
})
ECONOMY_GROUP_COMMANDS = frozenset({
    "balance", "bal", "daily", "dailygift", "streak", "weekly", "spin",
    "jackpot", "flip", "bank", "quests", "pay", "exchange", "exch",
    "shop", "hshop", "hshopmenu", "market", "inv", "inventory", "bomb",
    "steal", "skipticket", "refer", "referral", "reftop", "bio", "biobonus",
    "pinfo", "buypremium", "premium", "unpremium",
})
_ALL_GATED_COMMANDS = MUSIC_GROUP_COMMANDS | COLLECTION_GROUP_COMMANDS | ECONOMY_GROUP_COMMANDS


def _normalize_mode(value: object) -> str:
    mode = str(value or "everyone").strip().lower()
    return mode if mode in _ACCESS_MODES else "everyone"


def _groupconfig_body(chat_id: int, title: str, settings: dict) -> str:
    lines = [
        rich_heading(f"{pe('SETTINGS')} Nyxa group controls", level=4),
        f"<p><b>{_escape(title)}</b> · <code>{chat_id}</code></p>",
        "<p>Tap a feature to cycle <code>Everyone → Admins only → Disabled</code>.</p>",
    ]
    for key, (field, label) in _FEATURES.items():
        mode = _normalize_mode(settings.get(field))
        next_mode = _ACCESS_MODES[(_ACCESS_MODES.index(mode) + 1) % len(_ACCESS_MODES)]
        lines.append(
            rich_button_row(
                rich_button(
                    f"{label}: {_ACCESS_LABELS[mode]} · next {_ACCESS_LABELS[next_mode]}",
                    callback_data=f"nyxa_groupcfg:cycle:{key}:{chat_id}",
                    style="primary",
                    emoji="SETTINGS",
                )
            )
        )
    lines.append(
        rich_button_row(
            rich_button(
                "Collection language",
                callback_data="open_group_settings",
                style="primary",
                emoji="GLOBE_LANG",
            ),
            rich_button(
                "Music language",
                callback_data="LG",
                style="primary",
                emoji="GLOBE_LANG",
            ),
        )
    )
    lines.append(
        rich_button_row(
            rich_button(
                "Group management guide",
                callback_data="grouphelp:open",
                style="primary",
                emoji="HELP_SUPPORT",
            )
        )
    )
    return "".join(lines)


def _escape(value: object) -> str:
    import html

    return html.escape(str(value or "Group"))


def _command_name(message: Message) -> str:
    text = str(getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
    parts = text.split()
    if not parts:
        return ""
    first = parts[0]
    if first.lower() == "nyxa":
        if len(parts) < 2:
            return ""
        return parts[1].split("@", 1)[0].lower()
    if first[0] in "/.!?,; -+*":
        return first[1:].split("@", 1)[0].lower()
    command = getattr(message, "command", None) or []
    if command:
        return str(command[0]).split("@", 1)[0].lower()
    return ""


def _matches_gated_command(_, __, message: Message) -> bool:
    return _feature_for_command(_command_name(message)) is not None


def _feature_for_command(command: str) -> str | None:
    if command in MUSIC_GROUP_COMMANDS:
        return "music"
    if command in ECONOMY_GROUP_COMMANDS:
        return "economy"
    if command in COLLECTION_GROUP_COMMANDS:
        return "collection"
    return None


@app.on_message(filters.command("groupconfig") & filters.group & ~BANNED_USERS)
async def groupconfig_command(client, message: Message):
    user_id = getattr(getattr(message, "from_user", None), "id", 0)
    chat_id = int(message.chat.id)
    try:
        allowed = await is_user_admin(client, chat_id, user_id)
    except Exception:
        allowed = False
    if not allowed:
        return await mgmt_reply(
            message,
            f"{pe('LOCK')} <b>Only this group's administrators can change Nyxa settings.</b>",
        )
    try:
        settings = await get_chat_settings(chat_id)
    except Exception as exc:
        logger.warning("Group settings read failed for %s (%s)", chat_id, type(exc).__name__)
        return await mgmt_reply(
            message,
            f"{pe('WARNING')} <b>Settings are temporarily unavailable.</b> Try again shortly; nothing was changed.",
        )
    body = _groupconfig_body(chat_id, message.chat.title, settings)
    mid = await send_rich(chat_id, body, reply_to=message.id)
    if not mid:
        await mgmt_reply(message, "Group settings couldn't be displayed. Please retry /groupconfig.")
    return mid


@app.on_callback_query(filters.regex(r"^nyxa_groupcfg:cycle:(music|collection|economy):(-?\d+)$"))
async def groupconfig_callback(client, query: CallbackQuery):
    match = query.matches[0]
    feature, raw_chat_id = match.group(1), match.group(2)
    chat = getattr(getattr(query, "message", None), "chat", None)
    chat_id = int(raw_chat_id)
    if chat is None or int(chat.id) != chat_id or chat_id >= 0:
        return await query.answer("This group settings button is no longer valid.", show_alert=True)
    user_id = getattr(getattr(query, "from_user", None), "id", 0)
    try:
        if not await is_user_admin(client, chat_id, user_id):
            return await query.answer("Only this group's administrators can change these settings.", show_alert=True)
        settings = await get_chat_settings(chat_id)
        field, label = _FEATURES[feature]
        current = _normalize_mode(settings.get(field))
        next_mode = _ACCESS_MODES[(_ACCESS_MODES.index(current) + 1) % len(_ACCESS_MODES)]
        await set_chat_setting(chat_id, field, next_mode)
        settings[field] = next_mode
        await edit_rich(chat_id, query.message.id, _groupconfig_body(chat_id, chat.title, settings))
        await query.answer(f"{label}: {_ACCESS_LABELS[next_mode]}.")
    except Exception as exc:
        logger.warning("Group settings update failed for %s (%s)", chat_id, type(exc).__name__)
        await query.answer("Settings could not be saved. Please retry; the previous value is unchanged.", show_alert=True)


@app.on_message(filters.group & filters.create(_matches_gated_command) & ~BANNED_USERS, group=-100)
async def enforce_group_feature_access(client, message: Message):
    command = _command_name(message)
    feature = _feature_for_command(command)
    if feature is None:
        return
    chat_id = int(message.chat.id)
    try:
        settings = await get_chat_settings(chat_id)
    except Exception as exc:
        logger.warning("Group access settings unreadable for %s (%s)", chat_id, type(exc).__name__)
        await mgmt_reply(message, f"{pe('WARNING')} Nyxa can't verify this group's access settings right now. Please retry shortly.")
        raise StopPropagation

    field, label = _FEATURES[feature]
    mode = _normalize_mode(settings.get(field))
    if mode == "off":
        await mgmt_reply(
            message,
            f"{pe('LOCK')} <b>{label} is disabled in this group.</b> An administrator can change this with <code>/groupconfig</code>.",
        )
        raise StopPropagation
    if mode == "admins":
        user_id = getattr(getattr(message, "from_user", None), "id", 0)
        anonymous_admin = getattr(getattr(message, "sender_chat", None), "id", None) == chat_id
        try:
            allowed = anonymous_admin or await is_user_admin(client, chat_id, user_id)
        except Exception:
            allowed = False
        if not allowed:
            await mgmt_reply(
                message,
                f"{pe('LOCK')} <b>{label} is limited to group administrators.</b> Ask an admin to run <code>/groupconfig</code>.",
            )
            raise StopPropagation

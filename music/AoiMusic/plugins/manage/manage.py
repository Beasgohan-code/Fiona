"""
Unified group control panel (/manage).

One tap-through surface for every group's day-to-day settings: welcome &
goodbye, anti-flood, anti-edit, anti-abuse, NSFW and bio-link guards,
auto-demote, bluetext cleaner and emergency lockdown.

Design bar: clean minimal cards (AoiMusic.utils.manage_ui) — airier text,
fewer buttons, short label · value lines. This panel is ADDITIVE ONLY: each
toggle reads and writes the exact same keys the individual commands use
(welcome doc via get_welcome/update_welcome; chat settings via
get_chat_settings/set_chat_setting; flood doc via get_flood_config/
set_flood_limit/set_flood_mode/set_flood_timer/set_flood_clear). The timed-window
fields are optional and default off, and flood response settings use the existing collection.
"""

from __future__ import annotations


from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import (
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardMarkup,
    Message,
)

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.manage_db import (
    get_chat_settings,
    get_flood_config,
    get_welcome,
    set_chat_setting,
    set_flood_clear,
    set_flood_limit,
    set_flood_mode,
    set_flood_timer,
    update_welcome,
)
from AoiMusic.utils.manage_helpers import (
    NO_PREVIEW,
    check_admin_and_bot,
    has_admin_perm,
    is_user_admin,
    is_user_owner,
    mgmt_reply,
)
from AoiMusic.utils.manage_ui import card, kv, pill
from AoiMusic.utils.premium_emoji import pbtn, pe

__MODULE__ = "Manage"
__HELP__ = f"""
{pe('SETTINGS')} <b>ᴜɴɪғɪᴇᴅ ɢʀᴏᴜᴘ ᴄᴏɴᴛʀᴏʟ</b>

<code>/manage</code> — Open the control panel in this group
Tap a section (Welcome / Moderation / Security), then tap a toggle.
Every change applies instantly and matches the command equivalents.
Lockdown requires the group owner or bot sudo.
"""

# key -> (page, admin perm required, store)
_TOGGLES = {
    "welcome_on": ("welcome", "can_change_info", "welcome"),
    "goodbye_on": ("welcome", "can_change_info", "welcome"),
    "clean_welcome": ("welcome", "can_change_info", "welcome"),
    "clean_goodbye": ("welcome", "can_change_info", "welcome"),
    "clean_service": ("welcome", "can_change_info", "welcome"),
    "welcome_mute": ("welcome", "can_change_info", "welcome"),
    "antiedit": ("security", "can_delete_messages", "settings"),
    "abuse": ("security", "can_delete_messages", "settings"),
    "nsfw": ("security", "can_delete_messages", "settings"),
    "biolink": ("security", "can_delete_messages", "settings"),
    "autodemote": ("moderation", "can_delete_messages", "settings"),
    "cleanblue": ("moderation", "can_delete_messages", "settings"),
}

_TOGGLE_LABELS = {
    "welcome_on": "Welcome",
    "goodbye_on": "Goodbye",
    "clean_welcome": "Clean welcome",
    "clean_goodbye": "Clean goodbye",
    "clean_service": "Clean service",
    "welcome_mute": "Mute welcome",
    "antiedit": "Anti-edit",
    "abuse": "Anti-abuse",
    "nsfw": "NSFW guard",
    "biolink": "Bio-link",
    "autodemote": "Auto-demote",
    "cleanblue": "Bluetext",
}

_FLOOD_STEPS = (0, 5, 10, 20)
_FLOOD_TIMER_STEPS = ((0, 0), (5, 10), (10, 10), (20, 10))
_FLOOD_MODES = ("mute", "kick", "ban")


async def _load(chat_id: int):
    settings = await get_chat_settings(chat_id)
    welcome = await get_welcome(chat_id)
    flood = await get_flood_config(chat_id)
    return settings, welcome, flood


def _format_flood_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, remainder = divmod(seconds, 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes, secs = divmod(remainder, 60)
    parts = [
        f"{value}{unit}"
        for value, unit in ((days, "d"), (hours, "h"), (minutes, "m"), (secs, "s"))
        if value
    ]
    return " ".join(parts) or "0s"


def _flood_mode_label(flood) -> str:
    mode = str(flood.get("mode", "mute") or "mute")
    if mode in {"tban", "tmute"}:
        return f"{mode} {_format_flood_duration(flood.get('mode_secs', 0))}"
    return mode


def _flood_label(flood) -> str:
    limit = int(flood.get("limit", 0) or 0)
    timer_count = int(flood.get("timer_count", 0) or 0)
    timer_secs = int(flood.get("timer_secs", 0) or 0)
    limits = []
    if limit >= 2:
        limits.append(f"{limit} consecutive")
    if timer_count >= 2 and timer_secs >= 2:
        limits.append(f"{timer_count}/{timer_secs}s")
    if not limits:
        return "ᴏғғ"
    clear = " · clear messages" if flood.get("clear") else ""
    return f"{' + '.join(limits)} · {_flood_mode_label(flood)}{clear}"


def _overview_lines(settings, welcome, flood):
    return [
        kv("Welcome", pill(welcome.get("welcome_on"))),
        kv("Goodbye", pill(welcome.get("goodbye_on"))),
        kv("Clean welcome", pill(welcome.get("clean_welcome"))),
        kv("Clean goodbye", pill(welcome.get("clean_goodbye"))),
        kv("Clean service", pill(welcome.get("clean_service"))),
        kv("Mute welcome", pill(welcome.get("welcome_mute"))),
        "",
        kv("Anti-edit", pill(settings.get("antiedit"))),
        kv("Anti-abuse", pill(settings.get("abuse"))),
        kv("NSFW guard", pill(settings.get("nsfw"))),
        kv("Bio-link", pill(settings.get("biolink"))),
        "",
        kv("Auto-demote", pill(settings.get("autodemote"))),
        kv("Bluetext", pill(settings.get("cleanblue"))),
        kv("Flood", _flood_label(flood)),
        kv("Lockdown", pill(settings.get("lockdown"))),
    ]


def _toggle_button(key: str, state: bool):
    return pbtn(
        f"{_TOGGLE_LABELS[key]} · {pill(state)}",
        emoji="SETTINGS",
        style="SUCCESS" if state else "DANGER",
        callback_data=f"mgmt:tgl:{key}",
    )


def _two_per_row(buttons):
    rows = []
    for i in range(0, len(buttons), 2):
        rows.append(buttons[i:i + 2])
    return rows


def _nav_rows(page: str):
    if page == "home":
        return [
            [pbtn("Welcome", emoji="SETTINGS", style="PRIMARY", callback_data="mgmt:welcome"),
             pbtn("Security", emoji="SHIELD_CHECK", style="PRIMARY", callback_data="mgmt:security")],
            [pbtn("Moderation", emoji="BAN_BLOCK", style="PRIMARY", callback_data="mgmt:moderation")],
            [pbtn("Refresh", emoji="REFRESH", style="SUCCESS", callback_data="mgmt:refresh")],
        ]
    return [
        [pbtn("◀ Back", emoji="BACK_ARROW", style="PRIMARY", callback_data="mgmt:home"),
         pbtn("Refresh", emoji="REFRESH", style="SUCCESS", callback_data=f"mgmt:{page}")],
    ]


def _toggle_page_markup(keys, states, page: str):
    buttons = [_toggle_button(key, states[key]) for key in keys]
    rows = _two_per_row(buttons)
    rows.extend(_nav_rows(page))
    return InlineKeyboardMarkup(rows)


def _home_markup():
    return InlineKeyboardMarkup(_nav_rows("home"))


def _moderation_markup(settings, flood):
    lim = int(flood.get("limit", 0) or 0)
    mode = _flood_mode_label(flood)
    rows = _two_per_row([
        _toggle_button("autodemote", bool(settings.get("autodemote"))),
        _toggle_button("cleanblue", bool(settings.get("cleanblue"))),
    ])
    timer_count = int(flood.get("timer_count", 0) or 0)
    timer_secs = int(flood.get("timer_secs", 0) or 0)
    rows.append([
        pbtn(f"Flood · {lim or 'off'}", emoji="SHIELD_CHECK", style="PRIMARY", callback_data="mgmt:flood"),
        pbtn(f"Mode · {mode}", emoji="SETTINGS", style="PRIMARY", callback_data="mgmt:floodmode"),
    ])
    rows.append([
        pbtn(
            f"Timed · {timer_count}/{timer_secs}s" if timer_count >= 2 and timer_secs >= 2 else "Timed · off",
            emoji="SHIELD_CHECK",
            style="PRIMARY",
            callback_data="mgmt:floodtimer",
        ),
    ])
    rows.append([
        pbtn(
            f"Clear messages · {'on' if flood.get('clear') else 'off'}",
            emoji="TRASH_DELETE",
            style="SUCCESS" if flood.get("clear") else "PRIMARY",
            callback_data="mgmt:floodclear",
        ),
    ])
    rows.append([
        pbtn(f"Lockdown · {pill(settings.get('lockdown'))}", emoji="LOCK",
             style="DANGER" if settings.get("lockdown") else "PRIMARY",
             callback_data="mgmt:lockdown"),
    ])
    rows.extend(_nav_rows("moderation"))
    return InlineKeyboardMarkup(rows)


async def _render(chat_id: int, page: str):
    settings, welcome, flood = await _load(chat_id)
    if page == "home":
        lines = _overview_lines(settings, welcome, flood)
        markup = _home_markup()
        text = card("Group Control", "🛡", lines)
        text += "\n<i>Tap a section to tune it — every toggle mirrors the command.</i>"
        return text, markup
    if page == "welcome":
        keys = (
            "welcome_on",
            "goodbye_on",
            "clean_welcome",
            "clean_goodbye",
            "clean_service",
            "welcome_mute",
        )
        states = {key: bool(welcome.get(key)) for key in keys}
        lines = [kv(_TOGGLE_LABELS[key], pill(states[key])) for key in keys]
        lines.append("")
        lines.append("Use /setwelcome or .setwelcome to set text or reply to media; /setgoodbye works the same.")
        text = card("Welcome & Goodbye", "👋", lines)
        return text, _toggle_page_markup(keys, states, page)
    if page == "security":
        keys = ("antiedit", "abuse", "nsfw", "biolink")
        states = {key: bool(settings.get(key)) for key in keys}
        lines = [kv(_TOGGLE_LABELS[key], pill(states[key])) for key in keys]
        lines.append("")
        lines.append("Exempt users via /biofree · /nsfwfree.")
        text = card("Security Guards", "🛡", lines)
        return text, _toggle_page_markup(keys, states, page)
    if page == "moderation":
        lines = [
            kv("Auto-demote", pill(settings.get("autodemote"))),
            kv("Bluetext", pill(settings.get("cleanblue"))),
            kv("Flood", _flood_label(flood)),
            kv("Lockdown", pill(settings.get("lockdown"))),
        ]
        lines.append("")
        lines.append("Lockdown requires the group owner or bot sudo.")
        text = card("Moderation", "⚠", lines)
        return text, _moderation_markup(settings, flood)
    # Fallback: home
    return await _render(chat_id, "home")


async def _edit(query: CallbackQuery, text: str, markup) -> None:
    try:
        await query.message.edit_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
            link_preview_options=NO_PREVIEW,
        )
    except Exception:
        pass


@app.on_message(filters.command(["manage", "groupmanage"]) & filters.group & ~BANNED_USERS)
async def manage_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, None):
        return
    text, markup = await _render(chat_id, "home")
    await mgmt_reply(message, text, reply_markup=markup)


@app.on_callback_query(filters.regex(r"^mgmt:(home|welcome|moderation|security|refresh)$"))
async def manage_nav_cb(client, query: CallbackQuery):
    page = query.data.split(":", 1)[1]
    chat_id = query.message.chat.id
    if not await is_user_admin(client, chat_id, query.from_user.id):
        return await query.answer("Admins only.", show_alert=True)
    if page == "refresh":
        page = "home"
    text, markup = await _render(chat_id, page)
    await _edit(query, text, markup)
    await query.answer()


@app.on_callback_query(filters.regex(r"^mgmt:tgl:"))
async def manage_toggle_cb(client, query: CallbackQuery):
    key = query.data.split(":", 2)[2]
    chat_id = query.message.chat.id
    spec = _TOGGLES.get(key)
    if not spec:
        return await query.answer("Unknown setting.", show_alert=True)
    page, perm, store = spec
    if not await has_admin_perm(client, chat_id, query.from_user.id, perm):
        return await query.answer(f"Need {perm}.", show_alert=True)
    if store == "welcome":
        w = await get_welcome(chat_id)
        new_state = not bool(w.get(key))
        await update_welcome(chat_id, {key: new_state})
    else:
        s = await get_chat_settings(chat_id)
        new_state = not bool(s.get(key))
        await set_chat_setting(chat_id, key, new_state)
    await query.answer(f"{_TOGGLE_LABELS[key]} · {pill(new_state)}")
    text, markup = await _render(chat_id, page)
    await _edit(query, text, markup)


@app.on_callback_query(filters.regex(r"^mgmt:lockdown$"))
async def manage_lockdown_cb(client, query: CallbackQuery):
    chat_id = query.message.chat.id
    if not await is_user_owner(client, chat_id, query.from_user.id):
        return await query.answer("Only the group owner or bot sudo can toggle lockdown.", show_alert=True)
    s = await get_chat_settings(chat_id)
    state = not bool(s.get("lockdown"))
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
    await query.answer(f"Lockdown · {pill(state)}")
    text, markup = await _render(chat_id, "moderation")
    await _edit(query, text, markup)


@app.on_callback_query(filters.regex(r"^mgmt:flood$"))
async def manage_flood_cb(client, query: CallbackQuery):
    chat_id = query.message.chat.id
    if not await has_admin_perm(client, chat_id, query.from_user.id, "can_restrict_members"):
        return await query.answer("Need can_restrict_members.", show_alert=True)
    flood = await get_flood_config(chat_id)
    cur = int(flood.get("limit", 0) or 0)
    nxt = next((step for step in _FLOOD_STEPS if step > cur), 0)
    await set_flood_limit(chat_id, nxt)
    await query.answer(f"Flood · {nxt or 'ᴏғғ'}")
    text, markup = await _render(chat_id, "moderation")
    await _edit(query, text, markup)


@app.on_callback_query(filters.regex(r"^mgmt:floodtimer$"))
async def manage_flood_timer_cb(client, query: CallbackQuery):
    chat_id = query.message.chat.id
    if not await has_admin_perm(client, chat_id, query.from_user.id, "can_restrict_members"):
        return await query.answer("Need can_restrict_members.", show_alert=True)
    flood = await get_flood_config(chat_id)
    current = (
        int(flood.get("timer_count", 0) or 0),
        int(flood.get("timer_secs", 0) or 0),
    )
    if current in _FLOOD_TIMER_STEPS:
        nxt = _FLOOD_TIMER_STEPS[(_FLOOD_TIMER_STEPS.index(current) + 1) % len(_FLOOD_TIMER_STEPS)]
    else:
        nxt = _FLOOD_TIMER_STEPS[1]
    await set_flood_timer(chat_id, *nxt)
    label = f"{nxt[0]}/{nxt[1]}s" if nxt[0] else "off"
    await query.answer(f"Timed flood · {label}")
    text, markup = await _render(chat_id, "moderation")
    await _edit(query, text, markup)


@app.on_callback_query(filters.regex(r"^mgmt:floodmode$"))
async def manage_flood_mode_cb(client, query: CallbackQuery):
    chat_id = query.message.chat.id
    if not await has_admin_perm(client, chat_id, query.from_user.id, "can_restrict_members"):
        return await query.answer("Need can_restrict_members.", show_alert=True)
    flood = await get_flood_config(chat_id)
    cur = (flood.get("mode") or "mute").lower()
    nxt = _FLOOD_MODES[(_FLOOD_MODES.index(cur) + 1) % len(_FLOOD_MODES)] if cur in _FLOOD_MODES else "mute"
    await set_flood_mode(chat_id, nxt)
    await query.answer(f"Flood mode · {nxt}")
    text, markup = await _render(chat_id, "moderation")
    await _edit(query, text, markup)


@app.on_callback_query(filters.regex(r"^mgmt:floodclear$"))
async def manage_flood_clear_cb(client, query: CallbackQuery):
    chat_id = query.message.chat.id
    if not await has_admin_perm(client, chat_id, query.from_user.id, "can_delete_messages"):
        return await query.answer("Need can_delete_messages.", show_alert=True)
    try:
        me = await client.get_me()
        bot_member = await client.get_chat_member(chat_id, me.id)
        if not getattr(getattr(bot_member, "privileges", None), "can_delete_messages", False):
            return await query.answer("The bot needs can_delete_messages.", show_alert=True)
    except Exception:
        return await query.answer("Could not verify the bot's delete permission.", show_alert=True)
    flood = await get_flood_config(chat_id)
    enabled = not bool(flood.get("clear"))
    await set_flood_clear(chat_id, enabled)
    await query.answer(f"Flood message cleanup · {'on' if enabled else 'off'}")
    text, markup = await _render(chat_id, "moderation")
    await _edit(query, text, markup)

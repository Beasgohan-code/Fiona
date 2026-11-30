"""Interactive owner-only Richgram control center for the whole bot.

/owner (private chat) opens a live control panel:

- **Landing page** — live Mongo-backed stats (collectors, groups, catalog,
  premium members, maintenance state, backup status, uptime).
- **Docs pages** — every admin workflow, grouped: characters, economy,
  premium, spawning, safety, music & voice (sudo), system.
- **Quick actions** — premium grant/revoke/check as button flows (no command
  syntax needed), maintenance / logger toggles, on-demand backup and a
  full process restart — every risky action goes through a two-tap confirm
  and lands in the in-panel audit log.
"""

from __future__ import annotations

import asyncio
import html
import logging
import sys
import time
from datetime import datetime

from pyrogram import Client, enums, filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from aoiwaifu import (
    OWNER_ID,
    OWNER_USERNAME,
    app,
    collection as catalog_collection,
    user_collection,
    group_user_totals_collection,
    premium_users_collection,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    premium_text,
    reply_panel,
    rich_card,
    rich_table,
)
from aoiwaifu.unit import premium_tiers, store_db

logger = logging.getLogger(__name__)

_PANEL_STARTED = time.time()

# ---------------------------------------------------------------------------
# In-memory state: audit ring buffer + pending quick-flow sessions
# ---------------------------------------------------------------------------
_AUDIT: list[str] = []
_QUICK_STATE: dict[int, dict] = {}


def _audit(line: str) -> None:
    stamp = datetime.now().strftime("%H:%M:%S")
    _AUDIT.append(f"{stamp} · {line}")
    del _AUDIT[:-12]


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _uptime() -> str:
    sec = int(time.time() - _PANEL_STARTED)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m}m {s}s"


async def _live_stats() -> list[tuple[str, str]]:
    async def _count(coro):
        try:
            return str(await coro)
        except Exception:
            return "—"

    user_count = await _count(user_collection.count_documents({}))
    try:
        groups = len(await group_user_totals_collection.distinct("group_id") or [])
        group_count = f"{groups:,}"
    except Exception:
        group_count = "—"
    catalog_count = await _count(catalog_collection.count_documents({}))
    try:
        premium_count = str(
            await premium_users_collection.count_documents(
                {"expires_at": {"$gt": datetime.utcnow(), "$type": "date"}}
            )
        )
    except Exception:
        premium_count = "—"
    maintenance = await _maintenance_state()
    logger_state = await _logger_state()
    backup_last = await _last_backup()
    rows = [
        ("👥 Collectors", f"<code>{user_count}</code>"),
        ("🌐 Active groups", f"<code>{group_count}</code>"),
        ("🎴 Catalog characters", f"<code>{catalog_count}</code>"),
        ("👑 Active premium", f"<code>{premium_count}</code>"),
        ("🛠 Maintenance", maintenance or "<code>unknown</code>"),
        ("📝 Logger", logger_state or "<code>unknown</code>"),
        ("💾 Last backup", backup_last or "<code>never</code>"),
        ("⏱ Panel uptime", f"<code>{_uptime()}</code>"),
    ]
    return rows


async def _maintenance_state() -> str | None:
    try:
        from AoiMusic.utils.database import is_maintenance

        # NB: the music DB helper is counter-intuitive — is_maintenance() is
        # True when no on_off doc exists (everyone allowed). Doc present =
        # maintenance ON (sudo-only).
        under_maintenance = not await is_maintenance()
        return "<b>ON</b> 🔴 (sudo only)" if under_maintenance else "<b>OFF</b> 🟢"
    except Exception:
        return None


async def _logger_state() -> str | None:
    try:
        import config
        from AoiMusic.utils.database import is_on_off

        on = await is_on_off(config.LOG)
        return "<b>ON</b> 🟢" if on else "<b>OFF</b> ⚪"
    except Exception:
        return None


async def _last_backup() -> str | None:
    try:
        from aoiwaifu.admin.back import backup_system

        last = await backup_system.check_last_backup()
        return last.strftime("%d %b %Y") if last else None
    except Exception:
        return None


def _audit_block() -> str:
    if not _AUDIT:
        return "<i>No actions recorded yet this session.</i>"
    return "\n".join(f"<code>{_esc(line)}</code>" for line in _AUDIT[-12:])


# ==========================================================================
# Content pages (docs)
# ==========================================================================

_PAGES = {
    "characters": (
        "Character administration",
        "<code>/add &lt;name&gt; &lt;anime&gt; &lt;rarity&gt; &lt;image_url&gt;</code> · Add a catalog entry\n"
        "<code>/gupload</code> (aliases <code>/u</code>, <code>/upload</code>) · Upload through ImgBB or Catbox\n"
        "<code>/update &lt;id&gt; &lt;field&gt; &lt;value&gt;</code> · Update name, anime, rarity, or image\n"
        "<code>/find &lt;query&gt;</code> · Search the catalog from chat\n"
        "<code>/findani &lt;query&gt;</code> · Find characters by anime (sudo)\n"
        "<code>/deletechar &lt;id&gt;</code> (alias <code>/gdelete</code>) · Delete a catalog entry and collection copies\n"
        "<code>/rdelete</code> · Remove every copy of an ID from all harems\n"
        "<code>/maxupdate</code> · Bulk-update catalog metadata\n"
        "Reply to a user with <code>/give &lt;character_id&gt;</code> to grant a catalog character.",
        "🪄",
    ),
    "economy": (
        "Economy administration",
        "<code>/givemoney &lt;user_id&gt; &lt;amount&gt;</code> · Add collector coins\n"
        "<code>/rmmoney &lt;user_id&gt; &lt;amount&gt;</code> · Remove available coins\n"
        "<code>/add c &lt;amount&gt; [user_id]</code> · Adjust coins · <code>/add b &lt;amount&gt; [user_id]</code> · Adjust stars\n"
        "<code>/kill</code> · Reply-based user data controls\n"
        "<code>/transfer</code> · and <code>/backtransfer</code> — legacy targeted transfers (review IDs first)\n"
        "All money commands validate balances; deductions cannot make coins negative.\n"
        "<i>Minting uses</i> <code>/add</code><i>; there is no cap — use the </i><code>economy</code><i> audit in the channel log.</i>",
        "💰",
    ),
    "premium": (
        "Premium & membership",
        "<code>/premium &lt;4d|12h|1w&gt; [silver|gold|diamond] [user_id/@username]</code> · Grant or extend premium (time stacks; default tier gold)\n"
        "<code>/unpremium [user_id/@username]</code> · Revoke premium\n"
        "<code>/pinfo [user_id/@username]</code> · Membership status & perks\n"
        "<code>/buypremium</code> · Members self-serve with Telegram ⭐ — payment is handled by Telegram\n"
        "Tiers · 🥈 Silver <code>60 ⭐</code> — 2× daily claims, high-rarity claims only, 2× weight, +10% spin & weekly coins\n"
        "Tiers · 🥇 Gold <code>120 ⭐</code> — 3× daily claims, high-rarity claims only, 3× weight, +25% spin & weekly coins\n"
        "Tiers · 💎 Diamond <code>240 ⭐</code> — 4× daily claims, high-rarity claims only, 4× weight, +50% spin & weekly coins\n"
        "All tiers: /hclaim draws from high rarities only (Legendary/Mythic/Celestial/Luxury/Limited/Special), unowned copies first then high-rarity dupes; falls back to the normal pool only when no high-rarity character is drawable.\n"
        "All tiers: free store items, 30-day terms that stack, higher tier always kept. Legacy members without a tier count as Gold.\n"
        "⭐ purchases (currency XTR) grant automatically on payment — no manual step needed.\n"
        "<b>Quick actions below grant/revoke without typing commands.</b>",
        "👑",
    ),
    "spawning": (
        "Spawn & claim controls",
        "In a group: <code>/spawn</code> manually starts a round; <code>/checkspawn</code> shows progress; <code>/changetime &lt;count&gt;</code> changes the threshold.\n"
        "<code>/chance &lt;rarity_id&gt; &lt;weight&gt;</code> / <code>/chancelist</code> configure automatic spawn odds.\n"
        "<code>/setclaim &lt;rarity_id&gt; &lt;weight&gt;</code> / <code>/claimweights</code> configure daily-claim odds.\n"
        "<code>/allowclaim</code> · Limit daily claims to one group (off to clear)\n"
        "<code>/addblocklistgc</code> · and <code>/removeblocklistgc</code> / <code>/blocklistgc</code> — character-drop blocklist per group\n"
        "Weights are relative; 0 disables a rarity for that draw. These settings are owner-only.",
        "🎲",
    ),
    "safety": (
        "Collection safety",
        "<code>/removeall &lt;user_id&gt;</code> opens an owner-bound confirmation before clearing character copies only.\n"
        "Coins, stars, profile fields, and daily history are preserved. Confirmations expire after five minutes.\n"
        "<code>/blocklist</code> / <code>/removeblocklist</code> · Temporarily mute a collector from rewards\n"
        "<code>/transfer</code> and <code>/backtransfer</code> are separate legacy transfer tools; review the target IDs before confirming.\n"
        "Exports: <code>/list</code> (blocked users) and <code>/groups</code> (known groups).\n"
        "Globally banned users still can't use the bot; check <code>/gbannedusers</code> on the music side.",
        "🛡️",
    ),
    "music": (
        "Music & voice (sudo)",
        "<code>/maintenance enable|disable</code> · Global maintenance mode — sudo-only while ON (button toggle on ⚡ Danger Zone)\n"
        "<code>/logger enable|disable</code> · Playback/action logger channel toggle\n"
        "<code>/gban &lt;user_id&gt; [reason]</code> / <code>/ungban &lt;user_id&gt;</code> · Global ban across all chats · <code>/gbannedusers</code> lists them\n"
        "<code>/blacklistchat &lt;chat_id&gt;</code> / <code>/whitelistchat</code> / <code>/blacklistedchat</code> · Group-level block\n"
        "<code>/videomode</code> / <code>/set_video_limit &lt;minutes&gt;</code> · Force video mode · cap video length\n"
        "<code>/authorize [chat_id]</code> / <code>/unauthorize</code> / <code>/authorized</code> · Chat authorization list\n"
        "<code>/addsudo &lt;user_id&gt;</code> / <code>/delsudo</code> / <code>/sudolist</code> (music) · Music sudo roster\n"
        "<code>/saddsudo</code> / <code>/sremovesudo</code> / <code>/seditsudo</code> / <code>/waifusudolist</code> (waifu) · Waifu power users\n"
        "<code>/assistant</code> · Assistant account status · <code>/getlog [n]</code> · Last n lines of the log\n"
        "<code>/restart</code> · Notify voice chats, wipe caches and re-exec (see ⚡ Danger Zone)",
        "🎵",
    ),
    "system": (
        "System & backups",
        "<code>/ping</code> · Live service-health console (Telegram latency, uptime, RSS, CPU, threads)\n"
        "<code>/backup</code> · Force a Mongo backup now\n"
        "<code>/backupstatus</code> · Whether the auto-backup loop is healthy\n"
        "<code>/listbackups</code> · Existing <code>&lt;db&gt;_DD_MM_YYYY</code> snapshots\n"
        "<code>/startbackup</code> · Trigger the scheduled backup path\n"
        "<code>/waifubcast</code> · Broadcast a message to all known users (careful)\n"
        "<code>/list</code> · Export blocked users · <code>/groups</code> · Export known groups\n"
        "Stable env: <code>OWNER_ID</code> set, <code>BACKUP_MONGO_URL</code> (falls back to the primary DB), <code>SERVICE_NAME</code> for systemd restarts",
        "🖥️",
    ),
    "danger": (
        "Danger zone — confirm required",
        "Every button below is two-tap and writes to the audit log.\n\n"
        "🛠 <b>Maintenance toggle</b> — blocks non-sudo playback & drops globally\n"
        "📝 <b>Logger toggle</b> — turns the action-log channel on/off\n"
        "💾 <b>Backup now</b> — dumps every collection to <code>&lt;db&gt;_DD_MM_YYYY</code>\n"
        "♻ <b>Restart process</b> — notifies nothing; wipes downloads/cache, then re-execs (systemd unit when <code>SERVICE_NAME</code> is set)\n\n"
        "Never button-wired (by design — too easy to tap by accident): <code>/eval</code>, <code>/sh</code>, <code>/kill</code>, <code>/removeall</code>, <code>/rmmoney</code>, <code>/waifubcast</code>, <code>/removeblocklist</code>.",
        "⚡",
    ),
}


def _danger_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [premium_button("Maintenance toggle", emoji="SLIDERS_EQ", style="PRIMARY", callback_data="orisk:maint_toggle")],
        [premium_button("Logger toggle", emoji="BELL_NOTIFY", style="PRIMARY", callback_data="orisk:logger_toggle")],
        [premium_button("Backup now", emoji="DATABASE", style="PRIMARY", callback_data="orisk:backup_now")],
        [premium_button("Restart process", emoji="POWER", style="DANGER", callback_data="orisk:restart_process")],
        [premium_button("← Owner tools", emoji="BACK_ARROW", style="PRIMARY", callback_data="ownerpanel:home")],
    ])


def _premium_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("Grant…", emoji="GIFT", style="PRIMARY", callback_data="oprem:grant"),
            premium_button("Revoke…", emoji="CROSS_BADGE", style="PRIMARY", callback_data="oprem:revoke"),
            premium_button("Check…", emoji="SEARCH_ALT", style="PRIMARY", callback_data="oprem:check"),
        ],
        [premium_button("← Owner tools", emoji="BACK_ARROW", callback_data="ownerpanel:home")],
    ])


def _home_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("Characters", emoji="IMAGE_PHOTO", callback_data="ownerpanel:characters"),
            premium_button("Economy", emoji="WALLET", callback_data="ownerpanel:economy"),
        ],
        [
            premium_button("Premium", emoji="STAR", callback_data="ownerpanel:premium"),
            premium_button("Spawning & claims", emoji="DICE_LUCK", callback_data="ownerpanel:spawning"),
        ],
        [
            premium_button("Safety", emoji="SHIELD_ADMIN", callback_data="ownerpanel:safety"),
            premium_button("Music & voice", emoji="MUSIC_ON", callback_data="ownerpanel:music"),
        ],
        [
            premium_button("System & backups", emoji="CPU_SERVER", callback_data="ownerpanel:system"),
            premium_button("Danger zone", emoji="POWER", callback_data="ownerpanel:danger"),
        ],
        [
            premium_button("Audit log", emoji="DOCUMENT_RULES", callback_data="ownerpanel:audit"),
            premium_button("Refresh stats", emoji="REFRESH", callback_data="oact:refresh"),
        ],
    ])


def _page_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("← Owner tools", emoji="BACK_ARROW", callback_data="ownerpanel:home"),
    ]])


def _home_text(owner_name, rows):
    return rich_card(
        "Nyxa owner control",
        f"Welcome, <b>{owner_name}</b>. Live overview of the whole bot.\n\n"
        + rich_table(("METRIC", "NOW"), rows)
        + "\n\n<i>Pick a section below. Every risky toggle is confirm-gated and written to the audit log.</i>",
        "👑",
    )


def _page_text(page: str) -> str:
    title, body, emoji = _PAGES[page]
    return rich_card(title, body, emoji)


async def _edit(callback_query: CallbackQuery, text: str, markup: InlineKeyboardMarkup) -> None:
    await edit_panel(callback_query.message, premium_text(text), reply_markup=markup)


# ==========================================================================
# Entry points
# ==========================================================================

@app.on_message(filters.command(["owner", "panel"]) & filters.private)
async def owner_overview(client: Client, message: Message):
    """Show a private live overview to the configured owner."""
    if not message.from_user or not OWNER_ID or message.from_user.id != OWNER_ID:
        return

    lang = await get_effective_lang(message)
    owner_name = html.escape(OWNER_USERNAME or message.from_user.first_name or "Owner")
    rows = await _live_stats()
    await reply_panel(
        message,
        premium_text(tr(_home_text(owner_name, rows), lang)),
        reply_markup=_home_markup(),
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
    )


@app.on_callback_query(filters.regex(r"^ownerpanel:(home|characters|economy|premium|spawning|safety|music|system|danger|audit)$"))
async def owner_panel_page(client: Client, callback_query: CallbackQuery):
    """Navigate owner-panel sections without exposing admin notes to other users."""
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This owner panel is private.", show_alert=True)
        return

    page = callback_query.matches[0].group(1)
    await callback_query.answer()
    if page == "home":
        owner_name = html.escape(OWNER_USERNAME or callback_query.from_user.first_name or "Owner")
        rows = await _live_stats()
        text = _home_text(owner_name, rows)
        markup = _home_markup()
    elif page == "danger":
        text = _page_text("danger")
        markup = _danger_markup()
    elif page == "premium":
        text = _page_text("premium")
        markup = _premium_markup()
    elif page == "audit":
        text = rich_card("Audit log", _audit_block(), "🧾")
        markup = _page_markup()
    else:
        title, body, emoji = _PAGES[page]
        text = rich_card(title, body, emoji)
        markup = _page_markup()

    await _edit(callback_query, text, markup)


@app.on_callback_query(filters.regex(r"^oact:refresh$"))
async def owner_refresh(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This owner panel is private.", show_alert=True)
        return
    owner_name = html.escape(OWNER_USERNAME or callback_query.from_user.first_name or "Owner")
    rows = await _live_stats()
    await callback_query.answer("Stats refreshed")
    await _edit(callback_query, _home_text(owner_name, rows), _home_markup())


# ==========================================================================
# Danger zone: two-tap confirm + real actions
# ==========================================================================

_RISK_CONFIRM = {
    "maint_toggle": (
        "Toggle maintenance mode?",
        "This flips global maintenance. While ON, non-sudo playback and character drops stop across the bot.",
    ),
    "logger_toggle": (
        "Toggle the action logger?",
        "This flips the playback/action log channel (config.LOG).",
    ),
    "backup_now": (
        "Run a full backup now?",
        "Every collection is copied to <code>&lt;db&gt;_DD_MM_YYYY</code> on the backup cluster (falls back to the primary DB when BACKUP_MONGO_URL is unset). Old backups beyond 3 are pruned.",
    ),
    "restart_process": (
        "Restart the bot process?",
        "Downloads, raw_files and cache are wiped, then the process re-execs (systemd unit when SERVICE_NAME is set). In-flight work dies; the bot returns in seconds on Render/Docker/systemd.",
    ),
}


def _confirm_card(key: str) -> str:
    title, detail = _RISK_CONFIRM[key]
    return rich_card(
        "Confirm action",
        f"⚠️ <b>{_esc(title)}</b>\n\n{detail}\n\nTap <b>Confirm</b> to execute — this is written to the audit log.",
        "⚡",
    )


def _confirm_markup(key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("Confirm", emoji="CHECK_CIRCLE", style="DANGER", callback_data=f"oriskgo:{key}"),
        premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oriskcancel"),
    ]])


@app.on_callback_query(filters.regex(r"^orisk:(maint_toggle|logger_toggle|backup_now|restart_process)$"))
async def owner_risk_prompt(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This owner panel is private.", show_alert=True)
        return
    key = callback_query.matches[0].group(1)
    await callback_query.answer()
    await _edit(callback_query, _confirm_card(key), _confirm_markup(key))


@app.on_callback_query(filters.regex(r"^oriskcancel$"))
async def owner_risk_cancel(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This owner panel is private.", show_alert=True)
        return
    await callback_query.answer("Cancelled")
    text = _page_text("danger")
    await _edit(callback_query, text, _danger_markup())


async def _toggle_maintenance() -> str:
    from AoiMusic.utils.database import is_maintenance, maintenance_off, maintenance_on

    under_maintenance = not await is_maintenance()
    if under_maintenance:
        await maintenance_off()
        return "Maintenance turned OFF 🟢 (everyone can use the bot)"
    await maintenance_on()
    return "Maintenance turned ON 🔴 (sudo only)"


async def _toggle_logger() -> str:
    import config
    from AoiMusic.utils.database import add_off, add_on, is_on_off

    if await is_on_off(config.LOG):
        await add_off(config.LOG)
        return "Logger turned OFF ⚪"
    await add_on(config.LOG)
    return "Logger turned ON 🟢"


async def _backup_now() -> str:
    from aoiwaifu.admin.back import backup_system

    ok = await backup_system.create_backup()
    return "Backup completed ✅" if ok else "Backup FAILED — check the log (BACKUP_MONGO_URL / cluster access)"


async def _restart_now() -> str:
    import os
    import shutil

    for folder in ("downloads", "raw_files", "cache"):
        try:
            shutil.rmtree(folder)
        except Exception:
            pass
    name = str(os.getenv("SERVICE_NAME", "") or "").strip()
    if name and shutil.which("systemctl"):
        os.system(f"sudo -n systemctl restart {name}")
        return "systemd restart issued"
    os.execvpe(sys.executable, [sys.executable] + sys.argv, os.environ)
    return "re-exec issued"  # unreachable after execvpe


_RISK_ACTIONS = {
    "maint_toggle": ("maintenance toggle", _toggle_maintenance),
    "logger_toggle": ("logger toggle", _toggle_logger),
    "backup_now": ("backup", _backup_now),
    "restart_process": ("restart", _restart_now),
}


@app.on_callback_query(filters.regex(r"^oriskgo:(maint_toggle|logger_toggle|backup_now|restart_process)$"))
async def owner_risk_confirm(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This owner panel is private.", show_alert=True)
        return
    key = callback_query.matches[0].group(1)
    label, action = _RISK_ACTIONS[key]
    await callback_query.answer("Executing…")

    if key == "restart_process":
        # Flush the UI before the process goes down.
        await _edit(callback_query, rich_card("Restarting", "♻️ Wipe + re-exec in progress…", "♻"), InlineKeyboardMarkup([]))
        _audit("RESTART issued via panel")
        await asyncio.sleep(0.5)
        try:
            await _restart_now()
        except Exception as exc:
            logger.critical("panel restart failed: %s", exc)
        return

    try:
        result = await action()
    except Exception as exc:
        logger.warning("panel %s failed: %s", key, exc)
        result = f"Failed: {_esc(exc)}"
    _audit(f"{label} → {result}")
    body = f"✅ <b>Done</b>\n\n{_esc(result)}\n\n<i>Logged to audit.</i>"
    if key == "backup_now":
        last = await _last_backup()
        body = f"✅ <b>Backup finished</b>\n\n{_esc(result)}\nLast backup: <code>{_esc(last or 'unknown')}</code>"
    await _edit(callback_query, rich_card("Action result", body, "⚡"), _danger_markup())


# ==========================================================================
# Premium quick actions: grant / revoke / check (button flow, no syntax)
# ==========================================================================

_DURATIONS = {"12h": 12 / 24, "1d": 1, "7d": 7, "30d": 30}


def _duration_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("12 hours", emoji="TIMER_COOLDOWN", style="PRIMARY", callback_data="oprem:dur:12h"),
            premium_button("1 day", emoji="TIMER_COOLDOWN", style="PRIMARY", callback_data="oprem:dur:1d"),
        ],
        [
            premium_button("7 days", emoji="CALENDAR_DAILY", style="PRIMARY", callback_data="oprem:dur:7d"),
            premium_button("30 days", emoji="CALENDAR_DAILY", style="PRIMARY", callback_data="oprem:dur:30d"),
        ],
        [premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oprem:cancel")],
    ])


def _tier_markup() -> InlineKeyboardMarkup:
    rows = []
    for key in premium_tiers.TIER_ORDER:
        spec = premium_tiers.TIERS[key]
        rows.append([
            premium_button(
                f"{spec['glyph']} {spec['label']}",
                emoji="STAR",
                style="PRIMARY",
                callback_data=f"oprem:tier:{key}",
            )
        ])
    rows.append([premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oprem:cancel")])
    return InlineKeyboardMarkup(rows)


def _cancel_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oprem:cancel"),
    ]])


async def _ask_target(callback_query: CallbackQuery) -> None:
    await _edit(
        callback_query,
        rich_card(
            "Who?",
            "Send me the target as your <b>next message</b>:\n\n"
            "• numeric user ID (<code>123456789</code>)\n"
            "• or @username (must have used the bot before)",
            "🎯",
        ),
        _cancel_markup(),
    )


@app.on_callback_query(filters.regex(r"^oprem:"))
async def owner_premium_flow(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This owner panel is private.", show_alert=True)
        return

    data = (callback_query.data or "").split(":")
    owner_id = int(callback_query.from_user.id)
    if data[1] == "cancel":
        _QUICK_STATE.pop(owner_id, None)
        await callback_query.answer("Cancelled")
        text = _page_text("premium")
        await _edit(callback_query, text, _premium_markup())
        return

    if data[1] == "grant":
        _QUICK_STATE[owner_id] = {"action": "grant", "stage": "duration"}
        await callback_query.answer()
        await _edit(
            callback_query,
            rich_card("Grant premium — 1/3", "How long should the membership last?", "🎁"),
            _duration_markup(),
        )
        return
    if data[1] == "revoke":
        _QUICK_STATE[owner_id] = {"action": "revoke", "stage": "target"}
        await callback_query.answer()
        await _ask_target(callback_query)
        return
    if data[1] == "check":
        _QUICK_STATE[owner_id] = {"action": "check", "stage": "target"}
        await callback_query.answer()
        await _ask_target(callback_query)
        return

    state = _QUICK_STATE.get(owner_id)
    if not state:
        await callback_query.answer("Flow expired — start again from the Premium page.", show_alert=True)
        return

    if data[1] == "dur" and state.get("stage") == "duration" and len(data) > 2 and data[2] in _DURATIONS:
        state["days"] = _DURATIONS[data[2]]
        state["dur_label"] = data[2]
        state["stage"] = "tier"
        await callback_query.answer()
        await _edit(
            callback_query,
            rich_card("Grant premium — 2/3", "Which tier? (kept if they're already on a higher one)", "👑"),
            _tier_markup(),
        )
        return

    if data[1] == "tier" and state.get("stage") == "tier" and len(data) > 2:
        tier = premium_tiers.normalize_tier(data[2])
        if not tier:
            await callback_query.answer("Unknown tier", show_alert=True)
            return
        state["tier"] = tier
        state["stage"] = "target"
        await callback_query.answer()
        await _ask_target(callback_query)
        return

    await callback_query.answer("Unexpected step — start again.", show_alert=True)


async def _resolve_target(raw: str):
    """(user_id, display_name) from a numeric ID or @username, else (None, None)."""
    text = str(raw or "").strip()
    if text.lstrip("-").isdigit():
        uid = int(text)
        doc = await user_collection.find_one({"id": uid}, {"first_name": 1})
        return uid, ((doc or {}).get("first_name") or f"User {uid}")
    uname = text.lstrip("@")
    if not uname or " " in uname:
        return None, None
    doc = await user_collection.find_one({"username": uname}, {"id": 1, "first_name": 1})
    if not doc:
        return None, None
    return int(doc["id"]), doc.get("first_name") or f"@{uname}"


@app.on_message(filters.private & filters.text & ~filters.command(["owner", "panel", "buypremium", "pinfo"]))
async def owner_flow_message(client: Client, message: Message):
    """Resolve the pending quick-action target from the owner's next DM."""
    if not message.from_user or not OWNER_ID or int(message.from_user.id) != int(OWNER_ID):
        return
    owner_id = int(OWNER_ID)
    state = _QUICK_STATE.get(owner_id)
    if not state or state.get("stage") != "target":
        return
    raw = (message.text or "").strip()
    if raw.lower() in {"cancel", "/cancel"}:
        _QUICK_STATE.pop(owner_id, None)
        await reply_panel(message, rich_card("Cancelled", "Quick action aborted.", "✖️"), parse_mode=enums.ParseMode.HTML)
        return

    user_id, name = await _resolve_target(raw)
    if user_id is None:
        await reply_panel(
            message,
            rich_card("Target not found", f"Couldn't resolve <code>{_esc(raw)}</code>. Send a numeric user ID or a @username they've used with the bot — or <code>cancel</code>.", "🎯"),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    action = state.get("action")
    mention = f'<a href="tg://user?id={int(user_id)}">{_esc(name)}</a>'

    if action == "revoke":
        await store_db.revoke_premium(user_id)
        result = f"🚫 Premium revoked for {mention}."
        _audit(f"premium revoked for {user_id}")
    elif action == "check":
        until = await store_db.get_premium_until(user_id)
        tier = await store_db.get_premium_tier(user_id)
        now = datetime.utcnow()
        if until and until > now:
            left = premium_tiers.full_name(tier)
            result = (
                f"👑 <b>{mention}</b> — <code>{_esc(left)}</code>\n"
                f"⏳ <code>{premium_tiers.tier_label(tier)}</code> · expires <code>{until:%Y-%m-%d %H:%M} UTC</code>"
            )
        else:
            result = f"🔴 <b>{mention}</b> — no active premium."
        _audit(f"premium checked for {user_id}")
    else:  # grant
        days = float(state.get("days") or 1)
        tier = state.get("tier") or premium_tiers.DEFAULT_TIER
        from datetime import timedelta

        new_until = await store_db.grant_premium(user_id, timedelta(days=days), granted_by=owner_id, tier=tier)
        active_tier = await store_db.get_premium_tier(user_id) or tier
        result = (
            f"🎁 <b>{premium_tiers.full_name(active_tier)}</b> granted to {mention}\n"
            f"⏳ Expires <code>{new_until:%Y-%m-%d %H:%M} UTC</code>"
        )
        _audit(f"premium granted: {user_id} {active_tier} (+{state.get('dur_label')})")

    _QUICK_STATE.pop(owner_id, None)
    await reply_panel(
        message,
        rich_card("Done", f"{result}\n\n<i>Logged to audit.</i>", "✅"),
        parse_mode=enums.ParseMode.HTML,
    )

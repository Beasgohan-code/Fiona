"""Interactive owner-only Richgram control center for the whole bot.

/owner (private chat) opens a live control panel:

- **Landing page** — live Mongo-backed stats (collectors, groups, catalog,
  premium members, maintenance state, backup status, uptime).
- **Docs pages** — every admin workflow, grouped: characters, economy,
  premium, spawning, safety, music & voice, staff/sudo, and system.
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
from datetime import datetime, timedelta

from pyrogram import Client, enums, filters
try:
    from pyrogram import ContinuePropagation
except ImportError:  # pragma: no cover - older pyrogram layouts
    try:
        from pyrogram.dispatcher import ContinuePropagation
    except ImportError:
        class ContinuePropagation(Exception):
            pass
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from aoiwaifu import (
    OWNER_ID,
    OWNER_USERNAME,
    app,
    collection as catalog_collection,
    user_collection,
    group_user_totals_collection,
    premium_users_collection,
    sudo_users,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.admin_audit import AUDIT_EVENTS as _AUDIT, record_admin_action
from aoiwaifu.unit.aoi_sudo import ALL_POWERS
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button as _native_button,
    premium_text,
    reply_panel,
    rich_card,
    rich_table,
)
from aoiwaifu.unit import premium_tiers, store_db
from fiona_shared.plain_commands import is_plain_command, plain_command_control

logger = logging.getLogger(__name__)

# Keep small caps confined to owner-panel button labels; body text remains readable.
_SMALL_CAPS = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ" * 2,
)


def _owner_button(text, **kwargs):
    return _native_button(str(text).translate(_SMALL_CAPS), **kwargs)


premium_button = _owner_button


_PANEL_STARTED = time.time()

# ---------------------------------------------------------------------------
# In-memory state: shared audit ring buffer + pending quick-flow sessions
# ---------------------------------------------------------------------------
_QUICK_STATE: dict[int, dict] = {}


def _audit(line: str) -> None:
    record_admin_action(line)


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _uptime() -> str:
    sec = int(time.time() - _PANEL_STARTED)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m}m {s}s"


async def _live_stats() -> list[tuple[str, str]]:
    # Probed concurrently and bounded — a dead database must not stall the
    # panel (previously up to ~8 sequential 10s Mongo waits).
    async def _probe(awaitable, fmt=str, default="—", timeout=8.0):
        try:
            value = await asyncio.wait_for(awaitable, timeout)
        except Exception:
            return default
        try:
            return fmt(value)
        except Exception:
            return default

    user_count, group_count, catalog_count, premium_count, sudo_count, maintenance, logger_state, backup_last = await asyncio.gather(
        _probe(user_collection.count_documents({})),
        _probe(group_user_totals_collection.distinct("group_id"), lambda d: f"{len(d or []):,}"),
        _probe(catalog_collection.count_documents({})),
        _probe(
            premium_users_collection.count_documents(
                {"expires_at": {"$gt": datetime.utcnow(), "$type": "date"}}
            )
        ),
        _probe(sudo_users.count_documents({})),
        _probe(_maintenance_state(), lambda v: v or "<code>unknown</code>", "<code>unknown</code>"),
        _probe(_logger_state(), lambda v: v or "<code>unknown</code>", "<code>unknown</code>"),
        _probe(
            _last_backup(),
            lambda v: v.strftime("%d %b %Y") if v else "<code>never</code>",
            "<code>never</code>",
        ),
    )
    rows = [
        ("👥 Collectors", f"<code>{user_count}</code>"),
        ("🌐 Active groups", f"<code>{group_count}</code>"),
        ("🎴 Catalog characters", f"<code>{catalog_count}</code>"),
        ("👑 Active premium", f"<code>{premium_count}</code>"),
        ("🛡️ Stored sudo roles", f"<code>{sudo_count}</code>"),
        ("🛠 Maintenance", maintenance),
        ("📝 Logger", logger_state),
        ("💾 Last backup", backup_last),
        ("⏱ Panel uptime", f"<code>{_uptime()}</code>"),
    ]
    from fiona_shared.music_control import music_control
    rows.append(("🎵 Music", "<code>On</code>" if music_control.enabled else "<code>Off</code>"))
    return rows


async def _maintenance_state() -> str | None:
    try:
        from AoiMusic.utils.database import get_maintenance_state

        maintenance_active = await get_maintenance_state()
        if maintenance_active is None:
            return "<code>unknown</code>"
        return "<b>ON</b> 🔴 (sudo only)" if maintenance_active else "<b>OFF</b> 🟢"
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


def _parse_amount(raw) -> int | None:
    """Parse a signed coin/star adjustment like '+500', '-200', '1,250'. None on junk."""
    text = str(raw or "").strip().replace(",", "").replace("_", "")
    if text.lower().startswith("k"):  # never a valid sign/digit start
        return None
    try:
        value = int(text)
    except (TypeError, ValueError):
        return None
    if value == 0 or abs(value) > 10**12:
        return None
    return value


async def _apply_delta(user_id: int, field: str, delta: int) -> tuple[bool, str]:
    """Apply a signed increment to ``field`` ('balance' coins / 'tokens' stars).

    Removals are conditional on sufficient funds — never drives a wallet
    negative. Returns ``(ok, message)``.
    """
    if field not in ("balance", "tokens"):
        return False, f"unknown field {field!r}"
    if delta >= 0:
        await user_collection.update_one({"id": int(user_id)}, {"$inc": {field: delta}}, upsert=True)
        return True, f"+{delta:,}"
    result = await user_collection.update_one(
        {"id": int(user_id), field: {"$gte": -delta}},
        {"$inc": {field: delta}},
    )
    if getattr(result, "modified_count", 0) != 1:
        return False, f"insufficient funds to remove {-delta:,}"
    return True, f"{delta:,}"


async def _wallet_snapshot(user_id: int) -> dict | None:
    doc = await user_collection.find_one(
        {"id": int(user_id)},
        {"balance": 1, "tokens": 1, "characters": 1},
    )
    return doc


async def _premium_stats_rows() -> list[tuple[str, str]]:
    """Live per-tier premium breakdown (legacy docs count as Gold)."""
    counts = {key: 0 for key in premium_tiers.TIER_ORDER}
    expiring_soon = "—"
    now = datetime.utcnow()
    try:
        cursor = premium_users_collection.aggregate([
            {"$match": {"expires_at": {"$gt": now, "$type": "date"}}},
            {"$group": {"_id": {"$ifNull": ["$tier", premium_tiers.DEFAULT_TIER]}, "n": {"$sum": 1}}},
        ])
        async for doc in cursor:
            tier = premium_tiers.normalize_tier(doc.get("_id")) or premium_tiers.DEFAULT_TIER
            counts[tier] += int(doc.get("n", 0))
        expiring_soon = str(
            await premium_users_collection.count_documents(
                {"expires_at": {"$gt": now, "$lte": now + timedelta(days=7), "$type": "date"}}
            )
        )
    except Exception as exc:
        logger.warning("premium stats unavailable: %s", exc)
        return [(key.title(), "—") for key in premium_tiers.TIER_ORDER] + [("Expiring in 7d", "—")]
    rows = [(f"{premium_tiers.TIERS[key]['glyph']} {premium_tiers.TIERS[key]['label']}", f"<code>{counts[key]}</code>") for key in premium_tiers.TIER_ORDER]
    rows.append(("⏳ Expiring in 7 days", f"<code>{expiring_soon}</code>"))
    return rows


async def _runtime_rows() -> list[tuple[str, str]]:
    import os
    import platform

    rows: list[tuple[str, str]] = []
    try:
        import psutil

        proc = psutil.Process()
        rows.append(("🧠 Memory (RSS)", f"<code>{proc.memory_info().rss / 1_048_576:.0f} MB</code>"))
        cpu = await asyncio.wait_for(asyncio.to_thread(proc.cpu_percent, interval=0.2), timeout=2)
        rows.append(("⚙️ CPU", f"<code>{cpu:.1f}%</code>"))
        rows.append(("🧵 Threads", f"<code>{proc.num_threads()}</code>"))
    except Exception:
        rows.append(("🧠 Memory (RSS)", "<code>—</code>"))
        rows.append(("⚙️ CPU", "<code>—</code>"))
        rows.append(("🧵 Threads", "<code>—</code>"))
    try:
        started = datetime.fromtimestamp(_PANEL_STARTED).strftime("%d %b %Y %H:%M")
        rows.append(("🚀 Bot started", f"<code>{started} UTC</code>"))
    except Exception:
        pass
    rows.append(("🐍 Python", f"<code>{platform.python_version()}</code>"))
    rows.append(("🖥 Service", f"<code>{_esc(os.getenv('SERVICE_NAME', 'n/a'))}</code>"))
    try:
        ping_start = time.perf_counter()
        await asyncio.wait_for(user_collection.database.list_collection_names(), timeout=5)
        ping_ms = (time.perf_counter() - ping_start) * 1000
        rows.append(("📡 Mongo ping", f"<code>{ping_ms:.0f} ms</code>"))
    except Exception:
        rows.append(("📡 Mongo ping", "<code>unreachable</code>"))
    return rows


async def _backup_rows() -> list[tuple[str, str]]:
    try:
        from aoiwaifu import DB_NAME
        from aoiwaifu.admin.back import backup_system

        names = await backup_system.backup_client.list_database_names()
        backup_dbs = [db for db in names if str(db).startswith(f"{DB_NAME}_")]
        parsed = []
        for name in backup_dbs:
            date_part = str(name).replace(f"{DB_NAME}_", "", 1)
            try:
                parsed.append((datetime.strptime(date_part, "%d_%m_%Y"), str(name)))
            except ValueError:
                continue
        parsed.sort(reverse=True)
        if not parsed:
            return [("📁 Backups", "<code>none found</code>")]
        rows = []
        for i, (date, name) in enumerate(parsed[:6], 1):
            age = (datetime.now() - date).days
            rows.append((f"#{i} · <code>{_esc(name)}</code>", f"<code>{date:%d %b %Y} · {age}d ago</code>"))
        return rows
    except Exception as exc:
        logger.warning("backup listing unavailable: %s", exc)
        return [("📁 Backups", "<code>unavailable</code>")]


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
        "<b>➕ Catalog write</b>\n"
        "<code>/add &lt;name&gt; &lt;anime&gt; &lt;rarity&gt; &lt;image_url&gt;</code> — add a catalog entry\n"
        "<code>/gupload</code> <i>(aliases</i> <code>/u</code>, <code>/upload</code><i>)</i> — reply to media for the guided name/anime/rarity review and host picker; supports ImgBB, Catbox, and Endtrz\n"
        "<code>/update &lt;id&gt; &lt;field&gt; &lt;value&gt;</code> — rename, re-anime, re-rarity or replace the image\n\n"
        "<b>🔎 Lookup</b>\n"
        "<code>/find &lt;query&gt;</code> — search the catalog from chat\n"
        "<code>/findani &lt;query&gt;</code> — find characters by anime (sudo)\n\n"
        "<b>🗑 Removal</b>\n"
        "<code>/deletechar &lt;id&gt;</code> <i>(alias</i> <code>/gdelete</code><i>)</i> — delete the entry and its collection copies\n"
        "<code>/rdelete &lt;id&gt;</code> — remove every copy from all harems\n"
        "<code>/maxupdate</code> — preview and confirm bulk catalog metadata changes\n\n"
        "<i>Tip: reply to a user with <code>/give &lt;character_id&gt;</code> to grant them a character.</i>",
        "🪄",
    ),
    "economy": (
        "Economy administration",
        "<b>💰 Coins & stars</b>\n"
        "<code>/givemoney &lt;user_id&gt; &lt;amount&gt;</code> — add collector coins\n"
        "<code>/rmmoney &lt;user_id&gt; &lt;amount&gt;</code> — remove available coins\n"
        "<code>/add c &lt;amount&gt; [user_id]</code> — adjust coins\n"
        "<code>/add b &lt;amount&gt; [user_id]</code> — adjust stars\n\n"
        "<b>🧰 Controls below</b>\n"
        "🔎 <b>Inspect</b> — wallet + collection snapshot of any user\n"
        "💰 <b>Adjust coins / stars</b> — signed amount, confirm-gated, audit-logged\n\n"
        "<b>🗃 Data tools</b>\n"
        "<code>/kill</code> — reply-based user data controls\n"
        "<code>/transfer</code> · <code>/backtransfer</code> — legacy targeted transfers (review IDs first)\n\n"
        "<i>Deductions cannot make wallets negative. Minting uses <code>/add</code>; the economy audit lives in the channel log.</i>",
        "💰",
    ),
    "premium": (
        "Premium & membership",
        "<b>🎁 Quick actions (buttons below)</b>\n"
        "Grant · Revoke · Check — no command syntax needed\n"
        "📊 <b>Stats</b> — live per-tier breakdown\n\n"
        "<b>⌨️ Commands</b>\n"
        "<code>/premium &lt;4d|12h|1w&gt; [silver|gold|diamond] [user_id/@username]</code> — grant or extend (time stacks; default gold)\n"
        "<code>/unpremium [user_id/@username]</code> — revoke\n"
        "<code>/pinfo [user_id/@username]</code> — status & perks\n"
        "<code>/buypremium</code> — members self-serve with Telegram ⭐ (XTR, handled by Telegram)\n\n"
        "<b>👑 Tiers</b>\n"
        "🥈 Silver <code>60 ⭐</code> — 2× daily claims · high-rarity claims only · 2× weight · +10% spin & weekly coins\n"
        "🥇 Gold <code>120 ⭐</code> — 3× daily claims · high-rarity claims only · 3× weight · +25% spin & weekly coins\n"
        "💎 Diamond <code>240 ⭐</code> — 4× daily claims · high-rarity claims only · 4× weight · +50% spin & weekly coins\n\n"
        "<i>High-rarity claims only: Legendary / Mythic / Celestial / Luxury / Limited / Special — unowned first, dupes after; normal pool only if no high rarity is drawable at all.</i>\n"
        "<i>Terms stack; higher tier always kept. Legacy members without a tier count as Gold. ⭐ purchases grant automatically on payment.</i>",
        "👑",
    ),
    "spawning": (
        "Spawn & claim controls",
        "<b>🎲 In a group</b>\n"
        "<code>/spawn</code> — manually start a round\n"
        "<code>/checkspawn</code> — progress of the current round\n"
        "<code>/changetime &lt;count&gt;</code> — change the threshold\n\n"
        "<b>🎯 Spawn odds</b>\n"
        "<code>/chance &lt;rarity_id&gt; &lt;weight&gt;</code> — set automatic spawn weights\n"
        "<code>/chancelist</code> — show current spawn odds\n\n"
        "<b>🎫 Claim odds</b>\n"
        "<code>/setclaim &lt;rarity_id&gt; &lt;weight&gt;</code> — set daily-claim weights\n"
        "<code>/claimweights</code> — show claim odds\n"
        "<code>/allowclaim</code> — limit daily claims to one group (<code>off</code> to clear)\n\n"
        "<b>🚫 Group blocklist</b>\n"
        "<code>/addblocklistgc</code> · <code>/removeblocklistgc</code> — per-group drop blocklist\n"
        "<code>/blocklistgc</code> — view it\n\n"
        "<i>Weights are relative; 0 disables a rarity for that draw. These settings are owner-only.</i>",
        "🎲",
    ),
    "safety": (
        "Collection safety",
        "<b>🧯 Destructive resets</b>\n"
        "<code>/removeall &lt;user_id&gt;</code> — owner-bound confirmation first, clears character copies only\n"
        "Coins, stars, profile fields and daily history are <b>preserved</b>; confirmations expire after five minutes\n\n"
        "<b>🔕 Temporary mutes</b>\n"
        "<code>/blocklist</code> — mute a collector from rewards\n"
        "<code>/removeblocklist</code> — restore them\n\n"
        "<b>📤 Exports</b>\n"
        "<code>/list</code> — blocked users\n"
        "<code>/groups</code> — known groups\n\n"
        "<b>🚚 Legacy transfers</b>\n"
        "<code>/transfer</code> · <code>/backtransfer</code> — review the target IDs before confirming\n\n"
        "<i>Globally banned users still can't use the bot — see <code>/gbannedusers</code> on the music side.</i>",
        "🛡️",
    ),
    "music": (
        "Music & voice (sudo)",
        "<b>🎵 Music control</b>\n"
        "Open the music control wizard below to start or stop music without stopping the bot.\n\n"
        "<b>🛠 Global switches</b>\n"
        "<code>/maintenance enable|disable</code> — sudo-only mode (button toggle on ⚡ Danger Zone)\n"
        "<code>/logger enable|disable</code> — playback/action log channel toggle\n\n"
        "<b>🔨 Moderation</b>\n"
        "<code>/gban &lt;user_id&gt;</code> · <code>/ungban &lt;user_id&gt;</code> — global ban · <code>/gbanned</code>\n"
        "<code>/gmute</code> · <code>/ungmute</code> · <code>/gmuted</code> — global message deletion (sudo)\n"
        "<code>/ungmuteall</code> — owner-only, requires confirmation\n"
        "<code>/blacklistchat &lt;chat_id&gt;</code> · <code>/whitelistchat</code> · <code>/blacklistedchat</code> — group-level block\n"
        "<code>/videomode</code> · <code>/set_video_limit &lt;minutes&gt;</code> — force video mode · cap video length\n"
        "<code>/authorize [chat_id]</code> · <code>/unauthorize</code> · <code>/authorized</code> — chat authorization list\n\n"
        "<b>👷 Staff rosters</b>\n"
        "<code>/addsudo &lt;user_id&gt;</code> · <code>/delsudo</code> · <code>/sudolist</code> — music sudo roster\n"
        "<code>/saddsudo</code> · <code>/sremovesudo</code> · <code>/seditsudo</code> — waifu power users\n"
        "<code>/waifusudolist</code> — waifu sudo list with powers\n\n"
        "<b>🩺 Operations</b>\n"
        "<code>/assistant</code> — assistant account status\n"
        "<code>/getlog [n]</code> — last n lines of the log\n"
        "<code>/restart</code> — notify voice chats, wipe caches, re-exec (see ⚡ Danger Zone)",
        "🎵",
    ),
    "staff": (
        "Staff & sudo access",
        "<b>🛡️ Collector staff</b>\n"
        "<code>/saddsudo &lt;user_id&gt;</code> or reply — starts a confirmation before granting all collector powers and mirroring Music sudo\n"
        "<code>/seditsudo &lt;user_id&gt;</code> or reply — open the per-power editor; toggles are limited to this bot's known powers\n"
        "<code>/sremovesudo &lt;user_id&gt;</code> or reply — confirm before revoking both staff records\n"
        "<code>/waifusudolist [page]</code> — owner-only, paginated roster with edit shortcuts\n\n"
        "<b>⚠️ Grant is full access</b> — new staff receive add, update, delete, approval and VIP powers; the same identity is mirrored to the music sudo list. Existing collector powers are preserved when a grant is re-confirmed.\n\n"
        "<i>Permission changes are actor-bound, expire after ten minutes, and are written to the shared audit log. Fine-grained collector toggles do not change Music sudo membership.</i>",
        "🛡️",
    ),
    "system": (
        "System & backups",
        "<b>🩺 Diagnostics (buttons below)</b>\n"
        "📈 <b>Runtime</b> — uptime, memory, CPU, threads, Mongo ping\n"
        "📁 <b>Backups</b> — recent <code>&lt;db&gt;_DD_MM_YYYY</code> snapshots\n\n"
        "<b>🛠 Commands</b>\n"
        "<code>/ping</code> — live service-health console (latency, uptime, RSS, CPU, threads)\n"
        "<code>/backup</code> — force a Mongo backup now\n"
        "<code>/backupstatus</code> — auto-backup loop health\n"
        "<code>/listbackups</code> — list snapshots\n"
        "<code>/startbackup</code> — trigger the scheduled backup path\n"
        "<code>/waifubcast</code> — broadcast to all known users (careful)\n"
        "<code>/list</code> — blocked users · <code>/groups</code> — known groups\n\n"
        "<i>Stable env: <code>OWNER_ID</code> set, <code>BACKUP_MONGO_URL</code> (falls back to primary DB), <code>SERVICE_NAME</code> for systemd restarts.</i>",
        "🖥️",
    ),
    "danger": (
        "Danger zone — confirm required",
        "<b>Every button below is two-tap and writes to the audit log (🧾).</b>\n\n"
        "🛠 <b>Maintenance toggle</b> — blocks non-sudo playback & drops globally\n"
        "📝 <b>Logger toggle</b> — action-log channel on/off\n"
        "💾 <b>Backup now</b> — dump every collection to <code>&lt;db&gt;_DD_MM_YYYY</code>\n"
        "♻ <b>Restart process</b> — wipe downloads/cache, re-exec (systemd when <code>SERVICE_NAME</code> is set)\n\n"
        "<b>🚫 Never button-wired</b> (by design — too easy to tap by accident):\n"
        "<code>/eval</code> · <code>/sh</code> · <code>/kill</code> · <code>/removeall</code> · <code>/rmmoney</code> · <code>/waifubcast</code> · <code>/removeblocklist</code>",
        "⚡",
    ),
}

def _back_row() -> list:
    return [premium_button("← Owner tools", emoji="BACK_ARROW", style="PRIMARY", callback_data="ownerpanel:home")]


def _danger_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [premium_button("🛠 Maintenance toggle", emoji="SLIDERS_EQ", style="DANGER", callback_data="orisk:maint_toggle")],
        [premium_button("📝 Logger toggle", emoji="BELL_NOTIFY", style="PRIMARY", callback_data="orisk:logger_toggle")],
        [premium_button("💾 Backup now", emoji="DATABASE", style="SUCCESS", callback_data="orisk:backup_now")],
        [premium_button("♻ Restart process", emoji="POWER", style="DANGER", callback_data="orisk:restart_process")],
        _back_row(),
    ])


def _premium_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("🎁 Grant…", emoji="GIFT", style="SUCCESS", callback_data="oprem:grant"),
            premium_button("🚫 Revoke…", emoji="CROSS_BADGE", style="DANGER", callback_data="oprem:revoke"),
            premium_button("🔎 Check…", emoji="SEARCH_ALT", style="PRIMARY", callback_data="oprem:check"),
        ],
        [premium_button("📊 Live premium stats", emoji="CHART_STATS", style="PRIMARY", callback_data="oview:premiumstats")],
        _back_row(),
    ])


def _economy_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [premium_button("🔎 Inspect user…", emoji="ID_CARD", style="PRIMARY", callback_data="oflow:inspect")],
        [
            premium_button("💰 Adjust coins…", emoji="COIN", style="SUCCESS", callback_data="oflow:coins"),
            premium_button("⭐ Adjust stars…", emoji="STAR", style="SUCCESS", callback_data="oflow:stars"),
        ],
        _back_row(),
    ])


def _system_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [premium_button("📈 Runtime health", emoji="CHART_STATS", style="PRIMARY", callback_data="oview:runtime")],
        [premium_button("📁 Recent backups", emoji="DATABASE", style="PRIMARY", callback_data="oview:backups")],
        _back_row(),
    ])


def _staff_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [premium_button("👥 View live roster", emoji="USERS_GROUP", style="PRIMARY", callback_data="ownerstaff:roster")],
        _back_row(),
    ])


def _back_markup(page: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("← Back", emoji="BACK_ARROW", style="PRIMARY", callback_data=f"ownerpanel:{page}"),
    ]])


def _home_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("Characters", emoji="IMAGE_PHOTO", style="PRIMARY", callback_data="ownerpanel:characters"),
            premium_button("Economy", emoji="WALLET", style="PRIMARY", callback_data="ownerpanel:economy"),
        ],
        [
            premium_button("Premium", emoji="STAR", style="PRIMARY", callback_data="ownerpanel:premium"),
            premium_button("Spawning & claims", emoji="DICE_LUCK", style="PRIMARY", callback_data="ownerpanel:spawning"),
        ],
        [
            premium_button("Safety", emoji="SHIELD_ADMIN", style="PRIMARY", callback_data="ownerpanel:safety"),
            premium_button("Music & voice", emoji="MUSIC_ON", style="PRIMARY", callback_data="ownerpanel:music"),
        ],
        [
            premium_button("System & backups", emoji="CPU_SERVER", style="PRIMARY", callback_data="ownerpanel:system"),
            premium_button("⚡ Danger zone", emoji="POWER", style="DANGER", callback_data="ownerpanel:danger"),
        ],
        [
            premium_button("Staff & sudo", emoji="USERS_GROUP", style="PRIMARY", callback_data="ownerpanel:staff"),
            premium_button("Command prefixes", emoji="SETTINGS", style="PRIMARY", callback_data="ownerprefix:open"),
        ],
        [
            premium_button("🧾 Audit log", emoji="DOCUMENT_RULES", style="PRIMARY", callback_data="ownerpanel:audit"),
            premium_button("🔄 Refresh stats", emoji="REFRESH", style="SUCCESS", callback_data="oact:refresh"),
        ],
    ])


def _page_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([_back_row()])


def _home_text(owner_name, rows):
    return rich_card(
        "Nyxa owner control",
        f"<b>Welcome back, {owner_name}</b> 👋\n"
        "<i>Live overview of the whole bot — every section below.</i>\n\n"
        + rich_table(("METRIC", "NOW"), rows)
        + "\n\n<b>What's where</b>\n"
          "<blockquote>🟢 <code>green</code> = do/execute · 🔵 <code>blue</code> = view/navigate · 🔴 <code>red</code> = destructive (always two-tap)\n"
          "<i>Risky actions are confirm-gated and written to the 🧾 audit log.</i></blockquote>",
        "👑",
    )


def _page_text(page: str) -> str:
    title, body, emoji = _PAGES[page]
    footer = "\n\n<i>Owner-only · buttons act immediately; risky ones always ask first.</i>"
    return rich_card(title, f"<blockquote>{body}</blockquote>" + footer, emoji)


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


@app.on_callback_query(filters.regex(r"^ownerpanel:(home|characters|economy|premium|spawning|safety|music|staff|system|danger|audit)$"))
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
    elif page == "economy":
        text = _page_text("economy")
        markup = _economy_markup()
    elif page == "system":
        text = _page_text("system")
        markup = _system_markup()
    elif page == "music":
        text = _page_text("music")
        markup = InlineKeyboardMarkup([
            [premium_button("Music control", emoji="MUSIC_ON", style="SUCCESS", callback_data="ownermusic:open")],
            _back_row(),
        ])
    elif page == "staff":
        text = _page_text("staff")
        markup = _staff_markup()
    elif page == "audit":
        text = rich_card("Audit log", _audit_block() + "\n\n<i>Newest last · resets on restart. Owner, staff-power, sudo grant/revoke, economy, premium and danger actions are recorded.</i>", "🧾")
        markup = _page_markup()
    else:
        text = _page_text(page)
        markup = _page_markup()

    await _edit(callback_query, text, markup)


def _prefix_control_text(notice=""):
    status = "🟢 On" if plain_command_control.enabled else "⚪ Off"
    body = (
        f"<b>Prefix-free commands:</b> {status}\n\n"
        "When on, words like <code>play song</code> or <code>start</code> work in groups and private chats. "
        "Ordinary messages starting with command names may trigger actions.\n\n"
        "When off, use a prefix such as <code>/play song</code>. Your choice is saved across restarts."
    )
    if notice:
        body += "\n\n" + notice
    return rich_card("Command prefixes", body, "⌨️")


def _prefix_control_markup():
    return InlineKeyboardMarkup([
        [premium_button("✓ On" if plain_command_control.enabled else "Turn on", emoji="CHECK_CIRCLE", style="SUCCESS", callback_data="ownerprefix:on"),
         premium_button("Turn off" if plain_command_control.enabled else "✓ Off", emoji="CROSS_BADGE", style="DANGER", callback_data="ownerprefix:off")],
        [premium_button("Refresh", emoji="REFRESH", style="PRIMARY", callback_data="ownerprefix:refresh"),
         premium_button("Owner tools", emoji="BACK_ARROW", style="PRIMARY", callback_data="ownerpanel:home")],
    ])


@app.on_message(filters.command("prefixcontrol") & filters.private)
async def prefix_control_command(client: Client, message: Message):
    if not message.from_user or not OWNER_ID or message.from_user.id != OWNER_ID:
        return
    args = (getattr(message, "command", None) or [])[1:]
    action = args[0].casefold() if len(args) == 1 else "status" if not args else "invalid"
    if action not in {"on", "off", "status"}:
        return await reply_panel(message, rich_card("Command prefixes", "Use /prefixcontrol, /prefixcontrol on, or /prefixcontrol off.", "⌨️"))
    notice = ""
    if action in {"on", "off"}:
        try:
            await plain_command_control.set_enabled(action == "on")
            notice = "✅ Setting saved."
        except Exception:
            logger.exception("Could not save prefix-free command setting")
            notice = "⚠️ Couldn't save the setting. Check the database and try again."
    await reply_panel(message, _prefix_control_text(notice), reply_markup=_prefix_control_markup())


@app.on_callback_query(filters.regex(r"^ownerprefix:(open|on|off|refresh)$"))
async def prefix_control_callback(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        return await callback_query.answer("This owner panel is private.", show_alert=True)
    action = callback_query.data.split(":", 1)[1]
    notice = ""
    if action in {"on", "off"}:
        try:
            await plain_command_control.set_enabled(action == "on")
            notice = "✅ Setting saved."
        except Exception:
            logger.exception("Could not save prefix-free command setting")
            return await callback_query.answer("Couldn't save the setting. Check the database and try again.", show_alert=True)
    try:
        edited = await edit_panel(callback_query.message, _prefix_control_text(notice), reply_markup=_prefix_control_markup())
    except Exception:
        logger.exception("Could not update prefix-control panel")
        edited = False
    if not edited:
        text = "Setting saved. Open /prefixcontrol for the current status." if notice else "Open /prefixcontrol for the current status."
        return await callback_query.answer(text, show_alert=True)
    await callback_query.answer("Setting saved." if notice else None)


@app.on_callback_query(filters.regex(r"^ownermusic:open$"))
async def owner_music_open(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        return await callback_query.answer("This owner panel is private.", show_alert=True)
    await callback_query.answer("Opening music controls…")
    from aoiwaifu.modules.music_control import _show_panel
    await _show_panel(callback_query.message)


@app.on_callback_query(filters.regex(r"^ownerstaff:roster$"))
async def owner_staff_roster(client: Client, callback_query: CallbackQuery):
    """Show a bounded live roster; write actions remain in the confirmed commands."""
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This owner panel is private.", show_alert=True)
        return
    await callback_query.answer("Loading staff roster…")
    try:
        users = await sudo_users.find().to_list(length=None)
        users.sort(key=lambda user: str(user.get("_id", "")))
        lines = []
        for user in users[:15]:
            user_id = user.get("_id")
            powers = user.get("powers") or {}
            enabled = [power for power in ALL_POWERS if powers.get(power)]
            label = ", ".join(_esc(power) for power in enabled) or "no powers enabled"
            lines.append(f"• <code>{_esc(user_id)}</code> — {label}")
        if not users:
            body = "<i>No stored collector sudo roles.</i>"
        else:
            body = "\n".join(lines)
            if len(users) > 15:
                body += f"\n\n<i>Showing 15 of {len(users):,}. Use /waifusudolist [page] for the paginated roster.</i>"
        text = rich_card("Live staff roster", f"<b>Stored roles:</b> <code>{len(users):,}</code>\n\n{body}", "🛡️")
    except Exception as exc:
        logger.warning("owner staff roster unavailable: %s", exc)
        text = rich_card("Staff roster unavailable", "Could not load the sudo collection. Try again shortly.", "⚠️")
    markup = InlineKeyboardMarkup([
        [premium_button("🔄 Refresh roster", emoji="REFRESH", style="PRIMARY", callback_data="ownerstaff:roster")],
        [premium_button("← Staff & sudo", emoji="BACK_ARROW", style="PRIMARY", callback_data="ownerpanel:staff")],
    ])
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
        premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oriskcancel", style="PRIMARY"),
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
    from AoiMusic.utils.database import is_maintenance_active, maintenance_off, maintenance_on

    if await is_maintenance_active():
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
    systemctl = shutil.which("systemctl")
    sudo = shutil.which("sudo")
    if name and systemctl and sudo:
        await asyncio.create_subprocess_exec(
            sudo,
            "-n",
            systemctl,
            "restart",
            name,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        return "systemd restart requested"
    os.execvpe(sys.executable, [sys.executable, *sys.argv], os.environ.copy())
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
# Read-only diagnostic viewers (button-driven, owner-only)
# ==========================================================================

@app.on_callback_query(filters.regex(r"^oview:(premiumstats|runtime|backups)$"))
async def owner_view_page(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This panel is private.", show_alert=True)
        return
    which = callback_query.matches[0].group(1)
    await callback_query.answer()
    if which == "premiumstats":
        rows = await _premium_stats_rows()
        total = 0
        for _label, value in rows[:-1]:
            try:
                total += int(str(value).replace("<code>", "").replace("</code>", ""))
            except ValueError:
                pass
        body = (
            "Live per-tier breakdown of everyone with an active membership.\n\n"
            + rich_table(("TIER", "ACTIVE"), rows[:-1])
            + f"\n\n⏳ Expiring in 7 days · <code>{rows[-1][1].replace('<code>', '').replace('</code>', '')}</code>"
            + f"\n👑 Total active · <code>{total}</code>"
        )
        text = rich_card("Premium stats", body, "📊")
        markup = _back_markup("premium")
    elif which == "runtime":
        rows = await _runtime_rows()
        text = rich_card("Runtime health", rich_table(("METRIC", "NOW"), rows) + "\n\n<i>Sampled just now.</i>", "📈")
        markup = _back_markup("system")
    else:  # backups
        rows = await _backup_rows()
        body = rich_table(("SNAPSHOT", "AGE"), rows) if rows else "<i>Nothing found on the backup cluster.</i>"
        text = rich_card(
            "Recent backups",
            body + "\n\n<i>Oldest snapshots are pruned automatically (max 3 kept).</i>",
            "📁",
        )
        markup = _back_markup("system")
    await _edit(callback_query, text, markup)


# ==========================================================================
# Economy quick actions: inspect / adjust coins / adjust stars (button flow)
# ==========================================================================

def _flow_confirm_markup(danger: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button(
            "Confirm",
            emoji="CHECK_CIRCLE",
            style="DANGER" if danger else "SUCCESS",
            callback_data="oflow:yes",
        ),
        premium_button("Cancel", emoji="CROSS_BADGE", style="PRIMARY", callback_data="oflow:no"),
    ]])


def _amount_prompt_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("Cancel", emoji="CROSS_BADGE", style="PRIMARY", callback_data="oflow:no"),
    ]])


def _inspect_card(user_id: int, name: str, doc: dict | None, until, tier) -> str:
    mention = f'<a href="tg://user?id={int(user_id)}">{_esc(name)}</a>'
    coins = int((doc or {}).get("balance", 0) or 0)
    stars = int((doc or {}).get("tokens", 0) or 0)
    characters = len([c for c in ((doc or {}).get("characters") or []) if isinstance(c, dict)])
    now = datetime.utcnow()
    if until and until > now:
        days_left = max(0, (until - now).days)
        premium_line = f"{premium_tiers.tier_glyph(tier)} {_esc(premium_tiers.tier_label(tier))} · until <code>{until:%Y-%m-%d}</code> ({days_left}d left)"
    else:
        premium_line = "🔴 None (free)"
    return rich_card(
        "User snapshot",
        f"👤 {mention} · <code>{int(user_id)}</code>\n\n"
        f"💰 Coins · <code>{coins:,}</code>\n"
        f"⭐ Stars · <code>{stars:,}</code>\n"
        f"🎴 Characters · <code>{characters}</code>\n"
        f"👑 Premium · {premium_line}",
        "🔎",
    )


@app.on_callback_query(filters.regex(r"^oflow:(inspect|coins|stars)$"))
async def owner_flow_start(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This panel is private.", show_alert=True)
        return
    action = callback_query.matches[0].group(1)
    owner_id = int(callback_query.from_user.id)
    _QUICK_STATE[owner_id] = {"action": {"inspect": "inspect", "coins": "adjust_coins", "stars": "adjust_stars"}[action], "stage": "target"}
    await callback_query.answer()
    await _ask_target(callback_query)


@app.on_callback_query(filters.regex(r"^oflow:(yes|no)$"))
async def owner_flow_confirm(client: Client, callback_query: CallbackQuery):
    if not callback_query.from_user or not OWNER_ID or callback_query.from_user.id != OWNER_ID:
        await callback_query.answer("This panel is private.", show_alert=True)
        return
    owner_id = int(callback_query.from_user.id)
    state = _QUICK_STATE.get(owner_id) or {}
    decision = callback_query.matches[0].group(1)
    action = state.get("action")

    if decision == "no":
        _QUICK_STATE.pop(owner_id, None)
        await callback_query.answer("Cancelled")
        back = "premium" if action in {"grant", "revoke", "check"} else "economy"
        text = _page_text(back)
        markup = _premium_markup() if back == "premium" else _economy_markup()
        await _edit(callback_query, text, markup)
        return

    if state.get("stage") != "confirm":
        await callback_query.answer("Flow expired — start again from the panel.", show_alert=True)
        _QUICK_STATE.pop(owner_id, None)
        return
    _QUICK_STATE.pop(owner_id, None)

    uid = int(state["target_id"])
    name = state.get("target_name", f"User {uid}")
    mention = f'<a href="tg://user?id={uid}">{_esc(name)}</a>'
    await callback_query.answer("Applying…")

    if action == "revoke":
        await store_db.revoke_premium(uid)
        result = f"🚫 Premium revoked for {mention}."
        _audit(f"premium revoked for {uid}")
    elif action == "adjust_coins":
        delta = int(state.get("delta") or 0)
        ok, detail = await _apply_delta(uid, "balance", delta)
        result = f"{'✅' if ok else '⚠️'} {_esc(detail)} coins for {mention} — balance {'updated' if ok else 'unchanged'}."
        _audit(f"coins {detail} → {uid}" + ("" if ok else " (FAILED)"))
    elif action == "adjust_stars":
        delta = int(state.get("delta") or 0)
        ok, detail = await _apply_delta(uid, "tokens", delta)
        result = f"{'✅' if ok else '⚠️'} {_esc(detail)} stars for {mention} — wallet {'updated' if ok else 'unchanged'}."
        _audit(f"stars {detail} → {uid}" + ("" if ok else " (FAILED)"))
    else:
        result = "⚠️ Unknown action."

    back = "premium" if action == "revoke" else "economy"
    text = rich_card("Done", f"{result}\n\n<i>Logged to audit.</i>", "✅")
    markup = InlineKeyboardMarkup([[
        premium_button("← Back", emoji="BACK_ARROW", style="PRIMARY", callback_data=f"ownerpanel:{back}"),
    ]])
    await _edit(callback_query, text, markup)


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
        [premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oprem:cancel", style="PRIMARY")],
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
    rows.append([premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oprem:cancel", style="PRIMARY")])
    return InlineKeyboardMarkup(rows)


def _cancel_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("Cancel", emoji="CROSS_BADGE", callback_data="oprem:cancel", style="PRIMARY"),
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


# Prefixes that mark text as a command rather than owner-flow input.
_COMMAND_LIKE = ("/", ".", "!", "?", ",", ";", "-", "+", "*")


def _looks_like_command(raw: str) -> bool:
    lowered = (raw or "").lstrip().lower()
    if not lowered:
        return False
    if lowered.startswith(_COMMAND_LIKE):
        return True
    first = lowered.split(maxsplit=1)[0]
    return first == "nyxa" or is_plain_command(lowered)


@app.on_message(filters.private & filters.text & ~filters.command(["owner", "panel", "buypremium", "pinfo"]))
async def owner_flow_message(client: Client, message: Message):
    """Resolve the pending quick-action target/amount from the owner's next DM.

    This handler sits in group 0 and pyrogram breaks out of the group 0
    handler chain as soon as one handler returns. Returning early for every
    ordinary DM therefore swallowed the message before any later music
    command handler could see it — the exact reason DM commands were silent
    while the same commands worked in groups. Anything this flow cannot act
    on must raise ContinuePropagation so dispatch keeps looking; only genuine
    flow input (or its explicit cancel) is consumed."""
    if not message.from_user or not OWNER_ID or int(message.from_user.id) != int(OWNER_ID):
        raise ContinuePropagation
    owner_id = int(OWNER_ID)
    state = _QUICK_STATE.get(owner_id)
    raw = (message.text or "").strip()
    if not state:
        raise ContinuePropagation

    if raw.lower() in {"cancel", "/cancel"}:
        _QUICK_STATE.pop(owner_id, None)
        await reply_panel(message, rich_card("Cancelled", "Quick action aborted.", "✖️"), parse_mode=enums.ParseMode.HTML)
        return

    if _looks_like_command(raw):
        # A command typed mid-flow is for the command handlers, not for the
        # quick-action parser; leave the pending state untouched.
        raise ContinuePropagation

    stage = state.get("stage")
    action = state.get("action")

    if stage == "target":
        user_id, name = await _resolve_target(raw)
        if user_id is None:
            await reply_panel(
                message,
                rich_card("Target not found", f"Couldn't resolve <code>{_esc(raw)}</code>. Send a numeric user ID or a @username they've used with the bot — or <code>cancel</code>.", "🎯"),
                parse_mode=enums.ParseMode.HTML,
            )
            return

        mention = f'<a href="tg://user?id={int(user_id)}">{_esc(name)}</a>'

        if action == "revoke":
            state.update({"stage": "confirm", "target_id": user_id, "target_name": name})
            await reply_panel(
                message,
                premium_text(rich_card("Confirm revoke", f"🚫 Revoke premium for {mention} (<code>{int(user_id)}</code>)?\n\nTheir tier is removed immediately; the term is discarded.", "⚡")),
                reply_markup=_flow_confirm_markup(danger=True),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        if action == "check":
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
            _QUICK_STATE.pop(owner_id, None)
            await reply_panel(message, rich_card("Premium status", result, "👑"), parse_mode=enums.ParseMode.HTML)
            return
        if action == "grant":
            days = float(state.get("days") or 1)
            tier = state.get("tier") or premium_tiers.DEFAULT_TIER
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
            return
        if action == "inspect":
            doc = await _wallet_snapshot(user_id)
            until = await store_db.get_premium_until(user_id)
            tier = await store_db.get_premium_tier(user_id)
            text = _inspect_card(user_id, name, doc, until, tier)
            _QUICK_STATE.pop(owner_id, None)
            await reply_panel(
                message,
                premium_text(text),
                reply_markup=InlineKeyboardMarkup([[
                    premium_button("🔎 Inspect another", emoji="ID_CARD", style="PRIMARY", callback_data="oflow:inspect"),
                    premium_button("← Economy", emoji="BACK_ARROW", style="PRIMARY", callback_data="ownerpanel:economy"),
                ]]),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        if action in ("adjust_coins", "adjust_stars"):
            state.update({"stage": "amount", "target_id": user_id, "target_name": name})
            unit = "coins" if action == "adjust_coins" else "stars"
            await reply_panel(
                message,
                premium_text(rich_card(
                    "How much?",
                    f"Target: {mention} (<code>{int(user_id)}</code>)\n\n"
                    f"Send a signed amount of {unit}:\n"
                    "• <code>+500</code> — give\n"
                    "• <code>-200</code> — take (cannot go below zero)\n"
                    "• <code>1500</code> — add\n\n"
                    "<i>Type <code>cancel</code> to abort.</i>",
                    "💰" if action == "adjust_coins" else "⭐",
                )),
                reply_markup=_amount_prompt_markup(),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        # Unknown action — drop the state defensively.
        _QUICK_STATE.pop(owner_id, None)
        return

    if stage == "amount" and action in ("adjust_coins", "adjust_stars"):
        delta = _parse_amount(raw)
        if delta is None:
            await reply_panel(
                message,
                premium_text(rich_card(
                    "Not a number",
                    "Send a signed integer like <code>+500</code>, <code>-200</code> or <code>1500</code> — or <code>cancel</code>.",
                    "⚠️",
                )),
                reply_markup=_amount_prompt_markup(),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        state["delta"] = delta
        state["stage"] = "confirm"
        uid = int(state["target_id"])
        name = state.get("target_name", f"User {uid}")
        unit = "coins" if action == "adjust_coins" else "stars"
        mention = f'<a href="tg://user?id={uid}">{_esc(name)}</a>'
        sign = f"+{delta:,}" if delta > 0 else f"{delta:,}"
        verb = "give" if delta > 0 else "take"
        danger = delta < 0
        await reply_panel(
            message,
            premium_text(rich_card(
                "Confirm adjustment",
                f"{'💰' if action == 'adjust_coins' else '⭐'} {verb.title()} <b>{sign}</b> {unit} {'to' if delta > 0 else 'from'} {mention}\n\n"
                "<i>Validated against their balance for removals.</i>",
                "⚡",
            )),
            reply_markup=_flow_confirm_markup(danger=danger),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    if stage == "confirm":
        await reply_panel(
            message,
            premium_text(rich_card("Almost done", "Tap <b>✅ Confirm</b> or <b>✖ Cancel</b> in the panel above.", "👆")),
            parse_mode=enums.ParseMode.HTML,
        )
        return

"""Heist gear market, /bomb, /steal, /skipticket and premium (Summon-bot port).

Mongo-native twin of Summon-bot's SQL item store:
- Items live in the dedicated ``user_inventory`` collection (24h expiry,
  one document per purchase); earlier embedded ``inventory`` arrays are
  migrated lazily on first use.
- Buys/sells/consumes run under a per-user in-process lock (``store_db``).
- Cooldowns live in the dedicated ``cooldowns`` collection.
- Premium lives in the dedicated ``premium`` collection. Three tiers
  (silver/gold/diamond — see unit/premium_tiers.py): owner grants via
  /premium, or self-serve purchase with Telegram Stars via /buypremium
  (native MTProto invoice flow). Terms stack; the higher tier wins.
"""

from pyrogram import filters, enums
from pyrogram.types import InlineKeyboardMarkup
from datetime import datetime, timedelta
import html
import random
from functools import wraps

from aoiwaifu import app as Client
from aoiwaifu import OWNER_ID, user_collection
import logging

from aoiwaifu.config import WAIFU_SHOP_IMAGE
from aoiwaifu.unit.rich_ui import (
    character_info_card,
    edit_panel,
    premium_button,
    premium_text,
    reply_notice,
    reply_panel,
    reply_photo_panel,
    rich_card,
    rich_section,
    rich_table,
    user_mention,
)
from aoiwaifu.modules.buypremium import _picker_card, _picker_keyboard
from aoiwaifu.unit.aoi_lang import get_effective_lang, get_user_lang, tr_panel
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit import store_logic, store_db
from aoiwaifu.unit import premium_tiers
from aoiwaifu.unit.premium_live import PremiumPanelTracker
from aoiwaifu.unit.owner_alert import notify_owner_alert

logger = logging.getLogger(__name__)

MARKET_IMAGE_URL = WAIFU_SHOP_IMAGE


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


async def _resolve_target(message):
    """(user_id, display_name) for replies / @usernames / numeric ids.

    Returns (None, None) when no target was given, ("error", reason) when the
    argument could not be resolved.
    """
    if message.reply_to_message and message.reply_to_message.from_user:
        reply_user = message.reply_to_message.from_user
        return int(reply_user.id), (reply_user.first_name or f"User {reply_user.id}")

    args = list((message.command or [])[1:])
    target_token = next(
        (token for token in args
         if not store_logic.parse_premium_duration(token)
         and not premium_tiers.normalize_tier(token)),
        None,
    )
    if target_token is None:
        return None, None
    raw = target_token.strip()
    if raw.lstrip("-").isdigit():
        tid = int(raw)
        doc = await user_collection.find_one({"id": tid}, {"first_name": 1})
        return tid, (doc or {}).get("first_name") or f"User {tid}"
    uname = raw.lstrip("@")
    if not uname:
        return "error", "usage"
    doc = await user_collection.find_one({"username": uname}, {"id": 1, "first_name": 1})
    if not doc:
        return "error", f"not_found:{uname}"
    return int(doc["id"]), doc.get("first_name") or f"@{uname}"


# ==========================================================================
# /market
# ==========================================================================

def _market_text(balance: int, owned: dict, premium_until, premium_tier=None) -> str:
    lines = [
        f"💰 <b>Your Coins:</b> <code>{int(balance):,}</code>",
    ]
    if premium_until and premium_until > datetime.utcnow():
        left = store_logic.format_duration(premium_until - datetime.utcnow())
        tier_txt = f" ({premium_tiers.tier_glyph(premium_tier)} {premium_tiers.tier_label(premium_tier)})" if premium_tier else ""
        lines.append(f"👑 <b>Premium active</b>{tier_txt} — every item is FREE! ({_esc(left)} left)")
    lines.append("\n" + rich_section("ITEMS IN STOCK", "🛒"))
    for item_id in store_logic.ITEM_ORDER:
        item = store_logic.ITEMS[item_id]
        free = bool(premium_until and premium_until > datetime.utcnow())
        cost_str = "Free ✨" if free else f"{item['cost']:,} coins"
        lines.append(
            f"\n{item['name']} — <b>{cost_str}</b>\n"
            f"<blockquote>✨ {_esc(item['desc'])}\n"
            f"🛍️ <i>Owned: {owned.get(item_id, 0)}/{item['max']} ❖ one purchase expires after 24h</i>\n</blockquote>"
        )
    return "\n".join(lines)


def _market_keyboard() -> InlineKeyboardMarkup:
    def buy_button(item_id):
        item = store_logic.ITEMS[item_id]
        return premium_button(
            f"Buy {item['name']}",
            emoji=_ITEM_EMOJI[item_id],
            style="SUCCESS",
            callback_data=f"mkt:buy:{item_id}",
        )

    return InlineKeyboardMarkup([
        [buy_button("bomb"), buy_button("lucky")],
        [buy_button("skip"), buy_button("magnet")],
        [buy_button("sshield"), buy_button("bshield")],
        [buy_button("xp")],
        [premium_button("🎒 My Inventory", emoji="SHOP_BAG", style="PRIMARY", callback_data="mkt:inv")],
    ])


_ITEM_EMOJI = {
    "bomb": "FIRE_STREAK",
    "lucky": "TICKET_PASS",
    "skip": "TIMER_COOLDOWN",
    "magnet": "COIN",
    "sshield": "LOCK",
    "bshield": "SHIELD_CHECK",
    "xp": "BOLT_FAST",
}


async def _owned_map(user_id: int, inventory: list) -> dict:
    return {item_id: store_logic.owned_uses(inventory, item_id) for item_id in store_logic.ITEM_ORDER}


async def _market_caption(user_id: int, premium_state=None) -> str:
    doc = await user_collection.find_one(
        {"id": int(user_id)},
        {"balance": 1},
    ) or {}
    inventory = await store_db.get_inventory(user_id)
    owned = await _owned_map(user_id, inventory)
    premium_until, premium_tier = premium_state if premium_state is not None else await _premium_state(user_id)
    caption = rich_card(
        "Nyxa Market",
        _market_text(int(doc.get("balance", 0) or 0), owned, premium_until, premium_tier),
        "🏪",
    )
    return caption


async def _premium_state(user_id):
    until, tier = await store_db.get_premium(user_id)
    if not until or until <= datetime.utcnow():
        return None, None
    return until, tier


async def _refresh_premium_panel(entry, state):
    if entry["mode"] == "market":
        caption = await _market_caption(entry["user_id"], state)
        keyboard = _market_keyboard()
    else:
        caption, keyboard = await _inventory_panel(entry["user_id"], state)
    return await edit_panel(entry["message"], tr_panel(caption, entry["lang"]), reply_markup=keyboard)


_premium_panels = PremiumPanelTracker(_premium_state, _refresh_premium_panel)


@Client.on_message(filters.command("market"))
async def market_command(client, message):
    lang = await get_effective_lang(message)
    state = await _premium_state(message.from_user.id)
    caption = tr_panel(await _market_caption(message.from_user.id, state), lang)
    if MARKET_IMAGE_URL:
        sent = await reply_photo_panel(
            message,
            photo=MARKET_IMAGE_URL,
            caption=premium_text(caption),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=_market_keyboard(),
        )
    else:
        sent = await reply_panel(
            message,
            caption,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=_market_keyboard(),
        )
    _premium_panels.register(sent, message.from_user.id, "market", lang, state)


def _guard_premium_panel(handler):
    """Keep an owner's live panel private and serialize button/auto edits."""
    @wraps(handler)
    async def guarded(client, query):
        message = getattr(query, "message", None)
        key = (getattr(getattr(message, "chat", None), "id", None), getattr(message, "id", None))
        entry = _premium_panels.panels.get(key)
        if entry is None:
            return await handler(client, query)
        if getattr(getattr(query, "from_user", None), "id", None) != entry["user_id"]:
            return await query.answer("This is someone else's panel. Open /market or /inv for your own.", show_alert=True)
        async with entry["lock"]:
            return await handler(client, query)
    return guarded


def _remember_panel(query, mode, state):
    message = query.message
    key = (message.chat.id, message.id)
    entry = _premium_panels.panels.get(key)
    if entry is not None:
        entry["mode"] = mode
        entry["state"] = state


@Client.on_callback_query(filters.regex(r"^mkt:buy:([a-z]+)$"))
@_guard_premium_panel
async def market_buy_callback(client, callback_query):
    item_id = callback_query.matches[0].group(1)
    if item_id not in store_logic.ITEMS:
        await callback_query.answer("❌ Unknown item", show_alert=True)
        return
    user_id = callback_query.from_user.id
    premium = await store_db.is_user_premium(user_id)
    ok, reason, cost = await store_db.buy_item(user_id, item_id, is_premium=premium)
    if not ok:
        item = store_logic.ITEMS.get(item_id) or {}
        if reason == "too_poor":
            await callback_query.answer(f"❌ You need {cost:,} coins!", show_alert=True)
        elif reason == "max_owned":
            await callback_query.answer(
                f"❌ Purchase limit reached ({item.get('max', 0)} max)", show_alert=True
            )
        else:
            await callback_query.answer("❌ Could not complete that purchase.", show_alert=True)
        return
    item = store_logic.ITEMS[item_id]
    extra = " (Premium — free!)" if premium else f" (-{cost:,} coins)"
    await callback_query.answer(f"✅ Bought {item['name']}{extra}", show_alert=False)
    lang = await get_effective_lang(callback_query)
    state = await _premium_state(user_id)
    if await edit_panel(
        callback_query.message,
        tr_panel(await _market_caption(user_id, state), lang),
        reply_markup=_market_keyboard(),
    ):
        _remember_panel(callback_query, "market", state)


@Client.on_callback_query(filters.regex(r"^mkt:back$"))
@_guard_premium_panel
async def market_back_callback(client, callback_query):
    lang = await get_effective_lang(callback_query)
    state = await _premium_state(callback_query.from_user.id)
    if await edit_panel(
        callback_query.message,
        tr_panel(await _market_caption(callback_query.from_user.id, state), lang),
        reply_markup=_market_keyboard(),
    ):
        _remember_panel(callback_query, "market", state)
    await callback_query.answer()


@Client.on_callback_query(filters.regex(r"^mkt:inv$"))
@_guard_premium_panel
async def market_inv_callback(client, callback_query):
    lang = await get_effective_lang(callback_query)
    state = await _premium_state(callback_query.from_user.id)
    caption, keyboard = await _inventory_panel(callback_query.from_user.id, state)
    if await edit_panel(
        callback_query.message,
        tr_panel(caption, lang),
        reply_markup=keyboard,
    ):
        _remember_panel(callback_query, "inventory", state)
    await callback_query.answer()


# ==========================================================================
# /inv — inventory & premium status
# ==========================================================================

async def _inventory_panel(user_id: int, premium_state=None):
    doc = await user_collection.find_one({"id": int(user_id)}, {"characters": 1, "balance": 1}) or {}
    harem = doc.get("characters") or []
    try:
        unique = len({char.get("id") for char in harem if isinstance(char, dict)})
    except Exception:
        unique = len(harem)
    inventory = await store_db.get_inventory(user_id)
    premium_until, premium_tier = premium_state if premium_state is not None else await _premium_state(user_id)
    lines = []
    if premium_until and premium_until > datetime.utcnow():
        left = store_logic.format_duration(premium_until - datetime.utcnow())
        tier_txt = f" · {premium_tiers.tier_glyph(premium_tier)} {premium_tiers.tier_label(premium_tier)}" if premium_tier else ""
        lines.append(f"👑 <b>Premium:</b> <code>Active</code>{_esc(tier_txt)} ({_esc(left)} left)")
    else:
        lines.append("⭐ <b>Premium:</b> <code>Not active</code> (see <code>/buypremium</code> or ask the owner for /premium)")
    lines.append(f"🎴 <b>Harem:</b> <code>{unique:,}</code> unique / <code>{len(harem):,}</code> copies")
    lines.append("\n" + rich_section("BAG", "🎒"))

    if not inventory:
        lines.append("\n<i>Your backpack is empty. Buy items from /market!</i>")
    else:
        now = datetime.utcnow()
        for row in sorted(inventory, key=lambda r: str(r.get("expires_at"))):
            item_id = row.get("item_id")
            item = store_logic.ITEMS.get(item_id)
            if not item:
                continue
            expires_at = row.get("expires_at")
            hours_left = max(0, int((expires_at - now).total_seconds() // 3600)) if isinstance(expires_at, datetime) else 0
            lines.append(
                f"\n{item['name']} <b>×{int(row.get('uses_remaining', 0) or 0)}</b> (⌛ {hours_left}h left)\n"
                f"<blockquote>{_esc(item['desc'])}</blockquote>"
            )
    lines.append("\n💡 <i>/bomb · /skipticket 1|2|3 · /steal — replies or @username also work</i>")
    caption = rich_card("YOUR INVENTORY", "\n".join(lines), "🎒")
    keyboard = InlineKeyboardMarkup([[
        premium_button("🛒 Back to Market", emoji="CART", style="PRIMARY", callback_data="mkt:back"),
    ]])
    return caption, keyboard


@Client.on_message(filters.command(["inv", "inventory"]))
async def inventory_command(client, message):
    lang = await get_effective_lang(message)
    state = await _premium_state(message.from_user.id)
    caption, keyboard = await _inventory_panel(message.from_user.id, state)
    sent = await reply_panel(
        message,
        tr_panel(caption, lang),
        parse_mode=enums.ParseMode.HTML,
        reply_markup=keyboard,
    )
    _premium_panels.register(sent, message.from_user.id, "inventory", lang, state)


# ==========================================================================
# /bomb — hijack a random character from another harem
# ==========================================================================

@Client.on_message(filters.command("bomb"))
async def bomb_command(client, message):
    lang = await get_effective_lang(message)
    user_id = message.from_user.id

    cd = await store_db.cooldown_remaining(user_id, "bomb")
    if cd:
        hours, remainder = divmod(cd, 3600)
        minutes = remainder // 60
        await reply_notice(
            message,
            tr_panel(f"⏳ <b>Bomb is on cooldown!</b>\n{hours}h {minutes}m remaining.", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    target_id, target_name = await _resolve_target(message)
    if target_id == "error":
        await reply_notice(message, tr_panel(f"❌ User @{target_name} was not found in the database.", lang))
        return
    if not target_id:
        await reply_notice(
            message,
            tr_panel("💡 <b>Usage:</b> reply to a user with <code>/bomb</code>, or <code>/bomb &lt;user_id/@username&gt;</code>", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return
    if target_id == user_id:
        await reply_notice(message, tr_panel("❌ You cannot bomb your own harem!", lang), parse_mode=enums.ParseMode.HTML)
        return
    if await is_user_blocklisted(target_id):
        await reply_notice(message, tr_panel("🚫 That collector cannot be targeted.", lang))
        return

    first_lock, second_lock = (user_id, target_id) if user_id < target_id else (target_id, user_id)
    async with store_db.user_lock(first_lock), store_db.user_lock(second_lock):
        await store_db.ensure_migrated(user_id)
        await store_db.ensure_migrated(target_id)
        attacker_rows = await store_db.inventory_rows(user_id)
        if store_logic.owned_uses(attacker_rows, "bomb") < 1:
            await reply_notice(
                message,
                tr_panel("❌ <b>No bomb!</b>\nBuy one from /market first.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return

        target_rows = await store_db.inventory_rows(target_id)
        target_doc = await user_collection.find_one({"id": int(target_id)}, {"characters": 1}) or {}
        target_chars = list(target_doc.get("characters") or [])
        safe_target = _esc(target_name)

        # Bomb shield blocks the attack and eats both items.
        if store_logic.owned_uses(target_rows, "bshield") >= 1:
            await store_db.consume_item_unlocked(target_id, "bshield", 1)
            await store_db.consume_item_unlocked(user_id, "bomb", 1)
            await store_db.set_cooldown(user_id, "bomb", store_logic.COOLDOWN_BOMB)
            await reply_notice(
                message,
                tr_panel(
                    f"🛡️ <b>Attack blocked!</b>\n{safe_target} used a <b>Bomb Shield</b> — your bomb was destroyed.",
                    lang,
                ),
                parse_mode=enums.ParseMode.HTML,
            )
            return

        if not target_chars:
            await reply_notice(
                message,
                tr_panel(f"❌ <b>Target is safe!</b>\n{safe_target} has no characters in their harem.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return

        index = random.randrange(len(target_chars))
        stolen = target_chars.pop(index)
        await store_db.consume_item_unlocked(user_id, "bomb", 1)
        try:
            await user_collection.update_one(
                {"id": int(target_id)},
                {"$set": {"characters": target_chars}},
                upsert=True,
            )
        except Exception as exc:
            logger.exception("Bomb fizzled: target debit failed (target %s); refunding bomb: %s", target_id, exc)
            await store_db.add_item_unlocked(user_id, "bomb")
            await reply_notice(
                message,
                tr_panel("❌ Your bomb fizzled — nothing was stolen, the bomb was refunded.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        try:
            await user_collection.update_one(
                {"id": int(user_id)},
                {"$push": {"characters": stolen}},
                upsert=True,
            )
        except Exception as exc:
            logger.exception("Bomb transfer failed at credit (attacker %s); returning character to target %s: %s", user_id, target_id, exc)
            try:
                await user_collection.update_one(
                    {"id": int(target_id)},
                    {"$push": {"characters": stolen}},
                    upsert=True,
                )
            except Exception:
                logger.exception("Bomb rollback FAILED; character %s is missing (target %s, attacker %s)", (stolen or {}).get("id") if isinstance(stolen, dict) else stolen, target_id, user_id)
                await notify_owner_alert(
                    "bomb-rollback-failed",
                    "Bomb rollback FAILED — character is missing",
                    f"target={target_id} attacker={user_id} character={(stolen or {}).get('id') if isinstance(stolen, dict) else stolen}",
                )
            await store_db.add_item_unlocked(user_id, "bomb")
            await reply_notice(
                message,
                tr_panel("❌ Your bomb fizzled — nothing was stolen, the bomb was refunded.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        await store_db.set_cooldown(user_id, "bomb", store_logic.COOLDOWN_BOMB)

    if isinstance(stolen, dict):
        char_name = str(stolen.get("name") or "Unknown")
        char_rarity = str(stolen.get("rarity") or "Unknown")
        char_anime = str(stolen.get("anime") or "Unknown")
        char_id = stolen.get("id", "?")
    else:
        char_name, char_rarity, char_anime, char_id = str(stolen), "Unknown", "Unknown", "?"
    bomb_card = character_info_card(
        char_name, char_anime, char_rarity, char_id,
        heading="BOOM!",
        heading_icon="💥",
        footer=f"<i>Snatched from {safe_target}’s harem.</i>",
    )
    await reply_panel(
        message,
        tr_panel(bomb_card, lang),
        parse_mode=enums.ParseMode.HTML,
    )


# ==========================================================================
# /steal — heist coins from a collector
# ==========================================================================

@Client.on_message(filters.command("steal"))
async def steal_command(client, message):
    lang = await get_effective_lang(message)
    user_id = message.from_user.id

    cd = await store_db.cooldown_remaining(user_id, "steal")
    if cd:
        minutes, seconds = divmod(cd, 60)
        await reply_notice(
            message,
            tr_panel(f"⏳ <b>Steal is on cooldown!</b>\n{minutes}m {seconds}s remaining.", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    target_id, target_name = await _resolve_target(message)
    if target_id == "error":
        await reply_notice(message, tr_panel(f"❌ User @{target_name} was not found in the database.", lang))
        return
    if not target_id:
        await reply_notice(
            message,
            tr_panel("💡 <b>Usage:</b> reply to a user with <code>/steal</code>, or <code>/steal &lt;user_id/@username&gt;</code>", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return
    if target_id == user_id:
        await reply_notice(message, tr_panel("❌ You cannot rob yourself!", lang), parse_mode=enums.ParseMode.HTML)
        return
    if await is_user_blocklisted(target_id):
        await reply_notice(message, tr_panel("🚫 That collector cannot be targeted.", lang))
        return

    safe_target = _esc(target_name)
    first_lock, second_lock = (user_id, target_id) if user_id < target_id else (target_id, user_id)
    async with store_db.user_lock(first_lock), store_db.user_lock(second_lock):
        await store_db.ensure_migrated(user_id)
        await store_db.ensure_migrated(target_id)
        target_doc = await user_collection.find_one({"id": int(target_id)}, {"balance": 1}) or {}
        target_balance = int(target_doc.get("balance", 0) or 0)
        if target_balance < 100:
            await reply_notice(
                message,
                tr_panel(f"❌ <b>Too poor!</b>\n{safe_target} has less than 100 coins to steal.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return

        target_rows = await store_db.inventory_rows(target_id)
        if store_logic.owned_uses(target_rows, "sshield") >= 1:
            await store_db.consume_item_unlocked(target_id, "sshield", 1)
            await store_db.set_cooldown(user_id, "steal", store_logic.COOLDOWN_STEAL)
            await reply_notice(
                message,
                tr_panel(f"🔒 <b>Robbery blocked!</b>\n{safe_target} is protected by a <b>Steal Shield</b>!", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return

        low, high = store_logic.steal_range(target_balance)
        stolen = random.randint(low, high)
        debited = await user_collection.find_one_and_update(
            {"id": int(target_id), "balance": {"$gte": stolen}},
            {"$inc": {"balance": -stolen}},
        )
        if not debited:
            await reply_notice(
                message,
                tr_panel("❌ The target's balance changed mid-heist — nobody was robbed this time.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        try:
            await user_collection.update_one(
                {"id": int(user_id)},
                {"$inc": {"balance": stolen}},
                upsert=True,
            )
        except Exception as exc:
            logger.exception("Steal rollback: attacker credit failed (attacker %s); refunding target %s +%s: %s", user_id, target_id, stolen, exc)
            try:
                await user_collection.update_one(
                    {"id": int(target_id)},
                    {"$inc": {"balance": stolen}},
                )
            except Exception:
                logger.exception("Steal rollback FAILED; %s coins are missing (target %s)", stolen, target_id)
                await notify_owner_alert(
                    "steal-rollback-failed",
                    "Steal rollback FAILED — coins are missing",
                    f"target={target_id} attacker={user_id} amount={stolen}",
                )
            await reply_notice(
                message,
                tr_panel("❌ Your heist failed — nobody was robbed.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        await store_db.set_cooldown(user_id, "steal", store_logic.COOLDOWN_STEAL)

    await reply_notice(
        message,
        tr_panel(
            f"💸 <b>HEIST SUCCESSFUL!</b>\n\nYou looted 💰 <code>{stolen:,}</code> coins from {safe_target}!",
            lang,
        ),
        parse_mode=enums.ParseMode.HTML,
    )


# ==========================================================================
# /skipticket — spend a Skip Ticket
# ==========================================================================

@Client.on_message(filters.command("skipticket"))
async def skip_command(client, message):
    lang = await get_effective_lang(message)
    user_id = message.from_user.id

    args = list((message.command or [])[1:])
    mode = args[0] if args else None
    if mode not in ("1", "2", "3"):
        await reply_notice(
            message,
            tr_panel(
                "💡 <b>Skip Ticket usage:</b>\n"
                "• <code>/skipticket 1</code> — reset your /daily cooldown\n"
                "• <code>/skipticket 2</code> — load a 🛡️ Bomb Shield\n"
                "• <code>/skipticket 3</code> — load a 🔒 Steal Shield",
                lang,
            ),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    taken, _ = await store_db.consume_item(user_id, "skip", 1)
    if not taken:
        await reply_notice(
            message,
            tr_panel("❌ <b>No Skip Tickets!</b>\nBuy some from /market first.", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return
    if mode == "1":
        await user_collection.update_one(
            {"id": int(user_id)},
            {"$unset": {"last_daily": ""}},
        )
        result = "⏰ <b>Daily cooldown reset!</b>\nClaim your /daily reward now."
    elif mode == "2":
        await store_db.add_item(user_id, "bshield")
        result = "🛡️ <b>Bomb Shield loaded!</b>\n1 Bomb Shield added to your inventory."
    else:
        await store_db.add_item(user_id, "sshield")
        result = "🔒 <b>Steal Shield loaded!</b>\n1 Steal Shield added to your inventory."

    await reply_notice(message, tr_panel(result, lang), parse_mode=enums.ParseMode.HTML)


# ==========================================================================
# Premium: /premium (owner), /unpremium (owner), /pinfo, /buypremium
# ==========================================================================

def _perks_html(tier) -> str:
    return premium_tiers.perk_lines(premium_tiers.normalize_tier(tier) or premium_tiers.DEFAULT_TIER)


async def _target_or_self(message):
    tid, tname = await _resolve_target(message)
    if tid == "error":
        return "error", tname
    if not tid:
        return int(message.from_user.id), (message.from_user.first_name or "User")
    return tid, tname


def _target_mention(target_id: int, target_name: str) -> str:
    return f'<a href="tg://user?id={int(target_id)}">{_esc(target_name)}</a>'


async def _dm_premium_notice(client, user_id: int, html: str) -> bool:
    """Best-effort DM to the member about a premium change. Never raises."""
    try:
        dm_lang = await get_user_lang(int(user_id))
        await client.send_message(int(user_id), tr_panel(html, dm_lang), parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
        return True
    except Exception:
        return False


def _target_error_html(target, lang: str) -> str:
    reason = str(target[1] if len(target) > 1 else "")
    if reason == "usage":
        return tr_panel("💡 <b>Usage:</b> reply to a user, or pass <code>&lt;user_id/@username&gt;</code>.", lang)
    if reason.startswith("not_found:"):
        return tr_panel(f"❌ User <code>@{_esc(reason.split(':', 1)[1])}</code> was not found in the database.", lang)
    return tr_panel("❌ That user could not be resolved. Reply to them, or pass <code>&lt;user_id/@username&gt;</code>.", lang)


@Client.on_message(filters.command("premium"))
async def premium_command(client, message):
    lang = await get_effective_lang(message)
    if not message.from_user or int(message.from_user.id) != int(OWNER_ID):
        await reply_notice(message, tr_panel("⛔ Only the bot owner can grant premium.", lang))
        return

    args = list((message.command or [])[1:])
    duration = next(
        (store_logic.parse_premium_duration(token) for token in args),
        None,
    )
    tier = next(
        (premium_tiers.normalize_tier(token) for token in args),
        None,
    ) or premium_tiers.DEFAULT_TIER
    target = await _target_or_self(message)
    if duration is None:
        await reply_notice(
            message,
            tr_panel(
                "💡 <b>Usage:</b> reply to a user with <code>/premium 4d</code>, or <code>/premium 4d &lt;user_id/@username&gt;</code>\n"
                "Units: <code>h</code> hours, <code>d</code> days, <code>w</code> weeks\n"
                "Stacks onto an active term — granting 4d to a member with 2d left gives 6d.\n"
                "Optional tier: <code>/premium 4d gold &lt;user&gt;</code> (<code>silver</code> / <code>gold</code> / <code>diamond</code>, default gold).\n"
                "Granting a lower tier never demotes a member on a higher one.",
                lang,
            ),
            parse_mode=enums.ParseMode.HTML,
        )
        return
    if target[0] == "error":
        await reply_notice(message, _target_error_html(target, lang))
        return
    target_id, target_name = target

    new_until = await store_db.grant_premium(target_id, duration, granted_by=message.from_user.id, tier=tier)
    active_tier = await store_db.get_premium_tier(target_id) or tier
    notified = await _dm_premium_notice(
        client,
        target_id,
        f"👑 <b>{premium_tiers.full_name(active_tier)} activated!</b>\n\n"
        f"📅 <b>Valid until</b> · <code>{new_until:%Y-%m-%d %H:%M} UTC</code>\n\n"
        f"💎 <b>Your perks</b>\n{_perks_html(active_tier)}\n\n"
        "Use <code>/pinfo</code> any time to check your membership.",
    )
    body = (
        f"👤 <b>User</b> · {_target_mention(target_id, target_name)} (<code>{int(target_id)}</code>)\n"
        f"👑 <b>Tier</b> · {premium_tiers.tier_glyph(active_tier)} {premium_tiers.tier_label(active_tier)}\n"
        f"📅 <b>Expires</b> · <code>{new_until:%Y-%m-%d %H:%M} UTC</code>\n"
        + ("📨 <i>Member notified in DM.</i>\n" if notified else "📪 <i>Couldn't DM the member — they may not have started the bot.</i>\n")
        + f"\n💎 <b>Perks unlocked</b>\n{_perks_html(active_tier)}"
    )
    await reply_panel(
        message,
        tr_panel(rich_card("PREMIUM GRANTED", body, "👑"), lang),
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("unpremium"))
async def unpremium_command(client, message):
    lang = await get_effective_lang(message)
    if not message.from_user or int(message.from_user.id) != int(OWNER_ID):
        await reply_notice(message, tr_panel("⛔ Only the bot owner can revoke premium.", lang))
        return
    target = await _target_or_self(message)
    if target[0] == "error":
        await reply_notice(message, _target_error_html(target, lang))
        return
    target_id, target_name = target
    was_until = await store_db.get_premium_until(target_id)
    was_active = bool(was_until and was_until > datetime.utcnow())
    await store_db.revoke_premium(target_id)
    notified = await _dm_premium_notice(
        client,
        target_id,
        "🚫 <b>Premium ended</b>\n\n"
        "Your premium membership was revoked. Store purchases cost coins again, and your daily claim quota is back to 1.",
    )
    extra = (
        f"\n⏳ <b>Had remaining</b> · <code>{_esc(store_logic.format_duration(was_until - datetime.utcnow()))}</code>"
        if was_active else "\n<i>They had no active term.</i>"
    )
    body = (
        f"👤 <b>User</b> · {_target_mention(target_id, target_name)} (<code>{int(target_id)}</code>){extra}\n"
        + ("📨 <i>Member notified in DM.</i>\n" if notified else "📪 <i>Couldn't DM the member.</i>\n")
        + "\nStore purchases cost coins again, and your daily claim quota is back to 1."
    )
    await reply_panel(
        message,
        tr_panel(rich_card("PREMIUM REVOKED", body, "🚫"), lang),
        parse_mode=enums.ParseMode.HTML,
    )


def _progress_bar(remaining: timedelta, total_days: int = premium_tiers.PURCHASE_DAYS) -> tuple[str, int]:
    """10-block visual for how much of a 30-day term is left (capped at 100%)."""
    total = timedelta(days=total_days)
    frac = remaining / total if total else 0.0
    frac = max(0.0, min(1.0, frac))
    filled = round(frac * 10)
    return "🟩" * filled + "⬛" * (10 - filled), int(round(frac * 100))


def _tier_table(current_tier=None) -> str:
    """All three tiers side by side; the member's own tier is marked 👉."""
    rows = []
    for key in premium_tiers.TIER_ORDER:
        spec = premium_tiers.TIERS[key]
        mark = "👉 " if key == current_tier else ""
        rows.append([
            f"{mark}{spec['glyph']} {spec['label']}",
            f"{spec['claims']}×",
            f"{spec['odds']:g}×",
            f"+{int(spec['coin_boost'] * 100)}%",
            f"{spec['stars']} ⭐",
        ])
    return rich_table(["Tier", "Claims", "Odds", "Coins", "30d"], rows)


def _pinfo_keyboard(active: bool, self_view: bool):
    """Buy/extend shortcut — only on your own card, never on someone else's."""
    if not self_view:
        return None
    label = "➕ Extend Premium" if active else "⭐ Buy Premium"
    return InlineKeyboardMarkup([[
        premium_button(label, emoji="STAR", style="SUCCESS", callback_data="pinfo:buy"),
    ]])


@Client.on_message(filters.command("pinfo"))
async def pinfo_command(client, message):
    lang = await get_effective_lang(message)
    args = list((message.command or [])[1:])
    self_view = True
    if args and message.from_user and int(message.from_user.id) == int(OWNER_ID):
        target = await _target_or_self(message)
        if target[0] == "error":
            await reply_notice(message, _target_error_html(target, lang))
            return
        user_id, display = target
        mention = _target_mention(user_id, display)
        self_view = int(user_id) == int(message.from_user.id)
    else:
        user_id = int(message.from_user.id)
        mention = user_mention(message.from_user)

    until = await store_db.get_premium_until(user_id)
    tier = await store_db.get_premium_tier(user_id)
    now = datetime.utcnow()
    active = bool(until and until > now)
    if active:
        remaining = until - now
        left = store_logic.format_duration(remaining)
        bar, pct = _progress_bar(remaining)
        tier_txt = f"{premium_tiers.tier_glyph(tier)} {premium_tiers.tier_label(tier)}"
        body = (
            f"👤 {mention} · <code>{int(user_id)}</code>\n\n"
            f"🟢 <b>{_esc(tier_txt)} Nyxa Premium</b> — active\n"
            f"⏳ <b>{_esc(left)}</b> left · expires <code>{until:%Y-%m-%d %H:%M} UTC</code>\n"
            f"{bar} <code>{pct}%</code>\n\n"
            f"{rich_section('Your perks', '💎')}\n{_perks_html(tier)}\n\n"
            f"{rich_section('All tiers', '🌸')}\n{_tier_table(premium_tiers.normalize_tier(tier))}"
        )
    elif until:
        body = (
            f"👤 {mention} · <code>{int(user_id)}</code>\n\n"
            f"⏳ <b>Expired</b> · <code>{until:%Y-%m-%d %H:%M} UTC</code>\n\n"
            f"{rich_section('What premium unlocks', '⭐')}\n{_perks_html(premium_tiers.DEFAULT_TIER)}\n\n"
            f"{rich_section('All tiers', '🌸')}\n{_tier_table()}\n\n"
            "⭐ Buy with Telegram Stars using <code>/buypremium</code>, or ask the bot owner for <code>/premium</code>."
        )
    else:
        body = (
            f"👤 {mention} · <code>{int(user_id)}</code>\n\n"
            f"🔴 <b>Not active</b>\n\n"
            f"{rich_section('What premium unlocks', '⭐')}\n{_perks_html(premium_tiers.DEFAULT_TIER)}\n\n"
            f"{rich_section('All tiers', '🌸')}\n{_tier_table()}\n\n"
            "⭐ Buy with Telegram Stars using <code>/buypremium</code>, or ask the bot owner for <code>/premium</code>."
        )
    card = tr_panel(rich_card("PREMIUM MEMBERSHIP", body, "👑"), lang)
    keyboard = _pinfo_keyboard(active, self_view)
    if MARKET_IMAGE_URL:
        try:
            await reply_photo_panel(
                message,
                photo=MARKET_IMAGE_URL,
                caption=card,
                reply_markup=keyboard,
                parse_mode=enums.ParseMode.HTML,
            )
            return
        except Exception:
            pass  # bad/missing art must never cost the member their card
    await reply_panel(
        message,
        card,
        reply_markup=keyboard,
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_callback_query(filters.regex(r"^pinfo:buy$"))
async def pinfo_buy_callback(client, callback_query):
    """Open the tier picker from the /pinfo card (terms stack, higher tier kept)."""
    if not callback_query.message:
        return
    lang = await get_effective_lang(callback_query)
    await callback_query.answer("Opening the premium picker…")
    await reply_panel(
        callback_query.message,
        tr_panel(_picker_card(), lang),
        reply_markup=_picker_keyboard(),
        parse_mode=enums.ParseMode.HTML,
    )

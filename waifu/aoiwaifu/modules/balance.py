"""User economy commands (/balance, /bal, /dailygift, /weekly, /pay)."""

from aoiwaifu.unit.rich_ui import (
    send_panel,
    reply_panel,
    edit_panel,
    premium_text,
    premium_button,
    rich_card,
    rich_quote,
    reply_notice,
)
from aoiwaifu.modules.bio import bio_bonus_card, _get_bot_username
from datetime import date, datetime, timedelta
import html
import time
from pymongo import ReturnDocument
from pyrogram import Client, enums, filters
from pyrogram.errors import PeerIdInvalid
from pyrogram.types import InlineKeyboardMarkup, Message

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.aoi_lang import get_effective_lang, t, tr, tr_panel
from aoiwaifu.unit.owner_alert import notify_owner_alert
import logging

from aoiwaifu.unit import store_db as _store_db
from aoiwaifu.unit import store_logic as _store_logic
from aoiwaifu.unit import premium_tiers as _premium_tiers

logger = logging.getLogger(__name__)

# Stars → Coins exchange: 1 Star = 1,000 coins; minimum 100 Stars per trade.
STARS_PER_COIN = 1000
MIN_EXCHANGE_STARS = 100

pay_in_flight = set()
lock = {}


def _as_date(value):
    """Normalize the legacy datetime/string daily-claim values to a date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).date()
        except ValueError:
            return None
    return None


_STREAK_MILESTONE_NAMES = {
    3: "✨ Spark Starter",
    7: "🔥 Week Warrior",
    14: "💪 Flame Keeper",
    30: "⚡ Blaze Master",
    60: "🌋 Inferno Legend",
    100: "🌟 Century Star",
}


def _streak_badge(best_streak: int):
    """Cosmetic milestone badge for the longest streak; None before 3 days."""
    for threshold in sorted(_STREAK_MILESTONE_NAMES, reverse=True):
        if int(best_streak or 0) >= threshold:
            return _STREAK_MILESTONE_NAMES[threshold]
    return None


def _next_streak_milestone(current_streak: int):
    """(days_needed, badge) of the next milestone above ``current_streak``, or None."""
    for threshold in sorted(_STREAK_MILESTONE_NAMES):
        if int(current_streak or 0) < threshold:
            return threshold - int(current_streak or 0), _STREAK_MILESTONE_NAMES[threshold]
    return None


def _daily_streak_after_claim(last_daily, current_streak, today):
    """Return this claim's streak; a missed calendar day resets it to one."""
    previous_date = _as_date(last_daily)
    if previous_date == today:
        return max(0, int(current_streak or 0))
    if previous_date == today - timedelta(days=1):
        return max(0, int(current_streak or 0)) + 1
    return 1


async def _daily_claimed_panel(message, lang):
    await reply_panel(message,
        premium_text(rich_card(
            t("daily_claimed_title", lang),
            rich_quote(t("daily_claimed_tomorrow", lang)),
            "🎁",
        )),
        parse_mode=enums.ParseMode.HTML,
    )


async def _claim_gate(user_id, field, window_start):
    """Atomically mark `field` as used for this window.

    Returns True when this invocation owns the claim, False when the window
    was already used. A brand-new profile is created on the fly (its insert
    is the claim); a concurrent creator makes the upsert match instead of
    insert, which is treated as losing the race.
    """
    now = datetime.now()
    # {field: None} matches both missing and explicit-null legacy docs;
    # anything already set to a date >= window_start blocks the claim.
    claim_filter = {
        "id": user_id,
        "$or": [{field: {"$lt": window_start}}, {field: None}],
    }
    gate = await user_collection.update_one(claim_filter, {"$set": {field: now}})
    if gate.matched_count:
        return True, now
    exists = await user_collection.find_one({"id": user_id}, {"id": 1})
    if exists:
        return False, now  # window already used
    upsert = await user_collection.update_one(
        {"id": user_id},
        {"$setOnInsert": {field: now}},
        upsert=True,
    )
    # Winning the insert means this call owns the claim; matching the fresh
    # doc someone else inserted means we lost the create race — don't pay.
    return upsert.upserted_id is not None, now


async def get_balance(user_id):
    uid = int(user_id)
    user_data = await user_collection.find_one({"id": uid}, {"balance": 1, "tokens": 1})
    if user_data:
        return (int(user_data.get("balance", 0) or 0), int(user_data.get("tokens", 0) or 0))
    return (0, 0)


async def credit_user_currency(
    user_id: int,
    coins: int = 0,
    dollars: int = 0,
    payout_key: str | None = None,
    session=None,
) -> dict:
    """Safely credit Coins (balance) and Stars (tokens) to a user."""
    uid = int(user_id)
    coins_delta = int(coins or 0)
    dollars_delta = int(dollars or 0)
    if uid <= 0 or (coins_delta == 0 and dollars_delta == 0):
        cur_coins, cur_dollars = await get_balance(uid) if uid > 0 else (0, 0)
        return {
            "ok": uid > 0,
            "credited": False,
            "already_credited": False,
            "balance": cur_coins,
            "tokens": cur_dollars,
        }
    session_kwargs = {"session": session} if session is not None else {}
    await user_collection.update_one(
        {"id": uid},
        {"$inc": {"balance": coins_delta, "tokens": dollars_delta}},
        upsert=True,
        **session_kwargs,
    )
    new_coins, new_dollars = await get_balance(uid)
    return {
        "ok": True,
        "credited": True,
        "already_credited": False,
        "balance": new_coins,
        "tokens": new_dollars,
    }


@app.on_message(filters.command(["dailygift", "daily"]))
async def daily_gift(client: Client, message: Message):
    lang = await get_effective_lang(message)
    user_id = message.from_user.id
    if user_id in lock and time.time() - lock[user_id] < 5:
        await reply_notice(message, tr("⏰ Please wait before using this command again.", lang))
        return
    lock[user_id] = time.time()

    user_data = await user_collection.find_one(
        {"id": user_id},
        {"last_daily": 1, "daily_streak": 1, "longest_daily_streak": 1, "balance": 1},
    ) or {}
    now = datetime.now()
    today = now.date()
    last_daily = _as_date(user_data.get("last_daily"))
    if last_daily == today:
        await _daily_claimed_panel(message, lang)
        return

    # Hard claim gate — atomically claim today *before* paying or consuming
    # items, so concurrent /dailygift taps can't double-credit or eat a magnet.
    today_start = datetime.combine(today, datetime.min.time())
    claimed, now = await _claim_gate(user_id, "last_daily", today_start)
    if not claimed:
        await _daily_claimed_panel(message, lang)
        return

    daily_amount = 100
    magnet_taken, _ = await _store_db.consume_item(user_id, "magnet", 1)
    magnet_note = ""
    if magnet_taken:
        daily_amount += _store_logic.MAGNET_BONUS
        magnet_note = f"🧲 Coin Magnet: +{_store_logic.MAGNET_BONUS:,} coins\n"
    streak = _daily_streak_after_claim(
        user_data.get("last_daily"), user_data.get("daily_streak", 0), today
    )
    best_streak = max(streak, int(user_data.get("longest_daily_streak", 0) or 0))
    await user_collection.update_one(
        {"id": user_id, "last_daily": now},
        {
            "$inc": {"balance": daily_amount},
            "$set": {
                "daily_streak": streak,
                "longest_daily_streak": best_streak,
            },
        },
    )
    new_balance, _ = await get_balance(user_id)
    card = rich_card(
        t("daily_reward_title", lang),
        rich_quote(
            f"🎁 {t('daily_reward_line', lang, amount=f'{daily_amount:,}')}\n"
            f"{magnet_note}"
            f"🔥 {t('daily_streak_line', lang, streak=streak)}\n"
            f"💰 {t('wallet_balance_line', lang, balance=f'{new_balance:,}')}"
        ),
        "🎁",
    )
    await reply_panel(message,premium_text(card), parse_mode=enums.ParseMode.HTML)


@app.on_message(filters.command("streak"))
async def daily_streak(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message, user_id=message.from_user.id)
    user = await user_collection.find_one(
        {"id": message.from_user.id},
        {"last_daily": 1, "daily_streak": 1, "longest_daily_streak": 1},
    ) or {}
    last_daily = _as_date(user.get("last_daily"))
    today = datetime.now().date()
    stored_streak = max(0, int(user.get("daily_streak", 0) or 0))
    current_streak = stored_streak if last_daily in {today, today - timedelta(days=1)} else 0
    best_streak = max(current_streak, int(user.get("longest_daily_streak", 0) or 0))
    lines = [
        t("streak_current", lang, streak=current_streak),
        t("streak_best", lang, streak=best_streak),
    ]
    badge = _streak_badge(best_streak)
    if badge:
        lines.append(f"Badge: <b>{badge}</b>")
    nxt = _next_streak_milestone(current_streak)
    if nxt:
        days_left, next_badge = nxt
        lines.append(f"Next milestone: <b>{next_badge}</b> in <b>{days_left} day{'s' if days_left != 1 else ''}</b>")
    lines.append(t("streak_hint", lang))
    body = "\n".join(lines)
    await reply_panel(message,
        premium_text(rich_card(t("streak_title", lang), rich_quote(body), "🔥")),
        parse_mode=enums.ParseMode.HTML,
    )


@app.on_message(filters.command("weekly"))
async def weekly_gift(client: Client, message: Message):
    lang = await get_effective_lang(message)
    user_id = message.from_user.id
    if user_id in lock and time.time() - lock[user_id] < 5:
        await reply_notice(message, tr("⏰ Please wait before using this command again.", lang))
        return
    lock[user_id] = time.time()

    try:
        user_data = await user_collection.find_one({"id": user_id}, {"last_weekly": 1, "balance": 1})
    except Exception as exc:
        logger.warning("weekly_gift: wallet read failed (%s); answering with a notice", exc)
        return await reply_notice(
            message,
            tr("⚠️ Nyxa's wallet is unreachable right now — try again in a moment.", lang),
            parse_mode=enums.ParseMode.HTML,
        )
    now = datetime.now()
    week_start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    if user_data and "last_weekly" in user_data:
        last_weekly = user_data["last_weekly"]
        if isinstance(last_weekly, str):
            try:
                last_weekly = datetime.fromisoformat(last_weekly)
            except ValueError:
                last_weekly = None
        if last_weekly and last_weekly >= week_start:
            next_week = week_start + timedelta(days=7)
            days_left = max(1, (next_week - now).days)
            await reply_panel(message,
                premium_text(rich_card("Weekly reward claimed", rich_quote(f"Your next reward is available in <b>{days_left} days</b>."), "🎁")),
                parse_mode=enums.ParseMode.HTML,
            )
            return

    try:
        claimed, now = await _claim_gate(user_id, "last_weekly", week_start)
    except Exception as exc:
        logger.warning("weekly_gift: claim gate failed (%s); answering with a notice", exc)
        return await reply_notice(
            message,
            tr("⚠️ Nyxa's wallet is unreachable right now — try again in a moment.", lang),
            parse_mode=enums.ParseMode.HTML,
        )
    if not claimed:
        next_week = week_start + timedelta(days=7)
        days_left = max(1, (next_week - datetime.now()).days)
        await reply_panel(message,
            premium_text(rich_card("Weekly reward claimed", rich_quote(f"Your next reward is available in <b>{days_left} days</b>."), "🎁")),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    _weekly_tier = await _store_db.get_premium_tier(user_id)
    weekly_amount = int(2000 * _premium_tiers.coin_multiplier(_weekly_tier))
    await user_collection.update_one(
        {"id": user_id, "last_weekly": now},
        {"$inc": {"balance": weekly_amount}},
    )
    new_balance, _ = await get_balance(user_id)
    boost_note = (
        f"\n👑 {_premium_tiers.tier_label(_weekly_tier)} boost applied"
        if _weekly_tier else ""
    )
    card = rich_card(
        "Weekly coins received",
        rich_quote(
            f"🎁 Reward: <b>+{weekly_amount:,} coins</b>{boost_note}\n"
            f"💰 Wallet balance: <code>{new_balance:,}</code>"
        ),
        "🎁",
    )
    await reply_panel(message,premium_text(tr(card, lang)), parse_mode=enums.ParseMode.HTML)


def _wallet_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("Exchange", emoji="COIN", style="SUCCESS", callback_data=f"wallet:exchange:{user_id}"),
        premium_button("Bio bonus", emoji="STAR", style="SUCCESS", callback_data=f"wallet:bio:{user_id}"),
    ]])


async def _wallet_panel(user_id: int, first_name: str, lang: str):
    user_balance, user_tokens = await get_balance(user_id)
    user_name = html.escape(first_name or "User")
    card = rich_card(
        "Collector wallet",
        rich_quote(
            f"👤 <b>{user_name}</b>\n"
            f"💰 Coins: <code>{user_balance:,}</code>\n"
            f"⭐ Stars: <code>{user_tokens:,}</code>\n\n"
            f"💱 <i>1 ⭐ = {STARS_PER_COIN:,} 💰 · /exchange (min {MIN_EXCHANGE_STARS})</i>\n"
            f"💫 <i>/bio → +8 ⭐ + 20,000 💰</i>"
        ),
        "👛",
    )
    return card, _wallet_keyboard(user_id)


@app.on_message(filters.command(["balance", "bal"]))
async def balance(client: Client, message: Message):
    user_id = message.from_user.id
    if user_id in lock and time.time() - lock[user_id] < 2:
        return
    lock[user_id] = time.time()
    lang = await get_effective_lang(message, user_id=user_id)
    card, keyboard = await _wallet_panel(user_id, message.from_user.first_name, lang)
    await reply_panel(message, premium_text(tr(card, lang)), parse_mode=enums.ParseMode.HTML, reply_markup=keyboard)


@app.on_callback_query(filters.regex(r"^wallet:(exchange|bio|back):(\d+)$"))
async def wallet_panel_callback(client: Client, callback_query):
    lang = await get_effective_lang(callback_query)
    action, owner_raw = callback_query.matches[0].groups()
    target_user_id = int(owner_raw)
    if getattr(callback_query.from_user, "id", None) != target_user_id:
        await callback_query.answer(tr("This wallet panel is not yours!", lang), show_alert=True)
        return
    if action == "back":
        card, keyboard = await _wallet_panel(target_user_id, callback_query.from_user.first_name, lang)
        await edit_panel(callback_query.message, premium_text(tr(card, lang)), reply_markup=keyboard)
        await callback_query.answer()
        return
    back = InlineKeyboardMarkup([[
        premium_button("Back to wallet", emoji="BACK_ARROW", style="PRIMARY", callback_data=f"wallet:back:{target_user_id}"),
    ]])
    if action == "exchange":
        card = _exchange_card()
    else:
        username = await _get_bot_username(client)
        if not username:
            await callback_query.answer(tr("The bio bonus is unavailable right now.", lang), show_alert=True)
            return
        card = bio_bonus_card(username)
    await edit_panel(callback_query.message, premium_text(tr(card, lang)), reply_markup=back)
    await callback_query.answer()


@app.on_message(filters.command("pay"))
async def pay(client: Client, message: Message):
    lang = await get_effective_lang(message)
    sender_id = message.from_user.id
    if await is_user_blocklisted(sender_id):
        return await reply_notice(message, tr("🚫 Your account is blocklisted. Payments are disabled.", lang))
    if sender_id in lock and time.time() - lock[sender_id] < 3:
        await reply_notice(message, tr("⏰ Please wait before sending another payment.", lang))
        return
    if sender_id in pay_in_flight:
        await reply_notice(message, tr("⏳ Your previous payment is still processing.", lang))
        return

    args = message.command or []
    recipient_id = None
    recipient_name = None
    amount_raw = None

    if message.reply_to_message and message.reply_to_message.from_user:
        if len(args) < 2:
            await reply_notice(message, tr("Usage: Reply to a user with `/pay <amount>`", lang))
            return
        recipient_id = message.reply_to_message.from_user.id
        recipient_name = message.reply_to_message.from_user.first_name or str(recipient_id)
        amount_raw = args[1]
    elif len(args) >= 3:
        target = args[1].strip()
        amount_raw = args[2]
        if target.lstrip("-").isdigit():
            recipient_id = int(target)
            recipient_name = f"User {recipient_id}"
        else:
            uname = target.lstrip("@")
            doc = await user_collection.find_one({"username": uname}, {"id": 1, "first_name": 1})
            if not doc:
                await reply_notice(message, tr("❌ Recipient not found.", lang))
                return
            recipient_id = int(doc["id"])
            recipient_name = doc.get("first_name") or f"@{uname}"
    else:
        await reply_notice(message, tr("Usage: `/pay <amount>` (reply) or `/pay <user_id/@username> <amount>`", lang))
        return

    if recipient_id == sender_id:
        await reply_notice(message, tr("❌ You cannot pay yourself.", lang))
        return
    if await is_user_blocklisted(recipient_id):
        await reply_notice(message, tr("🚫 Recipient is blocklisted and cannot receive payments.", lang))
        return

    try:
        amount = int(amount_raw)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await reply_notice(message, tr("❌ Please enter a valid positive amount.", lang))
        return

    pay_in_flight.add(sender_id)
    lock[sender_id] = time.time()
    try:
        debited = await user_collection.find_one_and_update(
            {"id": sender_id, "balance": {"$gte": amount}},
            {"$inc": {"balance": -amount}},
            return_document=ReturnDocument.AFTER,
        )
        if not debited:
            await reply_notice(message, tr("❌ Insufficient balance.", lang))
            return

        try:
            await user_collection.update_one(
                {"id": recipient_id},
                {"$inc": {"balance": amount}},
                upsert=True,
            )
        except Exception as exc:
            # The sender's debit already went through — put it back so the
            # coins never vanish from the economy.
            logger.exception("Pay rollback: credit to %s failed; refunding sender %s +%s: %s", recipient_id, sender_id, amount, exc)
            try:
                await user_collection.update_one(
                    {"id": sender_id},
                    {"$inc": {"balance": amount}},
                )
            except Exception:
                logger.exception("Pay rollback FAILED; %s coins are missing (sender %s)", amount, sender_id)
                await notify_owner_alert(
                    "pay-rollback-failed",
                    "Pay rollback FAILED — coins are missing",
                    f"sender={sender_id} recipient={recipient_id} amount={amount:,}",
                )
            await reply_notice(message, tr("❌ The payment failed — you were not charged.", lang))
            return
        sender_name = html.escape(message.from_user.first_name or "User")
        safe_recipient = html.escape(str(recipient_name))
        payment_card = rich_card(
            "Payment complete",
            rich_quote(
                f"👤 From: <b>{sender_name}</b>\n"
                f"🎁 To: <b>{safe_recipient}</b>\n"
                f"💸 Amount: <b>{amount:,} coins</b>"
            ),
            "💸",
        )
        await reply_panel(message,
            premium_text(tr(payment_card, lang)),
            parse_mode=enums.ParseMode.HTML,
        )
        try:
            await send_panel(client,
                recipient_id,
                premium_text(
                    tr_panel(
                        rich_card(
                            "Payment received",
                            f"You received <b>{amount:,} coins</b> from {sender_name}.",
                            "💰",
                        ),
                        lang,
                    )
                ),
                parse_mode=enums.ParseMode.HTML,
            )
        except PeerIdInvalid:
            pass
        except Exception:
            pass
    finally:
        pay_in_flight.discard(sender_id)


def _exchange_card() -> str:
    """Plain Telegram HTML: a normal blockquote, no rich-message escaping."""
    swap = (
        f"<b>💰 Rate</b> — 1 ⭐ = <code>{STARS_PER_COIN:,}</code> coins\n"
        f"<b>📉 Minimum</b> — <code>{MIN_EXCHANGE_STARS}</code> ⭐ per swap\n"
        f"<b>✨ Example</b> — /exchange {MIN_EXCHANGE_STARS} → <code>{MIN_EXCHANGE_STARS * STARS_PER_COIN:,}</code> coins"
    )
    return (
        "<b>💱 STARS → COINS</b>\n"
        "<i>Convert Stars into spendable coins.</i>\n"
        f"<blockquote>{swap}</blockquote>\n"
        "<b>⭐ How to earn Stars</b>\n"
        "• /refer — 25 ⭐ + 1,000 💰 per invite\n"
        "• /bio — +8 ⭐ + 20,000 💰 (one-time)"
    )


@app.on_message(filters.command(["exchange", "exch"]))
async def exchange_stars(client: Client, message: Message):
    """Convert Stars to Coins: /exchange <stars> (min 100 ⭐, 1 ⭐ = 1,000 coins)."""
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    user_id = message.from_user.id
    args = list((message.command or [])[1:])
    amount = None
    if args:
        raw = args[0].replace(",", "").strip()
        if raw.isdigit():
            amount = int(raw)
    if amount is None:
        return await reply_panel(
            message,
            premium_text(tr(_exchange_card(), lang)),
            parse_mode=enums.ParseMode.HTML,
        )
    if amount < MIN_EXCHANGE_STARS:
        return await reply_notice(
            message,
            tr(f"❌ Minimum exchange is {MIN_EXCHANGE_STARS} ⭐ (you tried {amount} ⭐).", lang),
        )
    earned = amount * STARS_PER_COIN
    # Atomic debit: only succeeds when the wallet actually holds `amount` Stars.
    result = await user_collection.update_one(
        {"id": user_id, "tokens": {"$gte": amount}},
        {"$inc": {"tokens": -amount, "balance": earned}},
    )
    if result.matched_count == 0:
        _, current_stars = await get_balance(user_id)
        return await reply_panel(
            message,
            premium_text(rich_card(
                "Not enough Stars",
                rich_quote(tr(f"You have ⭐ <b>{current_stars:,}</b> Stars. You need <b>{amount:,}</b> ⭐ — earn more from referrals (/refer).", lang)),
                "⚠️",
            )),
            parse_mode=enums.ParseMode.HTML,
        )
    new_coins, new_stars = await get_balance(user_id)
    body = (
        f"💱 <b>Exchange complete!</b>\n\n"
        f"⭐ <b>-{amount:,} Stars</b>\n"
        f"💰 <b>+{earned:,} Coins</b>\n\n"
        f"⭐ Stars left: <code>{new_stars:,}</code>\n"
        f"💰 Coins: <code>{new_coins:,}</code>"
    )
    return await reply_panel(
        message,
        premium_text(rich_card("Exchange complete", rich_quote(tr(body, lang)), "💱")),
        parse_mode=enums.ParseMode.HTML,
    )

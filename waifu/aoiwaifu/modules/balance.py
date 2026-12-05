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
import uuid
from pyrogram import Client, enums, filters
from pyrogram.errors import PeerIdInvalid
from pyrogram.types import InlineKeyboardMarkup, Message

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.aoi_lang import get_effective_lang, t, tr, tr_panel
import logging

from aoiwaifu.unit import store_db as _store_db
from aoiwaifu.unit import store_logic as _store_logic
from aoiwaifu.unit import economy as _store_economy
from aoiwaifu.unit import premium_tiers as _premium_tiers
from aoiwaifu.unit.economy import apply_wallet_delta, claim_wallet_reward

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
    if session is not None:
        # Kept for legacy callers that explicitly run inside a Mongo
        # transaction; the durable outbox path below is used otherwise.
        await user_collection.update_one(
            {"id": uid},
            {"$inc": {"balance": coins_delta, "tokens": dollars_delta}},
            upsert=True,
            session=session,
        )
        new_coins, new_dollars = await get_balance(uid)
        return {
            "ok": True,
            "credited": True,
            "already_credited": False,
            "balance": new_coins,
            "tokens": new_dollars,
        }
    key = str(payout_key or uuid.uuid4())
    outcome = await apply_wallet_delta(
        uid,
        f"credit:{key}",
        coins=coins_delta,
        tokens=dollars_delta,
    )
    return {
        "ok": bool(outcome.get("ok")),
        "credited": bool(outcome.get("applied")),
        "already_credited": bool(outcome.get("already_applied")),
        "balance": int(outcome.get("balance", 0) or 0),
        "tokens": int(outcome.get("tokens", 0) or 0),
    }


@app.on_message(filters.command(["dailygift", "daily"]))
async def daily_gift(client: Client, message: Message):
    lang = await get_effective_lang(message)
    user_id = message.from_user.id
    if user_id in lock and time.time() - lock[user_id] < 5:
        await reply_notice(message, tr("⏰ Please wait before using this command again.", lang))
        return
    lock[user_id] = time.time()

    now = datetime.now()
    today = now.date()
    today_start = datetime.combine(today, datetime.min.time())
    async with _store_db.user_lock(user_id):
        user_data = await user_collection.find_one(
            {"id": user_id},
            {"last_daily": 1, "daily_streak": 1, "longest_daily_streak": 1, "balance": 1},
        ) or {}
        if _as_date(user_data.get("last_daily")) == today:
            await _daily_claimed_panel(message, lang)
            return

        # Resolve premium before the claim. The store lock serializes magnet
        # consumption with another daily tap in this process; Mongo's date CAS
        # remains the cross-process duplicate guard.
        premium_tier = await _store_db.get_premium_tier(user_id)
        await _store_db.ensure_migrated(user_id)
        magnet_taken, _ = await _store_db.consume_item_unlocked(user_id, "magnet", 1)
        daily_amount = 100
        magnet_note = ""
        if magnet_taken:
            daily_amount += _store_logic.MAGNET_BONUS
            magnet_note = f"🧲 Coin Magnet: +{_store_logic.MAGNET_BONUS:,} coins\n"
        premium_note = ""
        if premium_tier:
            boosted = int(daily_amount * _premium_tiers.coin_multiplier(premium_tier))
            premium_note = f"👑 {_premium_tiers.tier_label(premium_tier)} boost: +{boosted - daily_amount:,} coins\n"
            daily_amount = boosted
        streak = _daily_streak_after_claim(
            user_data.get("last_daily"), user_data.get("daily_streak", 0), today
        )
        best_streak = max(streak, int(user_data.get("longest_daily_streak", 0) or 0))
        try:
            claim = await claim_wallet_reward(
                user_id,
                f"daily:{user_id}:{today.isoformat()}",
                claim_field="last_daily",
                window_start=today_start,
                claimed_at=now,
                coins=daily_amount,
                extra_set={"daily_streak": streak, "longest_daily_streak": best_streak},
            )
        except Exception as exc:
            logger.warning("daily_gift: durable claim remains pending (%s)", type(exc).__name__)
            return await reply_notice(
                message,
                tr("⚠️ Your daily reward is being secured. Please wait a moment before retrying.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
        if not claim.get("ok") or not claim.get("claimed"):
            await _daily_claimed_panel(message, lang)
            return
        new_balance = int(claim.get("balance", 0) or 0)
    card = rich_card(
        t("daily_reward_title", lang),
        rich_quote(
            f"🎁 {t('daily_reward_line', lang, amount=f'{daily_amount:,}')}\n"
            f"{magnet_note}"
            f"{premium_note}"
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
    _weekly_tier = await _store_db.get_premium_tier(user_id)
    weekly_amount = int(2000 * _premium_tiers.coin_multiplier(_weekly_tier))
    try:
        claim = await claim_wallet_reward(
            user_id,
            f"weekly:{user_id}:{week_start.date().isoformat()}",
            claim_field="last_weekly",
            window_start=week_start,
            claimed_at=now,
            coins=weekly_amount,
        )
    except Exception as exc:
        logger.warning("weekly_gift: durable claim remains pending (%s)", type(exc).__name__)
        return await reply_notice(
            message,
            tr("⚠️ Your weekly reward is being secured. Please wait a moment before retrying.", lang),
            parse_mode=enums.ParseMode.HTML,
        )
    if not claim.get("ok") or not claim.get("claimed"):
        next_week = week_start + timedelta(days=7)
        days_left = max(1, (next_week - datetime.now()).days)
        await reply_panel(message,
            premium_text(rich_card("Weekly reward claimed", rich_quote(f"Your next reward is available in <b>{days_left} days</b>."), "🎁")),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    new_balance = int(claim.get("balance", 0) or 0)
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
        operation_id = f"pay:{sender_id}:{int(message.chat.id)}:{int(message.id)}"
        try:
            transfer = await _store_economy.create_wallet_transfer(
                operation_id, sender_id, recipient_id, amount
            )
        except Exception as exc:
            # The durable transfer record and wallet operation keys let the
            # recovery worker finish an uncertain debit/credit safely.
            logger.warning("Payment %s remains pending (%s)", operation_id, type(exc).__name__)
            return await reply_notice(
                message,
                tr("⏳ This payment may still be processing. Please do not submit it again; Nyxa will safely retry it.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
        if transfer.get("status") == "failed":
            if transfer.get("reason") == "insufficient_balance":
                return await reply_notice(message, tr("❌ Insufficient balance.", lang))
            return await reply_notice(message, tr("❌ The payment could not be completed.", lang))
        if transfer.get("status") != "complete":
            return await reply_notice(
                message,
                tr("⏳ This payment is still processing. Please do not submit it again; Nyxa will safely retry it.", lang),
                parse_mode=enums.ParseMode.HTML,
            )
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

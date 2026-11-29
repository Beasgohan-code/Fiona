"""Jackpot slot — spin one animated 🎰 for a daily 2,000-coin prize.

Rules (matches the /jackpot card):
  • The bot sends ONE real animated 🎰 slot message (send_dice); its 1–64
    value IS the score.
  • A score of 16+ wins the 2,000-coin jackpot.
  • Otherwise the payout is 5× your score.
  • Maximum 2 plays per day (UTC), stored per user in MongoDB.
"""
from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone

from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardMarkup, Message

from pymongo import ReturnDocument

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    premium_text,
    reply_notice,
    reply_panel,
    rich_card,
    sans_bold,
    rich_quote,
)

JACKPOT_DAILY_LIMIT = 2
JACKPOT_REWARD = 2_000
JACKPOT_MIN_SCORE = 16
JACKPOT_MULTIPLIER = 5

def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _until_midnight_utc(now: datetime) -> tuple[int, int]:
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    remaining = max(0, int((midnight - now).total_seconds()))
    hours, remainder = divmod(remaining, 3600)
    return hours, remainder // 60


def _rules_line() -> str:
    return (
        f"<i>{JACKPOT_MIN_SCORE}+ = <b>{JACKPOT_REWARD:,} coins</b> jackpot · "
        f"otherwise {JACKPOT_MULTIPLIER}× your score · max {JACKPOT_DAILY_LIMIT} plays per day</i>"
    )


def _result_card(first_name: str, score: int, payout: int, jackpot: bool, balance: int, plays_left: int):
    first = html.escape(first_name or "Collector")
    if jackpot:
        outcome = f"🎉 <b>{first}, JACKPOT!</b>\n🏆 Payout: <code>+{payout:,} coins</code>"
    else:
        outcome = f"💫 <b>Nice spin, {first}!</b>\n💸 Payout: {JACKPOT_MULTIPLIER} × <code>{score}</code> = <code>+{payout:,} coins</code>"
    body = "\n\n".join((
        f"<i>Spin the jackpot slot — {JACKPOT_MIN_SCORE}+ wins the {JACKPOT_REWARD:,}-coin jackpot.</i>",
        f"<b>{sans_bold('SCORE')}</b>  <code>{score}</code>",
        outcome,
        f"💰 Wallet: <code>{balance:,}</code>\n🎯 Plays left today: <code>{plays_left} / {JACKPOT_DAILY_LIMIT}</code>",
        _rules_line(),
    ))
    return rich_card(sans_bold("JACKPOT"), body, "🎰")


def _limit_card(now: datetime):
    hours, minutes = _until_midnight_utc(now)
    body = "\n\n".join((
        f"<i>Spin the jackpot slot — {JACKPOT_MIN_SCORE}+ wins the {JACKPOT_REWARD:,}-coin jackpot.</i>",
        rich_quote(f"🕓 Daily limit reached: <code>{JACKPOT_DAILY_LIMIT} / {JACKPOT_DAILY_LIMIT}</code> plays used.\nNext jackpot unlocks in <b>{hours}h {minutes}m</b> (00:00 UTC)."),
        _rules_line(),
    ))
    return rich_card(sans_bold("JACKPOT"), body, "⏳")


def _roll_keyboard(user_id: int, plays_left: int):
    if plays_left <= 0:
        return None
    return InlineKeyboardMarkup([[
        premium_button(
            f"Spin again ({plays_left} left)",
            emoji="DICE_LUCK",
            style="PRIMARY",
            callback_data=f"jackpot_roll:{int(user_id)}",
        ),
    ]])


async def _send_slot(client, chat_id: int) -> int | None:
    """Send the animated 🎰 slot and return its 1–64 value; None on failure.

    The slot is sent BEFORE any play is consumed, so a Telegram-side failure
    never eats a daily play.
    """
    try:
        sent = await client.send_dice(chat_id=chat_id, emoji="🎰")
    except Exception:
        return None
    dice = getattr(sent, "dice", None)
    try:
        value = int(getattr(dice, "value", None))
    except (TypeError, ValueError):
        return None
    return value if 1 <= value <= 64 else None


async def _attempt_roll(user_id: int, first_name: str, score: int):
    """Advance one play atomically; returns (panel_text, plays_left, payout)."""
    uid = int(user_id)
    now = datetime.now(timezone.utc)
    today = _today_utc()
    await user_collection.update_one(
        {"id": uid}, {"$setOnInsert": {"id": uid, "balance": 0}}, upsert=True
    )
    user = await user_collection.find_one(
        {"id": uid}, {"jackpot_date": 1, "jackpot_count": 1, "balance": 1}
    ) or {}
    plays = int(user.get("jackpot_count") or 0) if user.get("jackpot_date") == today else 0
    if plays >= JACKPOT_DAILY_LIMIT:
        return _limit_card(now), 0, None

    jackpot = score >= JACKPOT_MIN_SCORE
    payout = JACKPOT_REWARD if jackpot else score * JACKPOT_MULTIPLIER
    new_plays = plays + 1
    if plays == 0:
        claim_filter = {
            "id": uid,
            "$or": [
                {"jackpot_date": {"$ne": today}},
                {"jackpot_date": {"$exists": False}},
            ],
        }
    else:
        claim_filter = {"id": uid, "jackpot_date": today, "jackpot_count": plays}
    updated = await user_collection.find_one_and_update(
        claim_filter,
        {
            "$set": {"jackpot_date": today, "jackpot_count": new_plays},
            "$inc": {"balance": payout},
        },
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        # Lost the race against a parallel tap/message; treat as no roll consumed.
        return (
            rich_card(
                sans_bold("JACKPOT"),
                rich_quote("A roll was already recorded for your account this moment. Try again in a second."),
                "⏳",
            ),
            0,
            None,
        )
    balance = int(updated.get("balance", 0) or 0)
    plays_left = JACKPOT_DAILY_LIMIT - new_plays
    return _result_card(first_name, score, payout, jackpot, balance, plays_left), plays_left, payout


@app.on_message(filters.command(["jackpot"]))
async def jackpot_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    if await is_user_blocklisted(uid):
        return await reply_notice(message, tr("🚫 Your account is not eligible for economy rewards.", lang))

    first_name = message.from_user.first_name or "Collector"
    score = await _send_slot(client, message.chat.id)
    if score is None:
        return await reply_notice(message, tr("⚠️ The jackpot slot refused to spin. Your play was not consumed — try again.", lang))
    card, plays_left, _payout = await _attempt_roll(uid, first_name, score)
    await reply_panel(
        message,
        premium_text(tr_panel(card, lang)),
        parse_mode=enums.ParseMode.HTML,
        reply_markup=_roll_keyboard(uid, plays_left),
    )


@app.on_callback_query(filters.regex(r"^jackpot_roll:(\d+)$"))
async def jackpot_roll_callback(client: Client, callback_query):
    if not callback_query.from_user or not callback_query.message:
        return
    lang = await get_effective_lang(callback_query)
    target_uid = int(callback_query.matches[0].group(1))
    if int(callback_query.from_user.id) != target_uid:
        return await callback_query.answer("This jackpot belongs to someone else — press /jackpot yourself!", show_alert=True)
    if await is_user_blocklisted(target_uid):
        return await callback_query.answer("Your account is not eligible for economy rewards.", show_alert=True)

    first_name = callback_query.from_user.first_name or "Collector"
    if callback_query.message:
        score = await _send_slot(client, callback_query.message.chat.id)
    else:
        score = None
    if score is None:
        return await callback_query.answer("The jackpot slot refused to spin — play not consumed. Try again.", show_alert=True)
    card, plays_left, _payout = await _attempt_roll(target_uid, first_name, score)
    try:
        await edit_panel(
            callback_query.message,
            premium_text(tr_panel(card, lang)),
            reply_markup=_roll_keyboard(target_uid, plays_left),
        )
    finally:
        await callback_query.answer()

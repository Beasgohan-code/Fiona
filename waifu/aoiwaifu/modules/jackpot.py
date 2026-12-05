"""Jackpot dice — roll three dice for a daily 2,000-coin prize.

Rules (matches the classic /jackpot card):
  • Roll 3 six-sided dice.
  • A score of 16+ (6-6-4 or better) wins the 2,000-coin jackpot.
  • Otherwise the payout is 5× your dice score.
  • Maximum 2 plays per day (UTC), stored per user in MongoDB.
"""
from __future__ import annotations

import html
import random
from datetime import datetime, timedelta, timezone

from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardMarkup, Message

from pymongo import ReturnDocument

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.config import WAIFU_JACKPOT_IMAGE
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.lucky_hour import lucky_multiplier, lucky_hour_label
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    premium_text,
    reply_notice,
    reply_panel,
    reply_photo_panel,
    rich_card,
    sans_bold,
    rich_quote,
)

JACKPOT_DAILY_LIMIT = 2
JACKPOT_REWARD = 2_000
JACKPOT_MIN_SCORE = 16
JACKPOT_MULTIPLIER = 5

JACKPOT_IMAGE_URL = WAIFU_JACKPOT_IMAGE

_rng = random.SystemRandom()


def _until_midnight_utc(now: datetime) -> tuple[int, int]:
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    remaining = max(0, int((midnight - now).total_seconds()))
    hours, remainder = divmod(remaining, 3600)
    return hours, remainder // 60


def _rules_line() -> str:
    return (
        f"<i>{JACKPOT_MIN_SCORE}+ (6-6-4 or better) = <b>{JACKPOT_REWARD:,} coins</b> jackpot · "
        f"otherwise {JACKPOT_MULTIPLIER}× your dice score · max {JACKPOT_DAILY_LIMIT} plays per day</i>"
    )


def _score_meter(score: int) -> tuple[str, int]:
    """10-block visual for how close the roll is to the jackpot threshold."""
    frac = max(0.0, min(1.0, score / JACKPOT_MIN_SCORE))
    filled = round(frac * 10)
    return "🟩" * filled + "⬛" * (10 - filled), int(round(frac * 100))


def _plays_dots(plays_left: int) -> str:
    """● for each play used today, ○ for each one still left."""
    used = max(0, min(JACKPOT_DAILY_LIMIT, JACKPOT_DAILY_LIMIT - plays_left))
    return "●" * used + "○" * max(0, plays_left)


def _result_card(first_name: str, dice: list[int], payout: int, jackpot: bool, balance: int, plays_left: int, *,
                 lucky_mult: int = 1, now: datetime | None = None):
    score = sum(dice)
    first = html.escape(first_name or "Collector")
    dice_row = "    ".join(f"🎲 <b>{face}</b>" for face in dice)
    bar, pct = _score_meter(score)
    lucky_note = f"\n🍀 <i>Lucky Hour ×{lucky_mult} was active!</i>" if lucky_mult > 1 else ""
    shown_multiplier = f" × {lucky_mult}" if lucky_mult > 1 else ""
    if jackpot:
        outcome = (
            f"🎉 <b>{first}, JACKPOT!</b>\n"
            f"🏆 <b>Payout:</b> <code>+{payout:,} coins</code>{lucky_note}"
        )
    else:
        away = JACKPOT_MIN_SCORE - score
        outcome = (
            f"💫 <b>Nice roll, {first}!</b>\n"
            f"💸 <b>Payout:</b> {JACKPOT_MULTIPLIER} × <code>{score}</code>{shown_multiplier} = <code>+{payout:,} coins</code>{lucky_note}\n"
            f"🔥 <b>{away} away</b> from the {JACKPOT_REWARD:,}-coin jackpot!"
        )
    body = "\n\n".join((
        dice_row,
        f"<b>{sans_bold('SCORE')}</b>  <code>{score}</code>\n{bar} <code>{pct}%</code>",
        outcome,
        f"💰 Wallet: <code>{balance:,}</code>\n🎯 Plays: {_plays_dots(plays_left)} <code>{plays_left} left</code>",
        _rules_line() + f"\n🍀 <i>Today's Lucky Hour (×2): {lucky_hour_label(now)}</i>",
    ))
    return rich_card(sans_bold("JACKPOT"), body, "🎰")


def _limit_card(now: datetime):
    hours, minutes = _until_midnight_utc(now)
    body = "\n\n".join((
        rich_quote(f"🕓 Daily limit reached: <code>{JACKPOT_DAILY_LIMIT} / {JACKPOT_DAILY_LIMIT}</code> plays used.\nNext jackpot unlocks in <b>{hours}h {minutes}m</b> (00:00 UTC)."),
        _rules_line() + f"\n🍀 <i>Today's Lucky Hour (×2): {lucky_hour_label(now)}</i>",
    ))
    return rich_card(sans_bold("JACKPOT"), body, "⏳")


async def _send_card(message, card: str, lang: str, keyboard) -> None:
    """Photo-banner card with a text-panel fallback — bad art never costs the roll."""
    text = premium_text(tr_panel(card, lang))
    if JACKPOT_IMAGE_URL:
        try:
            await reply_photo_panel(
                message,
                photo=JACKPOT_IMAGE_URL,
                caption=text,
                reply_markup=keyboard,
                parse_mode=enums.ParseMode.HTML,
            )
            return
        except Exception:
            pass
    await reply_panel(
        message,
        text,
        reply_markup=keyboard,
        parse_mode=enums.ParseMode.HTML,
    )


def _roll_keyboard(user_id: int, plays_left: int):
    if plays_left <= 0:
        return None
    return InlineKeyboardMarkup([[
        premium_button(
            f"Roll again ({plays_left} left)",
            emoji="DICE_LUCK",
            style="PRIMARY",
            callback_data=f"jackpot_roll:{int(user_id)}",
        ),
    ]])


async def _attempt_roll(user_id: int, first_name: str):
    """Advance one play atomically; returns (panel_text, plays_left) or a limit panel."""
    uid = int(user_id)
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    await user_collection.update_one(
        {"id": uid}, {"$setOnInsert": {"id": uid, "balance": 0}}, upsert=True
    )
    user = await user_collection.find_one(
        {"id": uid}, {"jackpot_date": 1, "jackpot_count": 1, "balance": 1}
    ) or {}
    plays = int(user.get("jackpot_count") or 0) if user.get("jackpot_date") == today else 0
    if plays >= JACKPOT_DAILY_LIMIT:
        return _limit_card(now), 0, None

    dice = [_rng.randint(1, 6) for _ in range(3)]
    score = sum(dice)
    jackpot = score >= JACKPOT_MIN_SCORE
    lucky_mult = lucky_multiplier(now)
    payout = (JACKPOT_REWARD if jackpot else score * JACKPOT_MULTIPLIER) * lucky_mult
    new_plays = plays + 1
    if plays == 0:
        claim_filter = {
            "id": uid,
            "$or": [
                {"jackpot_date": {"$lt": today}},
                {"jackpot_date": None},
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
    return _result_card(first_name, dice, payout, jackpot, balance, plays_left, lucky_mult=lucky_mult, now=now), plays_left, payout


@app.on_message(filters.command(["jackpot"]))
async def jackpot_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    if await is_user_blocklisted(uid):
        return await reply_notice(message, tr("🚫 Your account is not eligible for economy rewards.", lang))

    first_name = message.from_user.first_name or "Collector"
    card, plays_left, _payout = await _attempt_roll(uid, first_name)
    await _send_card(message, card, lang, _roll_keyboard(uid, plays_left))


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
    card, plays_left, _payout = await _attempt_roll(target_uid, first_name)
    try:
        await edit_panel(
            callback_query.message,
            premium_text(tr_panel(card, lang)),
            reply_markup=_roll_keyboard(target_uid, plays_left),
        )
    finally:
        await callback_query.answer()

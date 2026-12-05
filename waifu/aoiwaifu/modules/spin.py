"""Daily coin spin adapted to Nyxa's Mongo-backed economy."""
from __future__ import annotations


from aoiwaifu.unit.rich_ui import (
    reply_panel,
    reply_photo_panel,
    premium_text,
    rich_card,
    rich_quote,
    reply_notice,
)
import html
import random
from datetime import datetime, timedelta, timezone

from pyrogram import Client, enums, filters
from pyrogram.types import Message
from pymongo import ReturnDocument

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.config import WAIFU_SPIN_IMAGE
from aoiwaifu.unit import premium_tiers as _premium_tiers
from aoiwaifu.unit import store_db as _store_db
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.lucky_hour import lucky_multiplier, lucky_hour_label

SPIN_COOLDOWN = timedelta(hours=24)
SPIN_REWARDS = (50, 100, 250, 500, 1_000, 2_500)
SPIN_WEIGHTS = (35, 30, 18, 10, 5, 2)

SPIN_IMAGE_URL = WAIFU_SPIN_IMAGE


def _wheel_row(base_reward: int) -> str:
    """Every wheel segment with the one that hit marked 👉."""
    cells = []
    for value in SPIN_REWARDS:
        label = f"{value:,}"
        cells.append(f"👉 <b>{label}</b> 👈" if value == base_reward else label)
    return " · ".join(cells)


async def _send_card(message, card: str, lang: str) -> None:
    """Photo-banner card with a text-panel fallback — bad art never costs the spin."""
    text = premium_text(tr_panel(card, lang))
    if SPIN_IMAGE_URL:
        try:
            await reply_photo_panel(
                message,
                photo=SPIN_IMAGE_URL,
                caption=text,
                parse_mode=enums.ParseMode.HTML,
            )
            return
        except Exception:
            pass
    await reply_panel(message, text, parse_mode=enums.ParseMode.HTML)


def _as_utc(value) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@app.on_message(filters.command("spin"))
async def daily_spin(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    user_id = int(message.from_user.id)
    if await is_user_blocklisted(user_id):
        return await reply_notice(message, tr("🚫 Your account is not eligible for economy rewards.", lang))

    # Ensure there is a document before doing the compare-and-set below.
    await user_collection.update_one(
        {"id": user_id}, {"$setOnInsert": {"id": user_id, "balance": 0}}, upsert=True
    )
    user = await user_collection.find_one({"id": user_id}, {"last_spin": 1, "balance": 1}) or {}
    now = datetime.now(timezone.utc)
    previous = user.get("last_spin")
    previous_utc = _as_utc(previous)
    lucky_schedule = f"🍀 <i>Today's Lucky Hour (×2): {lucky_hour_label(now)}</i>"
    if previous_utc and now < previous_utc + SPIN_COOLDOWN:
        remaining = previous_utc + SPIN_COOLDOWN - now
        hours, remainder = divmod(max(0, int(remaining.total_seconds())), 3600)
        minutes = remainder // 60
        card = rich_card(
            "Daily spin used",
            rich_quote(f"🕓 Your next spin is ready in <b>{hours}h {minutes}m</b>.") + f"\n\n{lucky_schedule}",
            "⏳",
        )
        return await _send_card(message, card, lang)

    base_reward = random.choices(SPIN_REWARDS, weights=SPIN_WEIGHTS, k=1)[0]
    premium_tier = await _store_db.get_premium_tier(user_id)
    coin_mult = _premium_tiers.coin_multiplier(premium_tier)
    lucky_mult = lucky_multiplier(now)
    reward = int(base_reward * coin_mult * lucky_mult)
    claim_filter = {"id": user_id}
    claim_filter["last_spin"] = previous if "last_spin" in user else {"$exists": False}
    updated = await user_collection.find_one_and_update(
        claim_filter,
        {"$set": {"last_spin": now}, "$inc": {"balance": reward}},
        return_document=ReturnDocument.AFTER,
    )
    if not updated:
        card = rich_card(
            "Spin already claimed",
            rich_quote("A spin was recorded for your account. Check again tomorrow."),
            "⏳",
        )
        return await _send_card(message, card, lang)

    first_name = html.escape(message.from_user.first_name or "Collector")
    new_balance = int(updated.get("balance", 0) or 0)
    lucky_note = f"\n🍀 <i>Lucky Hour ×{lucky_mult} was active!</i>" if lucky_mult > 1 else ""
    body = "\n\n".join(
        (
            rich_quote(f"🎉 <b>{first_name}</b>, the wheel chose you!"),
            f"🎡 {_wheel_row(base_reward)}",
            rich_quote(
                f"🏆 Payout: <b>+{reward:,} coins</b>"
                + (f" <i>(👑 {_premium_tiers.tier_label(premium_tier)} boost applied)</i>" if premium_tier else "")
                + f"\n💰 Wallet balance: <code>{new_balance:,}</code>"
                + lucky_note
            ),
            "<i>Your next spin unlocks in 24 hours.</i>\n" + lucky_schedule,
        )
    )
    await _send_card(message, rich_card("Daily spin", body, "🎰"), lang)

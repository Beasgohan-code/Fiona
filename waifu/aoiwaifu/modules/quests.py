"""/quests — three daily tasks, one coin reward.

Spin once, claim a character, and sell a duplicate today; then claim
+500 coins. Progress is derived from the existing per-user timestamps
(last_spin / daily_claim_date / last_sell), and the reward claim is
date-gated so it can only be paid once per UTC day.
"""
from __future__ import annotations

from datetime import datetime, timezone

from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardMarkup, Message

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
    rich_section,
)

QUEST_REWARD = 500
_QUEST_PROJECTION = {"last_spin": 1, "daily_claim_date": 1, "daily_claim_count": 1, "last_sell": 1, "quests_claimed_date": 1}


def _today_str(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime("%Y-%m-%d")


def _is_today(value, today: str) -> bool:
    if isinstance(value, datetime):
        v = value
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        return v.astimezone(timezone.utc).strftime("%Y-%m-%d") == today
    return str(value or "") == today


def _quest_progress(user: dict, today: str) -> tuple[bool, bool, bool]:
    spun = _is_today(user.get("last_spin"), today)
    claimed = str(user.get("daily_claim_date") or "") == today and int(user.get("daily_claim_count", 0) or 0) >= 1
    sold = _is_today(user.get("last_sell"), today)
    return spun, claimed, sold


def _quest_card(spun: bool, claimed: bool, sold: bool, already_claimed: bool) -> str:
    def mark(done: bool) -> str:
        return "✅" if done else "⬜"

    body = "\n\n".join((
        rich_section("Today's quests", "📜"),
        f"{mark(spun)} Spin the wheel — <code>/spin</code>\n"
        f"{mark(claimed)} Claim a character — <code>/hclaim</code>\n"
        f"{mark(sold)} Sell a duplicate — <code>/sell</code>",
        f"🎁 Reward: <code>+{QUEST_REWARD:,} coins</code>"
        + (" — <b>claimed today!</b>" if already_claimed else (" — <b>ready to claim!</b>" if all((spun, claimed, sold)) else ""))
        + "\n<i>Quests reset at midnight UTC.</i>",
    ))
    return rich_card("DAILY QUESTS", body, "📜")


@app.on_message(filters.command(["quests"]))
async def quests_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    if await is_user_blocklisted(uid):
        return await reply_notice(message, tr("🚫 Your account is not eligible for economy rewards.", lang))
    today = _today_str()
    user = await user_collection.find_one({"id": uid}, _QUEST_PROJECTION) or {}
    spun, claimed, sold = _quest_progress(user, today)
    already = user.get("quests_claimed_date") == today
    keyboard = None
    if all((spun, claimed, sold)) and not already:
        keyboard = InlineKeyboardMarkup([[
            premium_button(f"Claim +{QUEST_REWARD:,} coins", emoji="GIFT", style="SUCCESS", callback_data=f"quest_claim:{uid}"),
        ]])
    await reply_panel(
        message,
        premium_text(tr_panel(_quest_card(spun, claimed, sold, already), lang)),
        reply_markup=keyboard,
        parse_mode=enums.ParseMode.HTML,
    )


@app.on_callback_query(filters.regex(r"^quest_claim:([0-9]+)$"))
async def quest_claim_callback(client: Client, callback_query):
    if not callback_query.from_user or not callback_query.message:
        return
    lang = await get_effective_lang(callback_query)
    uid = int(callback_query.from_user.id)
    if str(uid) != callback_query.matches[0].group(1):
        return await callback_query.answer(tr("This quest card belongs to someone else.", lang), show_alert=True)
    if await is_user_blocklisted(uid):
        return await callback_query.answer(tr("Your account is not eligible for economy rewards.", lang), show_alert=True)
    today = _today_str()
    user = await user_collection.find_one({"id": uid}, _QUEST_PROJECTION) or {}
    if not all(_quest_progress(user, today)):
        return await callback_query.answer(tr("Finish all 3 quests first!", lang), show_alert=True)
    if user.get("quests_claimed_date") == today:
        return await callback_query.answer(tr("Already claimed today.", lang), show_alert=True)
    claimed = await user_collection.update_one(
        {
            "_id": user["_id"],
            "last_spin": user["last_spin"],
            "daily_claim_date": today,
            "daily_claim_count": {"$gte": 1},
            "last_sell": user["last_sell"],
            "quests_claimed_date": {"$ne": today},
        },
        {"$set": {"quests_claimed_date": today}, "$inc": {"balance": QUEST_REWARD}},
    )
    if not claimed.matched_count:
        return await callback_query.answer(tr("Quest progress changed. Reopen /quests to check your reward.", lang), show_alert=True)
    await callback_query.answer(tr(f"🎁 +{QUEST_REWARD:,} quest coins claimed!", lang))
    await edit_panel(callback_query.message, premium_text(tr_panel(_quest_card(True, True, True, True), lang)))

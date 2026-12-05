"""/milestones — one-time coin rewards for growing your collection.

Reach 10 / 50 / 100 / 500 unique characters and claim the reward once.
Claims are atomic ($addToSet + $inc under a $ne filter), so a double-tap
can never pay twice.
"""
from __future__ import annotations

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
    rich_progress_bar,
    rich_section,
)

# (unique characters required, coin reward)
MILESTONES = ((10, 100), (50, 500), (100, 1_500), (500, 5_000))


def _unique_count(characters) -> int:
    seen = set()
    for char in characters or []:
        if isinstance(char, dict) and char.get("id") is not None:
            seen.add(str(char.get("id")))
    return len(seen)


def _milestone_card(unique: int, claimed: set[int]) -> str:
    rows = []
    for goal, reward in MILESTONES:
        if goal in claimed:
            status = "✅ Claimed"
        elif unique >= goal:
            status = "🎁 Ready!"
        else:
            status = "🔒 Locked"
        rows.append(
            f"{status}  <b>{goal:,}</b> unique → <code>+{reward:,} coins</code>\n"
            f"<code>{rich_progress_bar(min(unique, goal), goal, 10)}</code> <code>{min(unique, goal):,}/{goal:,}</code>"
        )
    body = "\n\n".join((
        f"🎴 <b>{unique:,}</b> unique characters collected",
        rich_section("Rewards", "🏆"),
        "\n\n".join(rows),
    ))
    return rich_card("COLLECTION MILESTONES", body, "🏆")


def _milestone_keyboard(uid: int, unique: int, claimed: set[int]):
    rows = []
    for goal, _reward in MILESTONES:
        if unique >= goal and goal not in claimed:
            rows.append([premium_button(
                f"Claim {goal:,}",
                emoji="GIFT",
                style="SUCCESS",
                callback_data=f"ms_claim:{uid}:{goal}",
            )])
    return InlineKeyboardMarkup(rows) if rows else None


@app.on_message(filters.command(["milestones"]))
async def milestones_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    if await is_user_blocklisted(uid):
        return await reply_notice(message, tr("🚫 Your account is not eligible for economy rewards.", lang))
    user = await user_collection.find_one({"id": uid}, {"characters.id": 1, "milestones_claimed": 1}) or {}
    unique = _unique_count(user.get("characters"))
    claimed = set(user.get("milestones_claimed") or [])
    await reply_panel(
        message,
        premium_text(tr_panel(_milestone_card(unique, claimed), lang)),
        reply_markup=_milestone_keyboard(uid, unique, claimed),
        parse_mode=enums.ParseMode.HTML,
    )


@app.on_callback_query(filters.regex(r"^ms_claim:([0-9]+):([0-9]{1,3})$"))
async def milestone_claim_callback(client: Client, callback_query):
    if not callback_query.from_user or not callback_query.message:
        return
    lang = await get_effective_lang(callback_query)
    uid = int(callback_query.from_user.id)
    owner, target = callback_query.matches[0].groups()
    if str(uid) != owner:
        return await callback_query.answer(tr("This milestone card belongs to someone else.", lang), show_alert=True)
    goal = int(target)
    reward = next((r for g, r in MILESTONES if g == goal), None)
    if reward is None:
        return await callback_query.answer(tr("Unknown milestone.", lang), show_alert=True)
    if await is_user_blocklisted(uid):
        return await callback_query.answer(tr("Your account is not eligible for economy rewards.", lang), show_alert=True)
    user = await user_collection.find_one({"id": uid}, {"characters.id": 1, "milestones_claimed": 1}) or {}
    unique = _unique_count(user.get("characters"))
    if unique < goal:
        return await callback_query.answer(tr(f"Collect {goal:,} unique characters first!", lang), show_alert=True)
    claimed = await user_collection.update_one(
        {"_id": user["_id"], "milestones_claimed": {"$ne": goal}},
        {"$addToSet": {"milestones_claimed": goal}, "$inc": {"balance": reward}},
    )
    if not claimed.matched_count:
        return await callback_query.answer(tr("Already claimed. Reopen /milestones to refresh.", lang), show_alert=True)
    await callback_query.answer(tr(f"🎁 +{reward:,} coins claimed!", lang))
    claimed_set = set(user.get("milestones_claimed") or []) | {goal}
    await edit_panel(
        callback_query.message,
        premium_text(tr_panel(_milestone_card(unique, claimed_set), lang)),
        reply_markup=_milestone_keyboard(uid, unique, claimed_set),
    )

"""Character catching commands (/guess, /protecc, /collect, /grab, /hunt)."""

from aoiwaifu.unit.rich_ui import (
    character_info_card,
    reply_media_panel,
    reply_panel,
    premium_button,
    premium_text,
    reply_notice,
    rich_card,
)
import asyncio
import logging
from datetime import datetime
from html import escape
import time
from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardMarkup, Message

from aoiwaifu import (
    app,
    check_cooldown,
    db,
    first_correct_guesses,
    get_remaining_cooldown,
    last_characters,
    react_to_message,
    top_global_groups_collection,
    user_collection,
    user_guess_progress,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, t, tr, tr_panel
from aoiwaifu.unit.aoi_send_img import spawn_hint_answer
from aoiwaifu.unit.anime_sets import apply_set_completion
from aoiwaifu.unit.loading import loading_sequence
from aoiwaifu.unit import store_db as _store_db
from aoiwaifu.unit import store_logic as _store_logic

logger = logging.getLogger(__name__)


def _is_summon_command(text) -> bool:
    first_token = str(text or "").split()[:1]
    if not first_token or not first_token[0].startswith("/"):
        return False
    return first_token[0][1:].split("@")[0].casefold() == "summon"


@app.on_message(filters.command(["guess", "protecc", "collect", "grab", "hunt", "summon"]))
async def guess(client: Client, message: Message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    lang = await get_effective_lang(message, chat_id=chat_id, user_id=user_id)

    if await db["blocked_character_drop_groups"].find_one({"_id": chat_id}):
        await reply_notice(message, t("guess_disabled_group", lang))
        return

    today = datetime.utcnow().date()
    if await check_cooldown(user_id):
        remaining_time = await get_remaining_cooldown(user_id)
        await reply_notice(message, t("guess_cooldown", lang, remaining_time=remaining_time))
        return

    if (
        "name" not in last_characters.get(chat_id, {})
        or chat_id not in last_characters
        or chat_id in first_correct_guesses
    ):
        await reply_notice(message,
            tr("❌ No active character to catch right now. Keep chatting in the group!", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    if last_characters[chat_id].get("ranaway", False):
        await reply_notice(message, t("guess_ran_away", lang))
        return

    # All bail-outs (blocked group / cooldown / no active character / ran away) answered.
    # Only a real /summon catch attempt gets the summon-style flash; /guess & co. stay instant.
    is_summon = _is_summon_command(message.text)
    if is_summon:
        await loading_sequence(message)
    guess_text = " ".join(message.command[1:]).lower() if len(message.command) > 1 else ""
    if "()" in guess_text or "&" in guess_text.lower():
        await reply_notice(message, t("guess_invalid_chars", lang))
        return

    name_parts = last_characters[chat_id]["name"].lower().split()
    if sorted(name_parts) == sorted(guess_text.split()) or any(part == guess_text for part in name_parts):
        # Claim the catch synchronously — another task may have won it while we
        # were awaiting (e.g. the /summon loading flash), and re-checking here
        # guarantees a single winner per spawn with no items consumed by losers.
        if first_correct_guesses.get(chat_id) is not None:
            await reply_notice(
                message,
                tr('Someone else caught this character first!', lang),
                parse_mode=enums.ParseMode.HTML,
            )
            return
        first_correct_guesses[chat_id] = user_id
        for task in asyncio.all_tasks():
            if task.get_name() == f"expire_session_{chat_id}":
                task.cancel()
                break

        timestamp = last_characters[chat_id].get("timestamp")
        time_taken_str = f"{int(time.time() - timestamp)} seconds" if timestamp else "Unknown time"

        if user_id not in user_guess_progress or user_guess_progress[user_id]["date"] != today:
            user_guess_progress[user_id] = {"date": today, "count": 0}
        user_guess_progress[user_id]["count"] += 1

        xp_taken, _ = await _store_db.consume_item(user_id, "xp", 1)
        lucky_taken, _ = await _store_db.consume_item(user_id, "lucky", 1)
        reward = 40
        boost_notes = []
        if xp_taken:
            reward *= _store_logic.XP_MULTIPLIER
            boost_notes.append("⚡ XP Boost (2× coins)")
        if lucky_taken:
            reward += _store_logic.LUCKY_BONUS_COINS
            boost_notes.append("🎟️ Lucky Ticket (double copy)")
        copies = 2 if lucky_taken else 1
        spawn_snapshots = [dict(last_characters[chat_id]) for _ in range(copies)]

        user = await user_collection.find_one({"id": user_id})
        async with _store_db.user_lock(user_id):
            if user:
                update_fields = {}
                if message.from_user.username != user.get("username"):
                    update_fields["username"] = message.from_user.username
                if message.from_user.first_name != user.get("first_name"):
                    update_fields["first_name"] = message.from_user.first_name
                if update_fields:
                    await user_collection.update_one({"id": user_id}, {"$set": update_fields})
                await user_collection.update_one(
                    {"id": user_id},
                    {"$push": {"characters": {"$each": spawn_snapshots}}, "$inc": {"balance": reward}},
                )
            else:
                await user_collection.insert_one(
                    {
                        "id": user_id,
                        "username": message.from_user.username,
                        "first_name": message.from_user.first_name,
                        "balance": reward,
                        "tokens": 0,
                        "characters": spawn_snapshots,
                    }
                )

        # One-time per-anime completion payout (atomic $addToSet; safe under races).
        set_line = None
        try:
            after_catch = ((user or {}).get("characters") or []) + spawn_snapshots
            caught_anime = spawn_snapshots[0].get("anime") if spawn_snapshots else ""
            set_line = await apply_set_completion(user_id, after_catch, caught_anime)
        except Exception as exc:
            logger.warning("set completion check failed: %s", exc)

        if message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
            group_name = message.chat.title or f"Group_{chat_id}"
            await top_global_groups_collection.update_one(
                {"chat_id": chat_id},
                {"$set": {"group_name": group_name}, "$inc": {"count": 1}},
                upsert=True,
            )

        await react_to_message(chat_id, message.id)
        updated_user = await user_collection.find_one({"id": user_id}, {"balance": 1})
        new_balance = int((updated_user or {}).get("balance", 40) or 40)

        char = last_characters[chat_id]
        first_name = message.from_user.first_name or 'Player'
        caption = character_info_card(
            char['name'],
            char['anime'],
            char['rarity'],
            char.get('id', '?'),
            heading="Character caught",
            heading_icon="🎉",
            extra_lines=[
                f"⏱ <b>Time</b> · {escape(time_taken_str)}",
                f"💰 <b>Reward</b> · +{reward} coins{' (' + ' · '.join(boost_notes) + ')' if boost_notes else ''} (Total: {new_balance:,})",
                *([set_line] if set_line else []),
            ],
            footer=f"<i><a href='tg://user?id={user_id}'>{escape(first_name)}</a> caught a character!</i>",
        )
        keyboard = InlineKeyboardMarkup([[
            premium_button(t("btn_see_collection", lang), emoji='USERS_GROUP', style='PRIMARY', switch_inline_query_current_chat=f"collection.{user_id}")
        ]])
        # caption is trusted pre-built HTML; translate text nodes only (never tags)
        catch_caption = tr_panel(caption, lang)
        media_url = char.get('img_url')
        if is_summon and media_url:
            # /summon intentionally posts the artwork; /guess and /hunt stay text-only.
            await reply_media_panel(
                message,
                media_url=media_url,
                caption=catch_caption,
                reply_markup=keyboard,
            )
        else:
            await reply_panel(
                message,
                premium_text(catch_caption),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=keyboard,
            )
    else:
        message_id = last_characters[chat_id].get("message_id")
        incorrect_body = t("guess_incorrect", lang).strip()
        caption = rich_card("INCORRECT GUESS", incorrect_body, "❌")
        if message_id:
            keyboard = InlineKeyboardMarkup([[
                premium_button(t("btn_view_media_again", lang), emoji='IMAGE_PHOTO', style='PRIMARY', url=f"https://t.me/c/{str(chat_id)[4:]}/{message_id}")
            ]])
            await reply_panel(message, premium_text(caption), reply_markup=keyboard, parse_mode=enums.ParseMode.HTML)
        else:
            await reply_panel(message, premium_text(caption), parse_mode=enums.ParseMode.HTML)


@app.on_callback_query(filters.regex(r"^spawn_hint:(-?\d+)$"))
async def spawn_hint(client: Client, callback_query):
    """Reveal a safe, deterministic hint for the active spawn in this chat."""
    try:
        chat_id = int(callback_query.matches[0].group(1))
    except (TypeError, ValueError, AttributeError, IndexError):
        return await callback_query.answer("Hint is unavailable.", show_alert=True)

    message = getattr(callback_query, "message", None)
    message_id = getattr(message, "id", None) or getattr(message, "message_id", None)
    answer = spawn_hint_answer(chat_id, message_id, last_characters.get(chat_id))
    await callback_query.answer(answer, show_alert=True)

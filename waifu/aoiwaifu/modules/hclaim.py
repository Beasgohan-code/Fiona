import logging
from aoiwaifu.unit.rich_ui import (
    character_info_card,
    reply_photo_panel,
    reply_panel,
    premium_button,
    premium_text,
    rich_card,
    reply_notice,
    user_mention,
)
# ==============================================================================
# How to Use:
#   - Purpose: Daily character claim handler (/claim, /hclaim) using dynamic
#     MongoDB-configured claimable rarities.
#   - Components: format_time_delta, get_unique_characters, mclaim.
#   - Roots / Routes:
#       * Commands: /claim, /hclaim
#       * DB Collections: db.user_collection_lmaoooo, db.anime_characters_lol,
#         db.bot_dynamic_settings
#   - Usage: Loaded automatically by aoiwaifu/__main__.py.
# ==============================================================================

from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
import asyncio
import html
import math
import random
from pyrogram import Client, enums, filters, types as t_types
from pyrogram.types import InlineKeyboardMarkup
from datetime import datetime, timedelta
from aoiwaifu import ZYRO as bot
from aoiwaifu.unit import store_db as _store_db
from aoiwaifu.unit import claim_settings as _claim_settings
from aoiwaifu.unit.store_logic import is_high_rarity
from aoiwaifu.unit import premium_tiers as _premium_tiers
from aoiwaifu import OWNER_ID, user_collection, collection, user_guess_progress, SUPPORT_CHAT_ID, SUPPORT_CHAT, db, rarity_map
from aoiwaifu.unit.anime_sets import apply_set_completion


logger = logging.getLogger(__name__)
claim_lock = {}


async def format_time_delta(delta):
    seconds = delta.total_seconds()
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f'{int(hours)}h {int(minutes)}m {int(seconds)}s' if hours or minutes or seconds else '0s'


# Claim weights are percentages of the daily-claim pool: 0.1 to 100, or 0 to
# disable a rarity entirely. Defaults mirror Summon-bot's distribution
# (normalised to ~100%) with rarity 14 (🎥 AMV Edition, a video file) enabled
# at a deliberately low weight.
MAX_CLAIM_WEIGHT = 100.0
MIN_POSITIVE_WEIGHT = 0.1

DEFAULT_CLAIM_WEIGHTS = {
    1: 13.55, 2: 0.0, 3: 40.65, 4: 20.33, 5: 10.16, 6: 1.69,
    7: 1.69, 8: 1.69, 9: 1.69, 10: 0.0, 11: 0.1, 12: 1.69,
    13: 1.35, 14: 0.5, 15: 3.39, 16: 1.35, 17: 0.0, 18: 0.68,
}
claim_rarity_weights = dict(DEFAULT_CLAIM_WEIGHTS)
_claim_weights_loaded = False

# After this many consecutive non-high claims, use the premium rarity pool
# on the next draw when available. Keep pity ready if that pool is empty.
PITY_LIMIT = 25


def _pity_progress(value) -> int:
    try:
        return max(0, min(PITY_LIMIT, int(value or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _pity_status(progress: int, triggered: bool = False) -> str:
    if triggered:
        return "🍀 <b>Pity triggered:</b> high-rarity character awarded!"
    if progress >= PITY_LIMIT:
        return "🍀 <b>Pity ready:</b> your next draw prioritizes any enabled high rarity."
    return f"🍀 <b>Pity</b> <code>{progress}/{PITY_LIMIT}</code>"


async def _get_claim_gate():
    """(configured chat_id, title, source) for the claim group gate.

    Returns ``(None, None, None)`` when no gate is configured. The /allowclaim
    database setting wins; the legacy SUPPORT_CHAT_ID env var is honoured as a
    fallback. Failures fail open (claims allowed everywhere) so a
    settings-collection hiccup never wedges /hclaim for a whole group.
    """
    doc = None
    try:
        doc = await db["bot_dynamic_settings"].find_one({"key": _claim_settings.CLAIMS_SETTINGS_KEY})
    except Exception as exc:
        logger.warning(f"Claim group lookup failed; falling back to env config: {exc}")
    chat_id, title = _claim_settings.resolve_claim_gate(doc, SUPPORT_CHAT_ID)
    if chat_id is None:
        return None, None, None
    source = "database (/allowclaim)" if isinstance(doc, dict) and _claim_settings.parse_claim_group_id(doc.get("chat_id")) is not None else "SUPPORT_CHAT_ID env"
    return chat_id, title, source


async def _save_claim_group(chat_id, title, set_by):
    await db["bot_dynamic_settings"].update_one(
        {"key": _claim_settings.CLAIMS_SETTINGS_KEY},
        {"$set": _claim_settings.build_claim_setting(chat_id, title, set_by, datetime.utcnow())},
        upsert=True,
    )


async def _clear_claim_group():
    await db["bot_dynamic_settings"].delete_one({"key": _claim_settings.CLAIMS_SETTINGS_KEY})


def _claim_group_label(chat_id, title) -> str:
    if title:
        return f"<b>{html.escape(str(title))}</b>"
    return f"<code>{int(chat_id)}</code>"


def pick_claim_rarity(available_ids, weights, rng=None, high_boost: float = 1.0):
    """Weighted-pick a claim rarity from the available, enabled IDs."""
    choices = []
    for raw_id in available_ids:
        try:
            rarity_id = int(raw_id)
            weight = float(weights.get(rarity_id, 0))
        except (TypeError, ValueError, OverflowError):
            continue
        if high_boost != 1.0 and is_high_rarity(rarity_map.get(rarity_id, '')):
            weight = weight * float(high_boost)
        if math.isfinite(weight) and weight > 0:
            choices.append((rarity_id, weight))
    choices.sort()
    if not choices:
        return None
    rng = rng or random.SystemRandom()
    return rng.choices([item[0] for item in choices], weights=[item[1] for item in choices], k=1)[0]


async def load_claim_rarity_weights():
    """Apply persisted owner overrides on top of Summon-compatible defaults."""
    global _claim_weights_loaded
    if _claim_weights_loaded:
        return
    try:
        documents = await db["claim_rarity_chances"].find({}).to_list(length=None)
        for document in documents:
            try:
                rarity_id = int(document.get("rarity_id", 0))
                weight = float(document.get("weight", 0))
            except (AttributeError, TypeError, ValueError, OverflowError):
                continue
            if rarity_id not in rarity_map:
                continue
            if not math.isfinite(weight) or weight < 0:
                continue
            if weight > MAX_CLAIM_WEIGHT:
                logger.warning(f"Claim weight {weight} for rarity {rarity_id} exceeds 100 (percentage scale); clamping to 100. Re-set it with /setclaim.")
                weight = MAX_CLAIM_WEIGHT
            elif 0 < weight < MIN_POSITIVE_WEIGHT:
                weight = MIN_POSITIVE_WEIGHT
            claim_rarity_weights[rarity_id] = weight
    except Exception as exc:
        logger.warning(f"Could not load claim rarity weights; using defaults: {exc}")
    _claim_weights_loaded = True


async def set_claim_rarity_weight(rarity_id: int, weight: float, updated_by: int):
    """Persist one claim rarity weight and apply it without restarting Nyxa."""
    global _claim_weights_loaded
    rarity_id = int(rarity_id)
    weight = float(weight)
    if not math.isfinite(weight) or weight < 0 or weight > MAX_CLAIM_WEIGHT:
        raise ValueError(f"Claim weight must be between 0.1 and {MAX_CLAIM_WEIGHT:g} (a percentage), or 0 to disable the rarity.")
    if 0 < weight < MIN_POSITIVE_WEIGHT:
        raise ValueError(f"Claim weight must be at least {MIN_POSITIVE_WEIGHT:g}; use 0 to disable the rarity.")
    await db["claim_rarity_chances"].update_one(
        {"rarity_id": rarity_id},
        {"$set": {
            "rarity_id": rarity_id,
            "rarity": rarity_map[rarity_id],
            "weight": weight,
            "enabled": weight > 0,
            "updated_by": int(updated_by),
            "updated_at": datetime.utcnow(),
        }},
        upsert=True,
    )
    claim_rarity_weights[rarity_id] = weight
    _claim_weights_loaded = True


async def get_unique_characters(user_id, target_rarities=None, high_boost: float = 1.0, high_only: bool = False):
    """Choose an unowned claimable character using the configured rarity weights.

    ``high_only`` (premium members) restricts the draw to high-rarity rarities
    for as long as any high-rarity character is drawable — unowned copies stay
    first, already-owned high rarities are repeated afterwards. Only when no
    high-rarity character is drawable at all (all high weights at 0, or the
    catalog holds none) does the draw fall back to the full claim pool.
    """
    try:
        await load_claim_rarity_weights()
        user_data = await user_collection.find_one({"id": user_id}, {"characters.id": 1}) or {}
        claimed_ids = [
            char["id"] for char in user_data.get("characters", [])
            if isinstance(char, dict) and "id" in char
        ]

        allowed_ids = [
            rarity_id for rarity_id, rarity in rarity_map.items()
            if target_rarities is None or rarity in target_rarities
        ]
        enabled_ids = [
            rarity_id for rarity_id in allowed_ids
            if claim_rarity_weights.get(rarity_id, 0) > 0
        ]

        async def _draw(pool_ids):
            """Unique-first draw from ``pool_ids``; dupes allowed after.

            Returns ``(rarity_id, unique_only)`` or ``(None, False)`` when the
            pool yields nothing.
            """
            rarities = [rarity_map[rarity_id] for rarity_id in pool_ids]
            if not rarities:
                return None, False
            available_unclaimed = await collection.distinct(
                "rarity",
                {"rarity": {"$in": rarities}, "id": {"$nin": claimed_ids}},
            )
            available_ids = [
                rarity_id for rarity_id in pool_ids
                if rarity_map[rarity_id] in available_unclaimed
            ]
            unique_only = bool(available_ids)
            if not unique_only:
                available_any = await collection.distinct(
                    "rarity", {"rarity": {"$in": rarities}}
                )
                available_ids = [
                    rarity_id for rarity_id in pool_ids
                    if rarity_map[rarity_id] in available_any
                ]
            picked = pick_claim_rarity(available_ids, claim_rarity_weights, high_boost=high_boost)
            return picked, unique_only

        rarity_id = None
        unique_only = False
        if high_only:
            high_enabled = [
                rarity_id for rarity_id in enabled_ids
                if is_high_rarity(rarity_map.get(rarity_id, ""))
            ]
            if high_enabled:
                rarity_id, unique_only = await _draw(high_enabled)
        if rarity_id is None:
            rarity_id, unique_only = await _draw(enabled_ids)
        if rarity_id is None:
            return []

        match = {"rarity": rarity_map[rarity_id]}
        if unique_only:
            match["id"] = {"$nin": claimed_ids}
        return await collection.aggregate([
            {"$match": match},
            {"$sample": {"size": 1}},
        ]).to_list(length=1)
    except Exception as exc:
        logger.warning(f"Error retrieving claim character: {exc}")
        return []


@bot.on_message(filters.command('allowclaim'))
async def allowclaim_command(_, message: t_types.Message):
    """Owner-only: register the current group as the one claim group.

    ``/allowclaim`` in a group sets it; ``/allowclaim off`` clears; passing a
    chat id (``/allowclaim -100...``) sets it from a private chat; no arguments
    elsewhere shows the current configuration.
    """
    lang = await get_effective_lang(message)
    if not message.from_user or message.from_user.id != OWNER_ID:
        await reply_notice(message, tr('❌ Only the bot owner can use /allowclaim.', lang))
        return

    args = list((message.command or [])[1:])
    is_group = message.chat and message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP)

    if args and args[0].strip().lower() in {'off', 'clear', 'none', 'disable'}:
        await _clear_claim_group()
        fallback = str(SUPPORT_CHAT_ID or '').strip()
        extra = (
            ' The SUPPORT_CHAT_ID environment variable is still configured and takes over as the gate.'
            if fallback else
            ' /hclaim is now open to every group.'
        )
        return await reply_panel(message,
            premium_text(rich_card('Claim group cleared', f'The claim group restriction was removed.{extra}', '🔓')),
            parse_mode='html',
        )

    explicit = _claim_settings.parse_claim_group_id(args[0]) if args else None
    if args and explicit is None and args[0].strip().lower() not in {'on', 'here', 'set'}:
        return await reply_notice(
            message,
            tr('💡 Usage: <code>/allowclaim</code> in a group to set it, <code>/allowclaim -100…</code> to set by ID, or <code>/allowclaim off</code> to clear.', lang),
        )

    if is_group or explicit is not None:
        target_id = explicit if explicit is not None else int(message.chat.id)
        title = getattr(message.chat, 'title', None) if is_group and explicit is None else None
        await _save_claim_group(target_id, title, message.from_user.id)
        label = _claim_group_label(target_id, title)
        return await reply_panel(message,
            premium_text(rich_card('Claim group set', f'/hclaim is now limited to {label}.\nMembers of any other group will be asked to claim there. Use <code>/allowclaim off</code> to clear.', '🔒')),
            parse_mode='html',
        )

    # Private chat with no target: show current configuration.
    chat_id, title, source = await _get_claim_gate()
    if chat_id is None:
        body = 'No claim group is configured — /hclaim works in every group.\nRun <code>/allowclaim -100…</code> here, or <code>/allowclaim</code> inside the group you want.'
    else:
        label = _claim_group_label(chat_id, title)
        body = f'Current claim group: {label}\nSource: {source}\nClear it with <code>/allowclaim off</code>.'
    return await reply_panel(message,
        premium_text(rich_card('Claim group', body, '🔔')),
        parse_mode='html',
    )


@bot.on_message(filters.command(['hclaim', 'claim']))
async def mclaim(_, message: t_types.Message):
    if not message.from_user or not getattr(message.from_user, "id", None):
        # Channel posts / anonymous-admin sends — nothing we can claim for.
        return
    lang = await get_effective_lang(message)
    user_id = message.from_user.id
    mention = user_mention(message.from_user)
    claim_chat_id, claim_title, _claim_source = await _get_claim_gate()
    if not _claim_settings.is_claim_allowed(message.chat.id, claim_chat_id):
        reply_markup = None
        if SUPPORT_CHAT:
            reply_markup = InlineKeyboardMarkup([[
                premium_button('Join claim group', emoji='CHAT_BUBBLE', style='PRIMARY', url=SUPPORT_CHAT)
            ]])
        body = f'Daily claims run in {_claim_group_label(claim_chat_id, claim_title)}.\nHead over there to claim your character.'
        return await reply_panel(message,
            premium_text(rich_card('Daily claim', body, '🔔')),
            reply_markup=reply_markup,
            parse_mode='html',
        )
    if user_id in claim_lock:
        await reply_notice(message, tr('Your claim request is already being processed. Please wait.', lang))
        return
    claim_lock[user_id] = True
    try:
        user_data = await user_collection.find_one({'id': user_id})
        if not user_data:
            user_data = {'id': user_id, 'username': message.from_user.username, 'first_name': message.from_user.first_name, 'characters': [], 'last_daily_reward': None}
            await user_collection.insert_one(user_data)
        tier = await _store_db.get_premium_tier(user_id)
        premium = tier is not None
        now_utc = datetime.utcnow()
        today_str = now_utc.date().isoformat()
        next_reset = now_utc.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        claim_day = user_data.get('daily_claim_date')
        legacy_claimed_at = user_data.get('last_daily_reward')
        if claim_day is None and isinstance(legacy_claimed_at, datetime):
            claim_day = legacy_claimed_at.date().isoformat()
        claims_today = int(user_data.get('daily_claim_count', 0) or 0) if claim_day == today_str else 0
        max_claims = _premium_tiers.claim_allowance(tier) if tier else 1
        previous_pity = user_data.get('pity_count')
        pity = _pity_progress(previous_pity)
        if claims_today >= max_claims:
            formatted_time = await format_time_delta(next_reset - now_utc)
            if premium:
                extra = f'\n<i>{_premium_tiers.tier_label(tier)} premium daily quota used ({claims_today}/{max_claims}).</i>'
            else:
                extra = f'\n<i>Free quota used ({claims_today}/{max_claims}). 👑 Premium members claim more per day — /pinfo.</i>'
            body = f"Your next daily claim unlocks in <code>{html.escape(formatted_time)}</code>.{extra}"
            if not premium or pity:
                body += f"\n{_pity_status(pity)}"
            return await reply_panel(message, premium_text(rich_card('Claim already collected', body, '⏳')), parse_mode='html')
        pity_ready = pity >= PITY_LIMIT
        unique_characters = await get_unique_characters(
            user_id, high_boost=(_premium_tiers.odds_boost(tier) if tier else 1.0), high_only=premium or pity_ready,
        )
        if not unique_characters:
            return await reply_panel(message,
                premium_text(rich_card('No claim available', 'There are no eligible characters right now. Please try again later.', '🚫')),
                parse_mode='html',
            )
        any_high = any(is_high_rarity(c.get('rarity', '')) for c in unique_characters)
        new_pity = 0 if any_high else min(PITY_LIMIT, pity + 1)
        total_claimed = int(user_data.get('daily_claim_total', 0) or 0) + len(unique_characters)
        # The grant, quota and pity update happen together. Matching the pity
        # snapshot prevents an overlapping draw from losing a reset/increment.
        claim_set = {'daily_claim_date': today_str, 'last_daily_reward': now_utc, 'pity_count': new_pity}
        claim_push = {'$push': {'characters': {'$each': unique_characters}}}
        # Same UTC day: increment the counter only while under the quota.
        same_day_gate = await user_collection.update_one(
            {'id': user_id, 'daily_claim_date': today_str, 'daily_claim_count': {'$lt': max_claims}, 'pity_count': previous_pity},
            {**claim_push, '$set': claim_set,
             '$inc': {'daily_claim_count': 1, 'daily_claim_total': len(unique_characters)}},
        )
        if same_day_gate.matched_count:
            claimed_ok = True
        else:
            # New day / missing stamp (or explicit null): reset the counter to 1.
            rollover_gate = await user_collection.update_one(
                {'id': user_id, 'pity_count': previous_pity,
                 '$or': [{'daily_claim_date': {'$lt': today_str}}, {'daily_claim_date': None}]},
                {**claim_push, '$set': {**claim_set, 'daily_claim_count': 1},
                 '$inc': {'daily_claim_total': len(unique_characters)}},
            )
            claimed_ok = bool(rollover_gate.matched_count)
        if not claimed_ok:
            return await reply_notice(message, tr('Your claim state changed. Run /hclaim to check your remaining claims.', lang))
        set_line = None
        try:
            post_claim = list(user_data.get('characters') or []) + list(unique_characters)
            claimed_anime = unique_characters[0].get('anime') if unique_characters else ''
            set_line = await apply_set_completion(int(user_id), post_claim, claimed_anime)
        except Exception as exc:
            logger.warning('set completion check failed: %s', exc)
        pity_line = _pity_status(new_pity, triggered=not premium and pity_ready and any_high) if not premium or new_pity else ''
        for character in unique_characters:
            premium_badge = (f'👑 {_premium_tiers.tier_label(tier)}' if premium else '⭐ Free')
            next_line = ('Your next claim unlocks tomorrow.'
                         if claims_today + 1 >= max_claims
                         else 'Another claim is ready — run /hclaim again!')
            caption = premium_text(character_info_card(
                character.get('name', 'Unknown'),
                character.get('anime', 'Unknown'),
                character.get('rarity', 'Unknown'),
                character.get('id', '?'),
                heading='Daily character claimed',
                heading_icon='🎁',
                extra_lines=[
                    f"{premium_badge} · <b>Claims today</b> <code>{claims_today + 1}/{max_claims}</code> · ❖ <b>Total claimed</b> <code>{total_claimed}</code>",
                    *([set_line] if set_line else []),
                    *([pity_line] if pity_line else []),
                ],
                footer=f"<i>Congratulations, {mention}! {next_line}</i>",
            ))
            media_url = character.get('vid_url') or character.get('img_url')
            if media_url:
                try:
                    # reply_photo_panel auto-detects .mp4/.webm/.gif and routes to video/animation
                    await reply_photo_panel(message,
                        photo=media_url,
                        caption=tr(caption, lang),
                        parse_mode='html',
                    )
                    continue
                except Exception:
                    pass
            await reply_panel(message, tr(caption, lang), parse_mode='html')
    except Exception as e:
        logger.warning(f'Error in mclaim command: {e}')
        await reply_panel(message,
            premium_text(rich_card('Claim unavailable', 'Something went wrong while processing this claim. Please retry shortly.', '⚠️')),
            parse_mode='html',
        )
    finally:
        claim_lock.pop(user_id, None)

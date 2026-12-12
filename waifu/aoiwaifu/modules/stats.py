"""User collector profile and statistics (/profile, /stats)."""

from aoiwaifu.unit.rich_ui import (
    reply_photo_panel,
    reply_panel,
    edit_panel,
    premium_button,
    premium_text,
    rich_card,
    rich_table,
    _native_caption,
)
import asyncio
import html
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

import aiohttp
from cachetools import TTLCache
from pyrogram import Client, enums, filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, Message

from aoiwaifu import STATS_IMG, app, collection, rarity_map, user_collection
from aoiwaifu.unit.aoi_rarity import rarity_premium_html
from aoiwaifu.admin.blocklist import get_blocklisted_id_variants, is_user_blocklisted
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.profile_card import build_profile_card
import logging
logger = logging.getLogger(__name__)


MAX_FEATURED_IMAGE_BYTES = 5 * 1024 * 1024

# The catalog total barely changes (characters are uploaded by admins), yet it was
# counted on every profile render. Cache it briefly instead.
_catalog_total_cache: TTLCache = TTLCache(maxsize=1, ttl=300)


async def _catalog_total() -> int:
    cached = _catalog_total_cache.get("total")
    if cached is None:
        cached = await collection.count_documents({})
        _catalog_total_cache["total"] = cached
    return cached



async def _fetch_featured_image(url: str | None) -> bytes | None:
    """Fetch a bounded HTTPS image for the profile artwork; fail closed on bad media."""
    if not url or not isinstance(url, str):
        return None
    try:
        url = url.strip()
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return None
        timeout = aiohttp.ClientTimeout(total=5, connect=2)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200:
                    return None
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                if not content_type.startswith("image/"):
                    return None
                length = response.content_length
                if length is not None and length > MAX_FEATURED_IMAGE_BYTES:
                    return None
                image_data = await response.content.read(MAX_FEATURED_IMAGE_BYTES + 1)
                if len(image_data) > MAX_FEATURED_IMAGE_BYTES:
                    return None
                return image_data
    except Exception:
        return None


async def _download_telegram_photo(client: Client, user_id: int) -> bytes | None:
    """Download the target user's Telegram profile photo; fail closed on any error."""
    try:
        telegram_user = await client.get_users(user_id)
        photo = getattr(telegram_user, "photo", None)
        file_id = getattr(photo, "big_file_id", None) or getattr(photo, "small_file_id", None)
        if not file_id:
            return None
        downloaded = await client.download_media(file_id, in_memory=True)
        if hasattr(downloaded, "getvalue"):
            image_data = downloaded.getvalue()
        elif isinstance(downloaded, bytes):
            image_data = downloaded
        else:
            image_data = None
        if image_data and len(image_data) <= MAX_FEATURED_IMAGE_BYTES:
            return image_data
    except Exception:
        pass
    return None


async def _resolve_profile_portrait(client: Client, user_id: int, favorite_url: str | None):
    """Resolve (featured artwork, portrait kind, Telegram avatar bytes).

    Prefer favorite artwork for the rail portrait, then the user's Telegram
    profile photo. The avatar bytes are returned separately so the identity
    panel can always show the user's own photo next to their name.
    """
    favorite_image = await _fetch_featured_image(favorite_url)
    profile_image = await _download_telegram_photo(client, user_id)
    if favorite_image:
        return favorite_image, "favorite", profile_image
    if profile_image:
        return profile_image, "profile", profile_image
    return None, None, None


def _date_value(value):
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


async def get_user_stats(user_id: int, username: str = "", first_name: str = "Collector"):
    """Fetch complete Waifu Collector profile data for a user."""
    user_doc = await user_collection.find_one({"id": user_id}) or {}
    username = username or str(user_doc.get("username") or "")
    balance = int(user_doc.get("balance") or 0)
    tokens = int(user_doc.get("tokens") or 0)
    raw_first_name = str(user_doc.get("first_name") or first_name or "Collector")
    escaped_first_name = html.escape(raw_first_name)

    raw_characters = user_doc.get("characters") or []
    characters = [c for c in raw_characters if isinstance(c, dict) and c.get("id") is not None]
    total_characters = await _catalog_total()
    character_count = len(characters)
    unique_character_count = len({str(c.get("id")) for c in characters})
    progress_percentage = min(
        100.0, (unique_character_count / total_characters * 100.0) if total_characters > 0 else 0.0
    )

    progress_bar_length = 10
    filled_slots = min(progress_bar_length, int(progress_percentage / 100.0 * progress_bar_length))
    progress_bar = "█" * filled_slots + "□" * (progress_bar_length - filled_slots)

    last_daily = _date_value(user_doc.get("last_daily"))
    stored_streak = max(0, int(user_doc.get("daily_streak", 0) or 0))
    daily_streak = stored_streak if last_daily in {date.today(), date.today() - timedelta(days=1)} else 0
    best_daily_streak = max(daily_streak, int(user_doc.get("longest_daily_streak", 0) or 0))
    sets_completed = len(user_doc.get("anime_sets_completed") or [])

    blocked_ids = await get_blocklisted_id_variants()
    user_is_blocklisted = await is_user_blocklisted(user_id)
    base_filter = {"id": {"$nin": blocked_ids}} if blocked_ids else {}
    total_users = await user_collection.count_documents(base_filter)
    if user_is_blocklisted:
        rank = None
    else:
        # Competition ranking ("1224"): collectors with strictly more copies rank
        # ahead and ties share a rank. Counted server-side so a profile view no
        # longer streams every user's characters array into Python just to rank.
        higher = await user_collection.count_documents({
            **base_filter,
            "$expr": {"$gt": [{"$size": {"$ifNull": ["$characters", []]}}, character_count]},
        })
        rank = higher + 1

    rarity_counts = {rarity: 0 for rarity in rarity_map.values()}
    legacy_rarity_count = 0
    for char in characters:
        rarity = char.get("rarity")
        if rarity in rarity_counts:
            rarity_counts[rarity] += 1
        else:
            legacy_rarity_count += 1
    if legacy_rarity_count:
        rarity_counts["Legacy / unconfigured"] = legacy_rarity_count

    # Feature the explicitly selected /fav character; keep a separate safe photo fallback.
    featured_character = None
    featured_photo_url = None
    favorites = user_doc.get("favorites") or []
    if favorites:
        favorite_id = str(favorites[0])
        favorite = next(
            (c for c in characters if str(c.get("id")) == favorite_id),
            None,
        )
        if favorite:
            featured_character = {
                "id": str(favorite.get("id", "")),
                "name": str(favorite.get("name") or "Unknown"),
                "anime": str(favorite.get("anime") or "Your collection"),
                "rarity": str(favorite.get("rarity") or ""),
            }
            featured_photo_url = favorite.get("img_url") or favorite.get("image") or favorite.get("url")
    first_img = next(
        (
            c.get("img_url") or c.get("image") or c.get("url")
            for c in characters
            if c.get("img_url") or c.get("image") or c.get("url")
        ),
        None,
    )
    fav_photo = featured_photo_url or first_img or STATS_IMG[0]

    return (
        {
            "user_id": user_id,
            "first_name": escaped_first_name,
            "balance": balance,
            "tokens": tokens,
            "character_count": character_count,
            "unique_character_count": unique_character_count,
            "total_characters": total_characters,
            "progress_percentage": progress_percentage,
            "progress_bar": progress_bar,
            "daily_streak": daily_streak,
            "best_daily_streak": best_daily_streak,
            "sets_completed": sets_completed,
            "rank": rank,
            "total_users": total_users,
            "rarity_counts": rarity_counts,
            "photo_url": fav_photo,
            "username": username or "",
            "featured_character": featured_character,
            "featured_photo_url": featured_photo_url,
        },
        None,
    )


def _build_profile_view(stats: dict, lang: str = "en") -> tuple[str, InlineKeyboardMarkup]:
    """Single source of truth for /profile and profile_refresh caption & keyboard."""
    global_rank = f"#{stats['rank']} / {stats['total_users']:,}" if stats.get("rank") else "Unranked"
    username = str(stats.get("username") or "").strip().lstrip("@")
    identity = f"🆔 <code>{stats['user_id']}</code>"
    if username:
        identity += f"  ·  @{html.escape(username)}"
    caption = rich_card(
        "Profile",
        "\n".join((
            f"🏓 <b>{stats['first_name']}</b>",
            identity,
            "",
            f"💰 <b>Balance:</b> <code>{stats['balance']:,}</code>",
            f"⭐ <b>Stars:</b> <code>{stats['tokens']:,}</code>",
            "",
            f"⚡ <b>Cards:</b> <code>{stats['character_count']:,}</code>  ·  Unique <code>{stats['unique_character_count']:,} / {stats['total_characters']:,}</code>",
            f"🌍 <b>Harem:</b> <code>{stats['unique_character_count']:,} / {stats['total_characters']:,}</code> ({stats['progress_percentage']:.1f}%)",
            f"🎁 <b>Progress:</b> <code>{stats['progress_bar']}</code> {stats['progress_percentage']:.1f}%",
            f"🔥 <b>Streak:</b> <code>{stats.get('daily_streak', 0)}</code> days · Best <code>{stats.get('best_daily_streak', 0)}</code>",
            f"🏅 <b>Sets:</b> <code>{stats.get('sets_completed', 0)}</code> completed — /sets",
        )),
        "🏆",
    )

    non_zero_rarities = [(rarity, count) for rarity, count in stats["rarity_counts"].items() if count > 0]
    if non_zero_rarities:
        non_zero_rarities.sort(key=lambda item: item[1], reverse=True)
        shown = non_zero_rarities[:10]
        caption += "\n\n<b>RARITY BREAKDOWN</b>\n"
        caption += rich_table(
            ('RARITY', 'CHARACTERS'),
            [
                (rarity_premium_html(rarity), f"<b>{count:,}</b>")
                for rarity, count in shown
            ],
        )
        extra = len(non_zero_rarities) - len(shown)
        if extra > 0:
            caption += f"\n<i>+{extra} more {'rarity' if extra == 1 else 'rarities'} — see /harem</i>"

    caption += f"\n\n<b>GLOBAL RANK</b>\n🏆 <b>Position:</b> <code>{global_rank}</code>"


    uid = stats["user_id"]
    keyboard = InlineKeyboardMarkup(
        [
            [
                premium_button(
                    f"Harem ({stats['character_count']})",
                    emoji="USERS_GROUP",
                    style="PRIMARY",
                    switch_inline_query_current_chat=f"collection.{uid}",
                ),
                premium_button(
                    tr("Refresh", lang),
                    emoji="REFRESH",
                    style="SUCCESS",
                    callback_data=f"profile_refresh:{uid}",
                ),
            ]
        ]
    )
    return premium_text(tr(caption, lang)), keyboard


async def _resolve_target_user(client: Client, message: Message):
    if message.reply_to_message and message.reply_to_message.from_user:
        u = message.reply_to_message.from_user
        return (u.id, u.username or "", u.first_name or "Collector")
    if len(message.command) > 1:
        arg = message.command[1].strip()
        if arg.lstrip("-").isdigit():
            uid = int(arg)
            db_user = await user_collection.find_one({"id": uid}, {"username": 1, "first_name": 1})
            if db_user:
                return (uid, db_user.get("username") or "", db_user.get("first_name") or "Collector")
            try:
                tg_u = await client.get_users(uid)
                return (tg_u.id, tg_u.username or "", tg_u.first_name or "Collector")
            except Exception:
                return (uid, "", f"User {uid}")
        else:
            clean_uname = arg.lstrip("@").strip()
            db_user = await user_collection.find_one(
                {"username": {"$regex": f"^{re.escape(clean_uname)}$", "$options": "i"}},
                {"username": 1, "first_name": 1},
            )
            if db_user and db_user.get("id"):
                return (
                    int(db_user["id"]),
                    db_user.get("username") or clean_uname,
                    db_user.get("first_name") or clean_uname,
                )
            try:
                tg_u = await client.get_users(arg)
                return (tg_u.id, tg_u.username or "", tg_u.first_name or "Collector")
            except Exception:
                pass
    u = message.from_user
    return (u.id, u.username or "", u.first_name or "Collector")


@app.on_message(filters.command(["profile", "me", "hstats"]))
async def profile_and_stats_handler(client: Client, message: Message):
    lang = await get_effective_lang(message)
    target_user_id, target_username, target_first_name = await _resolve_target_user(client, message)
    try:
        stats, error = await get_user_stats(
            target_user_id, username=target_username, first_name=target_first_name
        )
    except Exception:
        logger.warning("get_user_stats failed; answering with a notice", exc_info=True)
        stats, error = None, "Profile data is unavailable right now — the database could not be reached."
    if error or not stats:
        await reply_panel(message,
            premium_text(tr(error or "Unable to load profile.", lang)),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    caption, keyboard = _build_profile_view(stats, lang=lang)
    try:
        featured_image, portrait_kind, profile_image = await _resolve_profile_portrait(
            client, target_user_id, stats.get("featured_photo_url")
        )
        stats["portrait_kind"] = portrait_kind
        card = await asyncio.to_thread(build_profile_card, stats, featured_image=featured_image, profile_image=profile_image)
        await reply_photo_panel(message,
            photo=card,
            caption=caption,
            reply_markup=keyboard,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception:
        try:
            await reply_photo_panel(message,
                photo=stats["photo_url"] or STATS_IMG[0],
                caption=caption,
                reply_markup=keyboard,
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            await reply_panel(message,
                caption,
                reply_markup=keyboard,
                parse_mode=enums.ParseMode.HTML,
                disable_web_page_preview=True,
            )


@app.on_callback_query(filters.regex(r"^profile_refresh:(\d+)$"))
async def profile_refresh_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        target_user_id = int(callback_query.matches[0].group(1))
        await callback_query.answer(tr("🔄 Refreshing profile...", lang))
        stats, error = await get_user_stats(target_user_id)
        if error or not stats:
            return
        caption, keyboard = _build_profile_view(stats, lang=lang)
        featured_image, portrait_kind, profile_image = await _resolve_profile_portrait(
            client, target_user_id, stats.get("featured_photo_url")
        )
        stats["portrait_kind"] = portrait_kind
        card = await asyncio.to_thread(build_profile_card, stats, featured_image=featured_image, profile_image=profile_image)
        try:
            await callback_query.message.edit_media(
                media=InputMediaPhoto(
                    media=card,
                    caption=_native_caption(caption),
                    parse_mode=enums.ParseMode.HTML,
                ),
                reply_markup=keyboard,
            )
        except Exception:
            await edit_panel(callback_query.message, caption, keyboard)
    except Exception:
        logger.warning("profile_refresh callback failed", exc_info=True)
        try:
            await callback_query.answer(tr("⚠️ Couldn't refresh the profile right now.", lang))
        except Exception:
            pass

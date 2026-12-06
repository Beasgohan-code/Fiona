from aoiwaifu.unit.rich_ui import (
    character_info_card,
    premium_button,
    premium_text,
)
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
import logging
import re
import time
from collections import Counter
from cachetools import TTLCache

from telegram import (
    Update,
    User,
    InlineQuery,
    InlineQueryResultPhoto,
    InlineQueryResultVideo,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from telegram.ext import CallbackQueryHandler, InlineQueryHandler, ContextTypes

from aoiwaifu import app, application, last_characters, user_collection, PHOTO_URL
from aoiwaifu.unit.aoi_inline import *
from aoiwaifu.unit.aoi_send_img import spawn_hint_answer

logger = logging.getLogger(__name__)

all_characters_cache = TTLCache(maxsize=10000, ttl=36000)
user_collection_cache = TTLCache(maxsize=10000, ttl=60)


def _collectors_button(char_id: str) -> InlineKeyboardButton:
    """Premium-icon 'Find collectors' button for inline results (PTB side)."""
    text = "Find collectors"
    try:
        from telegram.constants import KeyboardButtonStyle

        from AoiMusic.utils.premium_emoji import eid

        return InlineKeyboardButton(
            text,
            callback_data=f"whohaveit_{char_id}",
            style=KeyboardButtonStyle.PRIMARY,
            icon_custom_emoji_id=eid("USERS_GROUP"),
        )
    except Exception:
        return InlineKeyboardButton(
            f"👥 {text}", callback_data=f"whohaveit_{char_id}"
        )


def _ptb_collectors_markup(char_id: str, collection_query=None):
    """Build inline actions for the PTB fallback path."""
    buttons = []
    if collection_query:
        is_video = collection_query["media_mode"] == "video"
        buttons.append(
            InlineKeyboardButton(
                "🖼 Photos" if is_video else "🎥 AMV",
                switch_inline_query_current_chat=_collection_toggle_query(collection_query),
            )
        )
    buttons.append(_collectors_button(char_id))
    return InlineKeyboardMarkup([buttons])


def _collectors_markup(char_id: str, collection_query=None):
    """Build collection-mode and Find-collectors actions over MTProto."""
    from pyrogram.types import InlineKeyboardMarkup as _KMarkup

    buttons = []
    if collection_query:
        is_video = collection_query["media_mode"] == "video"
        buttons.append(
            premium_button(
                "Photos" if is_video else "AMV",
                emoji="IMAGE_PHOTO" if is_video else "VIDEO_ON",
                style="PRIMARY",
                switch_inline_query_current_chat=_collection_toggle_query(collection_query),
            )
        )
    buttons.append(
        premium_button(
            "Find collectors",
            emoji="USERS_GROUP",
            style="PRIMARY",
            callback_data=f"whohaveit_{char_id}",
        )
    )
    return _KMarkup([buttons])


def _waifu_route(stripped: str):
    """Map a raw inline query to its routed collection query, or None."""
    s = stripped.lower()
    if s.startswith("waifu "):
        return stripped[6:].strip()
    if s.startswith("w "):
        return stripped[2:].strip()
    if s.startswith(("collection.", "see.")):
        return stripped
    return None


_COLLECTION_QUERY_RE = re.compile(
    r"collection\.(?P<user_id>\d+)"
    r"(?:\.(?P<mode>amv|videos?|photos?|images?))?"
    r"(?:\s+(?P<search>.*))?",
    re.IGNORECASE,
)


def _parse_collection_query(raw_query: str):
    """Parse collection.<user_id>[.AMV] [search terms] inline queries."""
    match = _COLLECTION_QUERY_RE.fullmatch(str(raw_query or "").strip())
    if not match:
        return None
    mode = (match.group("mode") or "").casefold()
    return {
        "user_id": match.group("user_id"),
        "media_mode": "video" if mode in {"amv", "video", "videos"} else "photo",
        "search": (match.group("search") or "").strip(),
    }


def _collection_toggle_query(collection_query):
    """Build the opposite media-mode query while keeping any search terms."""
    query = f"collection.{collection_query['user_id']}"
    if collection_query["media_mode"] != "video":
        query += ".AMV"
    search = collection_query.get("search", "").strip()
    return f"{query} {search}" if search else query


def _inline_media_field(query: str, collection_query=None) -> str:
    """Select one media kind consistently for filtering, rendering and toggles."""
    parsed = collection_query or _parse_collection_query(query)
    if parsed:
        return "vid_url" if parsed["media_mode"] == "video" else "img_url"
    return "vid_url" if ".amv" in str(query or "").casefold() else "img_url"


def _filter_inline_media(characters, query: str, collection_query=None):
    media_field = _inline_media_field(query, collection_query)
    return [
        character for character in characters
        if isinstance(character, dict) and character.get(media_field)
    ]


def _matches_collection_search(character, search: str) -> bool:
    """Match collection searches against names, anime titles and aliases."""
    needle = str(search or "").strip().casefold()
    if not needle:
        return True
    aliases = character.get("aliases") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    elif not isinstance(aliases, (list, tuple, set)):
        aliases = []
    searchable_values = [character.get("name"), character.get("anime"), *aliases]
    return any(
        needle in str(value).casefold()
        for value in searchable_values
        if value is not None
    )


def _parse_inline_offset(raw) -> int:
    try:
        return int(raw) if raw else 0
    except (TypeError, ValueError):
        return 0


async def _resolve_waifu_query(stripped_query: str):
    """Shared collection/search resolution for both inline render paths.

    Returns (all_characters, user, see_page). Collection syntax accepts
    ``collection.<user_id>`` for image cards and ``collection.<user_id>.AMV``
    for video cards, with optional name/anime/alias search terms after a space.
    """
    # /sips See button: show only the 10 matching characters from the selected page.
    see_match = re.match(r"^see\.(.+)\.(\d+)$", stripped_query, re.IGNORECASE)
    see_page = int(see_match.group(2)) if see_match else None
    query = see_match.group(1).strip() if see_match else stripped_query

    user = None
    is_collection_query = query.casefold().startswith("collection.")
    collection_query = _parse_collection_query(query)
    if is_collection_query:
        if not collection_query:
            all_characters = []
        else:
            user_id = collection_query["user_id"]
            # Always read the latest collection and /hmode setting.
            # This avoids stale inline results after a user changes their filter.
            user = await user_collection.find_one({"id": int(user_id)})
            if user:
                user_collection_cache[user_id] = user
                all_characters = list(
                    {
                        str(char["id"]): char
                        for char in (user.get("characters") or [])
                        if isinstance(char, dict) and "id" in char
                    }.values()
                )
                filter_rarity = user.get("filter_rarity")
                if filter_rarity:
                    all_characters = [
                        char for char in all_characters
                        if char.get("rarity") == filter_rarity
                    ]
                if collection_query["search"]:
                    all_characters = [
                        char for char in all_characters
                        if _matches_collection_search(char, collection_query["search"])
                    ]
            else:
                all_characters = []
    elif query:
        all_characters = await search_characters(query)
    else:
        all_characters = (
            all_characters_cache.get("all_characters")
            or await get_all_characters()
        )
        all_characters_cache["all_characters"] = all_characters

    all_characters = _filter_inline_media(all_characters, query, collection_query)

    # Keep pinned characters first, in the user's chosen pin order.
    # Rarity filtering above runs first, so pins of other rarities stay hidden.
    if user and collection_query:
        pinned_ids = [
            str(cid) for cid in (user.get("pinned_characters") or [])
        ]
        pin_order = {character_id: index for index, character_id in enumerate(pinned_ids)}
        all_characters.sort(
            key=lambda char: (
                0 if str(char.get("id")) in pin_order else 1,
                pin_order.get(str(char.get("id")), len(pin_order)),
            )
        )

    return all_characters, user, see_page

def _paginate_waifu(all_characters, see_page, offset):
    if see_page is not None:
        page_offset = (see_page - 1) * 10
        return list(all_characters[page_offset : page_offset + 10]), ""
    characters = list(all_characters[offset : offset + 50])
    next_offset = (
        str(offset + len(characters))
        if offset + len(characters) < len(all_characters)
        else ""
    )
    return characters, next_offset


def _waifu_card_payloads(characters, user):
    """Build (character, caption_html, char_id) per inline result.

    char_id feeds callback_data, so it must stay the raw catalog id — escaping
    there would turn legitimate ids into HTML entities the collector lookup
    can't match."""
    # Count the requested collector's copies once per inline render instead of
    # re-scanning their whole collection for every result (was O(results × collection)).
    user_char_counts = None
    if user:
        user_char_counts = Counter(
            str(char.get("id"))
            for char in (user.get("characters") or [])
            if isinstance(char, dict) and char.get("id") is not None
        )

    payloads = []
    for character in characters:
        char_id = str(character.get("id", "Unknown"))

        collector = None
        if user:
            user_character_count = (user_char_counts or {}).get(str(character.get("id")), 0)
            collector = (user["id"], str(user.get("first_name", "Collector")), user_character_count)
        caption = premium_text(character_info_card(
            character.get("name", "Unknown"),
            character.get("anime", "Unknown"),
            character.get("rarity", "Unknown"),
            character.get("id", "?"),
            heading="Waifu Character Card",
            heading_icon="🎴",
            collector=collector,
        ))
        payloads.append((character, caption, char_id))
    return payloads


def _waifu_description(character) -> str:
    return (
        f"🌸 {character.get('anime', 'Unknown')} | "
        f"💎 {character.get('rarity', 'Unknown')}"
    )


async def answer_waifu_inline(client, inline_query, stripped_query: str) -> bool:
    """Answer a waifu/collection inline query directly over MTProto.

    Inline media delivered through the Bot API HTTP endpoint degrade premium
    custom emoji to their fallback glyphs, so collection cards go out over the
    same MTProto transport as every other Nyxa rich panel — the caption's
    premium emoji entities survive. Any failure raises and the caller falls
    back to the PTB bridge (previous behaviour, plain fallback glyphs)."""
    from pyrogram import enums as _enums
    from pyrogram.types import (
        InlineQueryResultPhoto as _KPhoto,
        InlineQueryResultVideo as _KVideo,
    )

    offset = _parse_inline_offset(getattr(inline_query, "offset", ""))
    all_characters, user, see_page = await _resolve_waifu_query(stripped_query)
    characters, next_offset = _paginate_waifu(all_characters, see_page, offset)
    collection_query = _parse_collection_query(stripped_query)
    media_field = _inline_media_field(stripped_query, collection_query)

    results = []
    for character, caption, char_id in _waifu_card_payloads(characters, user):
        result_id = f"{character.get('id', 'unknown')}_{time.time_ns()}"
        description = _waifu_description(character)
        reply_markup = _collectors_markup(char_id, collection_query)
        if media_field == "vid_url" and character.get("vid_url"):
            results.append(
                _KVideo(
                    video_url=character["vid_url"],
                    thumb_url=(
                        character.get("thum_url")
                        or character.get("img_url")
                        or (PHOTO_URL[0] if PHOTO_URL else "")
                    ),
                    mime_type="video/mp4",
                    id=result_id,
                    title=str(character.get("name", "Unknown")),
                    description=description,
                    caption=caption,
                    parse_mode=_enums.ParseMode.HTML,
                    reply_markup=reply_markup,
                )
            )
        elif media_field == "img_url" and character.get("img_url"):
            results.append(
                _KPhoto(
                    photo_url=character["img_url"],
                    thumb_url=character["img_url"],
                    id=result_id,
                    title=str(character.get("name", "Unknown")),
                    description=description,
                    caption=caption,
                    parse_mode=_enums.ParseMode.HTML,
                    reply_markup=reply_markup,
                )
            )

    await client.answer_inline_query(
        inline_query_id=inline_query.id,
        results=results,
        next_offset=next_offset,
        cache_time=5,
    )
    return True


async def inlinequery(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """PTB fallback for waifu/collection inline queries (MTProto is primary)."""
    inline_query = update.inline_query
    stripped_query = (inline_query.query or "").strip()
    offset = _parse_inline_offset(inline_query.offset)

    all_characters, user, see_page = await _resolve_waifu_query(stripped_query)
    characters, next_offset = _paginate_waifu(all_characters, see_page, offset)
    collection_query = _parse_collection_query(stripped_query)
    media_field = _inline_media_field(stripped_query, collection_query)

    results = []

    for character, caption, char_id in _waifu_card_payloads(characters, user):
        result_id = f"{character.get('id', 'unknown')}_{time.time_ns()}"
        description = _waifu_description(character)

        if media_field == "vid_url" and character.get("vid_url"):
            results.append(
                InlineQueryResultVideo(
                    id=result_id,
                    video_url=character["vid_url"],
                    mime_type="video/mp4",
                    thumbnail_url=(
                        character.get("thum_url")
                        or character.get("img_url")
                        or (PHOTO_URL[0] if PHOTO_URL else "")
                    ),
                    title=str(character.get("name", "Unknown")),
                    description=description,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=_ptb_collectors_markup(char_id, collection_query),
                )
            )
        elif media_field == "img_url" and character.get("img_url"):
            results.append(
                InlineQueryResultPhoto(
                    id=result_id,
                    photo_url=character["img_url"],
                    thumbnail_url=character["img_url"],
                    title=str(character.get("name", "Unknown")),
                    description=description,
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=_ptb_collectors_markup(char_id, collection_query),
                )
            )

    # The bridged InlineQuery object is synthetic and may not retain PTB's bot association.
    await context.bot.answer_inline_query(
        inline_query_id=inline_query.id,
        results=results,
        next_offset=next_offset,
        cache_time=5,
    )


# PTB Application owns the InlineQueryHandler.
application.add_handler(InlineQueryHandler(inlinequery, block=False))



async def _spawn_hint_ptb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """PTB twin of the pyrogram spawn_hint callback.

    Only needed when a spawn card had to be posted through the PTB fallback
    (Richgram unavailable); the pyrogram client answers the normal case.
    """
    query = update.callback_query
    match = re.match(r"^spawn_hint:(-?\d+)$", query.data or "")
    if not match:
        return
    chat_id = int(match.group(1))
    message = query.message
    message_id = getattr(message, "message_id", None)
    answer = spawn_hint_answer(chat_id, message_id, last_characters.get(chat_id))
    await query.answer(text=answer, show_alert=True)


application.add_handler(
    CallbackQueryHandler(_spawn_hint_ptb, pattern=re.compile(r"^spawn_hint:-?\d+$"))
)


@app.on_inline_query(group=100)
async def bridge_pyrogram_inline_to_ptb(client, inline_query):
    """
    Pyrogram remains the single Telegram update receiver.

    Waifu/collection queries are answered directly over MTProto, where premium
    custom emoji survive in the inline media captions. The python-telegram-bot
    Application stays registered as a fallback (and it owns the unprefixed
    Music inline search, which must receive exactly one answer).
    """
    raw_query = (inline_query.query or "").strip()
    routed_query = _waifu_route(raw_query)
    if routed_query is None:
        return

    try:
        if await answer_waifu_inline(client, inline_query, routed_query):
            return
    except Exception:
        logger.exception("MTProto inline answer failed for %r; falling back to PTB bridge", raw_query)

    from_user = inline_query.from_user
    ptb_user = User(
        id=from_user.id,
        first_name=from_user.first_name or "User",
        is_bot=bool(from_user.is_bot),
        last_name=from_user.last_name,
        username=from_user.username,
        language_code=from_user.language_code,
    )

    ptb_inline_query = InlineQuery(
        id=inline_query.id,
        from_user=ptb_user,
        query=routed_query,
        offset=inline_query.offset or "",
        chat_type=(getattr(inline_query.chat_type, "value", inline_query.chat_type) if inline_query.chat_type else None),
    )

    ptb_update = Update(
        update_id=abs(hash(inline_query.id)) % 2147483647,
        inline_query=ptb_inline_query,
    )
    ptb_update.set_bot(application.bot)

    await application.process_update(ptb_update)

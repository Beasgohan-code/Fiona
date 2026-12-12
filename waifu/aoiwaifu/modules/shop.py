import logging

from aoiwaifu.unit.rich_ui import (
    character_info_card,
    reply_photo_panel,
    premium_button,
    premium_text,
    rich_showcase_panel,
    _native_caption,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
import html
import random
from datetime import datetime, timezone
from pyrogram.types import InlineKeyboardMarkup, InputMediaPhoto, InputMediaVideo, InputMediaAnimation
from bson import ObjectId
from pyrogram import filters
from pyrogram.enums import ParseMode
from aoiwaifu import *
from pymongo import ReturnDocument
from aoiwaifu.unit.aoi_rarity import RARITY_NAMES, rarity_map as _RARITY_ID_MAP
from aoiwaifu.unit.media_kind import media_kind
from aoiwaifu.unit.anime_sets import apply_set_completion

logger = logging.getLogger(__name__)
user_shop_state = {}
shop_claim_locks = set()

SHOP_STATE_COLLECTION = "shop_browse_state"
_STATE_FIELDS = ("id", "name", "anime", "rarity", "img_url", "vid_url", "image", "url")


def _slim_character(char):
    """Keep only JSON/BSON-safe fields — never persist ObjectIds."""
    return {k: char.get(k) for k in _STATE_FIELDS if char.get(k) is not None}


async def _save_state(user_id, state):
    """Persist browse state to Mongo so it survives redeploys.

    Any failure degrades to the old in-memory-only behaviour.
    """
    try:
        await db[SHOP_STATE_COLLECTION].update_one(
            {"_id": int(user_id)},
            {
                "$set": {
                    "rarity": state.get("rarity"),
                    "index": int(state.get("index", 0) or 0),
                    "characters": [_slim_character(c) for c in state.get("characters", [])],
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )
    except Exception as exc:
        logger.warning("shop state save failed (keeping in-memory state): %s", exc)


async def _load_state(user_id):
    """Rehydrate browse state from Mongo after a restart. None when absent."""
    try:
        doc = await db[SHOP_STATE_COLLECTION].find_one({"_id": int(user_id)})
    except Exception as exc:
        logger.warning("shop state load failed: %s", exc)
        return None
    if not doc:
        return None
    characters = [c for c in (doc.get("characters") or []) if isinstance(c, dict)]
    if not characters:
        return None
    state = {
        "rarity": doc.get("rarity"),
        "index": min(max(int(doc.get("index", 0) or 0), 0), len(characters) - 1),
        "characters": characters,
    }
    user_shop_state[int(user_id)] = state
    return state


async def _get_state(user_id):
    key = int(user_id)
    state = user_shop_state.get(key) or await _load_state(key)
    if not _shop_state_is_current(state):
        user_shop_state.pop(key, None)
        return None
    return state

SHOP_IMAGE_URL = WAIFU_SHOP_IMAGE
# Rarity reference values; AMV and Cinematic are not sold in the shop.
RARITY_PRICE = {
    "⚪ Common": 20_000,
    "🔵 Rare": 40_000,
    "💮 Special Edition": 75_000,
    "⭐ Legendary": 150_000,
    "🛸 Mythic Edition": 250_000,
    "💝 Valentine Edition": 600_000,
    "🏖️ Summer Edition": 600_000,
    "🌧️ Rainy Edition": 600_000,
    "🎃 Halloween Edition": 600_000,
    "🎄 Christmas Edition": 600_000,
    "❄️ Winter Edition": 600_000,
    "⚜️ Divine Edition": 2_500_000,
    "💠 Prismatic Edition": 3_000_000,
    "🎥 AMV Edition": 5_000_000,
    "🔞 Ecchi": 900_000,
    "🌌 Celestial Edition": 1_400_000,
    "💎 Luxury Edition": 2_200_000,
    "🔮 Limited Edition": 3_500_000,
    "🎬 Cinematic Edition": 4_000_000,
}
# Legacy records retain their last configured values without becoming shop options.
LEGACY_RARITY_PRICE = {
    "🎇 New Year Edition": 600_000,
    "🎍 Festival Edition": 600_000,
}

# AMV and Cinematic are spawn-gated and never sold, including through stale state.
_HIDDEN_SHOP_RARITY_IDS = {14, 19}
_HIDDEN_SHOP_RARITIES = {name for rid, name in _RARITY_ID_MAP.items() if rid in _HIDDEN_SHOP_RARITY_IDS}
SHOP_RARITIES = [
    (rarity, rarity.split(maxsplit=1)[0])
    for rarity in RARITY_NAMES
    if rarity not in _HIDDEN_SHOP_RARITIES
]
_SHOP_RARITY_NAMES = frozenset(rarity for rarity, _ in SHOP_RARITIES)


def _shop_state_is_current(state):
    """Never reuse retired, unknown, or spawn-only saved shop categories."""
    return isinstance(state, dict) and isinstance(state.get('rarity'), str) and state['rarity'] in _SHOP_RARITY_NAMES


def _shop_character_is_current(state, character):
    """A snapshot must belong to its allowed category and have a real price."""
    return (
        _shop_state_is_current(state)
        and isinstance(character, dict)
        and character.get('rarity') == state['rarity']
        and character.get('rarity') in RARITY_PRICE
    )

# Per-rarity premium icons. Glyph keys resolve against the supplied custom
# emoji packs; everything else uses the nearest verified registry icon.
RARITY_BUTTON_ICONS = {
    "⚪": "⚪",
    "🔵": "RANK_2",          # DB-only glyph — silver-medal stand-in
    "💮": "SPARKLES",
    "⭐": "STAR",
    "🛸": "🛸",
    "💝": "💝",
    "🏖️": "TICKET_PASS",
    "🌧️": "🌧️",
    "🎃": "🎃",
    "🎄": "🎄",
    "❄️": "❄️",
    "🎥": "🎥",
    "🔞": "BAN_BLOCK",
    "🌌": "SPARKLES_AI",
    "💎": "💎",
    "🔮": "🔮",
    "⚜️": "STAR",
    "💠": "SPARKLES",
}


def _rarity_button_icon(rarity: str) -> str:
    glyph = str(rarity).split(maxsplit=1)[0]
    return RARITY_BUTTON_ICONS.get(glyph, "STAR")


def build_shop_keyboard() -> InlineKeyboardMarkup:
    """Rarity grid shown by the 'Open Shop' step (Summon-style SELECT RARITY)."""
    buttons = [
        premium_button(rarity.split(maxsplit=1)[1], emoji=_rarity_button_icon(rarity), style='PRIMARY', callback_data=f'xeno_{i}')
        for i, (rarity, _) in enumerate(SHOP_RARITIES)
    ]
    keyboard = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    keyboard.append([
        premium_button('Back', emoji='LEFT_CHEVRON', style='PRIMARY', callback_data='shop_home'),
    ])
    return InlineKeyboardMarkup(keyboard)

def build_entry_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button('Open Shop', emoji='CART', style='SUCCESS', callback_data='open_shop'),
    ]])

def entry_caption() -> str:
    return rich_showcase_panel(
        'WELCOME TO SHOP',
        "<blockquote>🎴 Official characters are up for sale."
        " Browse the catalog and buy your favorites with coins.</blockquote>",
        '🛒',
    )

def rarity_grid_caption() -> str:
    return rich_showcase_panel(
        'SELECT RARITY',
        "<blockquote>Choose a rarity to browse the catalog.</blockquote>",
        '🛒',
    )

def safe_split(data, sep='_', expected=2):
    parts = data.split(sep)
    if len(parts) < expected:
        parts += [None] * (expected - len(parts))
    return parts[:expected]

def is_video(url):
    return media_kind(url) in ("video", "gif")

async def _edit_shop_message_media(msg, media_url: str, caption: str, reply_markup: InlineKeyboardMarkup):
    """
    Edit the existing shop message in place instead of deleting and sending a new message.

    The card caption is rich HTML (``<h4>``/``<blockquote>``/``<tg-emoji>``), which
    Telegram's Bot API rejects inside ``editMessageMedia``/``editMessageCaption``.
    Convert it with the native-caption codec first — the same one edit_panel uses —
    so the edit lands cleanly and the next card actually shows up.
    """
    caption = _native_caption(premium_text(caption))
    kind = media_kind(media_url)
    if kind == "video":
        media_obj = InputMediaVideo(media=media_url, caption=caption, parse_mode=ParseMode.HTML)
    elif kind == "gif":
        media_obj = InputMediaAnimation(media=media_url, caption=caption, parse_mode=ParseMode.HTML)
    else:
        media_obj = InputMediaPhoto(media=media_url, caption=caption, parse_mode=ParseMode.HTML)
    try:
        await msg.edit_media(media=media_obj, reply_markup=reply_markup)
        return True
    except Exception as exc:
        logger.warning("shop card media edit failed (%s); trying caption edit", exc)
        try:
            await msg.edit_caption(caption=caption, reply_markup=reply_markup, parse_mode=ParseMode.HTML)
            return True
        except Exception as exc2:
            logger.warning("shop card caption edit failed: %s", exc2)
            return False

@app.on_message(filters.command(['shop', 'hshop', 'hshopmenu']))
async def shop_menu(client, message):
    await reply_photo_panel(message,
        photo=SHOP_IMAGE_URL,
        caption=premium_text(entry_caption()),
        reply_markup=build_entry_keyboard(),
        parse_mode=ParseMode.HTML,
    )

@app.on_callback_query(filters.regex('^xeno_\\d+$'))
async def show_rarity_list(client, callback_query):
    lang = await get_effective_lang(callback_query)
    _, index_str = safe_split(callback_query.data, '_', 2)
    idx = int(index_str)
    if idx < 0 or idx >= len(SHOP_RARITIES):
        return await callback_query.answer(tr('Invalid rarity selection!', lang), show_alert=True)
    rarity, _ = SHOP_RARITIES[idx]
    user_id = callback_query.from_user.id
    characters = await collection.find({'rarity': rarity}).to_list(length=200)
    if not characters:
        return await callback_query.answer(tr('No characters found for this rarity!', lang), show_alert=True)
    random.shuffle(characters)
    user_id = int(user_id)
    user_shop_state[user_id] = {'rarity': rarity, 'index': 0, 'characters': characters[:5]}
    await _save_state(user_id, user_shop_state[user_id])
    await show_character(client, callback_query.message, user_id)
    await callback_query.answer()

async def show_character(client, msg, user_id):
    lang = await get_effective_lang(msg)
    data = user_shop_state.get(int(user_id)) or await _load_state(user_id)
    if not _shop_state_is_current(data):
        return
    char = data['characters'][data['index']]
    if not _shop_character_is_current(data, char):
        return
    price = RARITY_PRICE[char['rarity']]
    user = await user_collection.find_one({'id': user_id}, {'balance': 1, 'characters': 1}) or {}
    balance = int(user.get('balance', 0) or 0)
    owned = sum(
        1 for item in (user.get('characters') or [])
        if isinstance(item, dict) and str(item.get('id')) == str(char.get('id'))
    )
    purchase_hint = (
        "You can afford this character now."
        if balance >= price
        else f"You need {price - balance:,} more coins to afford this character."
    )
    caption = character_info_card(
        char.get('name', 'Unknown'),
        char.get('anime', 'Unknown'),
        char.get('rarity', 'Unknown'),
        char.get('id', '?'),
        heading="Shop Character",
        heading_icon="🛍️",
        extra_lines=[
            f"💰 <b>Price</b> · <code>{price:,}</code> coins",
            f"👛 <b>Your wallet</b> · <code>{balance:,}</code> coins",
            f"📦 <b>Already owned</b> · <code>{owned}</code>",
        ],
        footer=f"<p><i>{html.escape(purchase_hint)}</i></p>",
    )
    keyboard = [
        [
            premium_button('◀', emoji='LEFT_CHEVRON', style='PRIMARY', callback_data='prev_char'),
            premium_button('▶', emoji='RIGHT_CHEVRON', style='PRIMARY', callback_data='next_char'),
        ],
        [
            premium_button(f"Buy · {price:,}", emoji='CART', style='SUCCESS', callback_data=f"claim_{data['index']}"),
        ],
        [
            premium_button('Refresh · 5k', emoji='REFRESH', style='SUCCESS', callback_data='refresh_chars'),
            premium_button('Back', emoji='LEFT_CHEVRON', style='PRIMARY', callback_data='open_shop'),
        ],
    ]
    image_url = char.get('vid_url') or char.get('img_url') or char.get('image') or char.get('url')
    if not image_url:
        try:
            return await msg.edit_caption(caption=_native_caption(premium_text(tr_panel(f'{caption}\n\n❌ <i>No valid media URL for this character.</i>', lang))), reply_markup=InlineKeyboardMarkup(keyboard), parse_mode=ParseMode.HTML)
        except Exception as exc:
            logger.warning("shop card missing-media caption edit failed: %s", exc)
            return
    await _edit_shop_message_media(msg=msg, media_url=image_url, caption=caption, reply_markup=InlineKeyboardMarkup(keyboard))

async def _send_entry_card(msg):
    await _edit_shop_message_media(
        msg=msg,
        media_url=SHOP_IMAGE_URL,
        caption=entry_caption(),
        reply_markup=build_entry_keyboard(),
    )

@app.on_callback_query(filters.regex('^shop_back$|^shop_home$'))
async def shop_back_callback(client, callback_query):
    """Backwards-compatible alias: back to the WELCOME TO SHOP card."""
    await _send_entry_card(callback_query.message)
    await callback_query.answer()

@app.on_callback_query(filters.regex('^open_shop$'))
async def open_shop_callback(client, callback_query):
    await _edit_shop_message_media(
        msg=callback_query.message,
        media_url=SHOP_IMAGE_URL,
        caption=rarity_grid_caption(),
        reply_markup=build_shop_keyboard(),
    )
    await callback_query.answer()

@app.on_callback_query(filters.regex('^refresh_chars$'))
async def refresh_shop_chars(client, callback_query):
    lang = await get_effective_lang(callback_query)
    user_id = callback_query.from_user.id
    state = await _get_state(user_id)
    if not state:
        return await callback_query.answer(tr('Start from /shop again!', lang), show_alert=True)
    characters = await collection.find({'rarity': state['rarity']}).to_list(length=200)
    if not characters:
        return await callback_query.answer(tr('No characters found!', lang), show_alert=True)
    refresh_cost = 5000
    updated_user = await user_collection.find_one_and_update({'id': user_id, 'balance': {'$gte': refresh_cost}}, {'$inc': {'balance': -refresh_cost}}, return_document=ReturnDocument.AFTER)
    if not updated_user:
        return await callback_query.answer(tr('❌ Need 5,000 coins to refresh!', lang), show_alert=True)
    random.shuffle(characters)
    state['index'] = 0
    state['characters'] = characters[:5]
    await _save_state(user_id, state)
    await show_character(client, callback_query.message, user_id)
    await callback_query.answer(tr('🔄 Shop refreshed!', lang))

@app.on_callback_query(filters.regex('^next_char$'))
async def next_character(client, callback_query):
    lang = await get_effective_lang(callback_query)
    user_id = callback_query.from_user.id
    state = await _get_state(user_id)
    if not state:
        return await callback_query.answer(tr('Start from /shop again!', lang), True)
    if state['index'] >= len(state['characters']) - 1:
        return await callback_query.answer(tr('No more heroes!', lang), True)
    state['index'] += 1
    await _save_state(user_id, state)
    await show_character(client, callback_query.message, user_id)
    await callback_query.answer()

@app.on_callback_query(filters.regex('^prev_char$'))
async def prev_character(client, callback_query):
    lang = await get_effective_lang(callback_query)
    user_id = callback_query.from_user.id
    state = await _get_state(user_id)
    if not state:
        return await callback_query.answer(tr('Start from /shop again!', lang), True)
    if state['index'] <= 0:
        return await callback_query.answer(tr('Already at first hero!', lang), True)
    state['index'] -= 1
    await _save_state(user_id, state)
    await show_character(client, callback_query.message, user_id)
    await callback_query.answer()

@app.on_callback_query(filters.regex('^claim_\\d+$'))
async def claim_character(client, callback_query):
    lang = await get_effective_lang(callback_query)
    user_id = callback_query.from_user.id
    if user_id in shop_claim_locks:
        return await callback_query.answer(tr('⏳ Purchase in progress, please wait!', lang), show_alert=True)
    shop_claim_locks.add(user_id)
    try:
        _, index_str = safe_split(callback_query.data, '_', 2)
        state = await _get_state(user_id)
        if not state or not state.get('characters'):
            return await callback_query.answer(tr('Open /shop again!', lang), show_alert=True)
        idx = int(index_str)
        if idx < 0 or idx >= len(state['characters']):
            return await callback_query.answer(tr('Invalid character selection!', lang), show_alert=True)
        char = state['characters'][idx]
        if not _shop_character_is_current(state, char):
            return await callback_query.answer(tr('That rarity is not available in the shop. Open /shop again.', lang), show_alert=True)
        # Saved snapshots can outlive an admin edit or catalog deletion.
        current = await collection.find_one({'id': char.get('id')}) if char.get('id') is not None else None
        if not _shop_character_is_current(state, current):
            return await callback_query.answer(tr('This character changed or is no longer available. Open /shop again.', lang), show_alert=True)
        char = current
        price = RARITY_PRICE[char['rarity']]
        updated_user = await user_collection.find_one_and_update({'id': user_id, 'balance': {'$gte': price}}, {'$inc': {'balance': -price}, '$push': {'characters': ({'_id': ObjectId(), 'img_url': char.get('img_url'), 'name': char.get('name'), 'anime': char.get('anime'), 'rarity': char.get('rarity'), 'id': char.get('id')} | ({'vid_url': char.get('vid_url')} if char.get('vid_url') else {}))}}, return_document=ReturnDocument.AFTER)
        if not updated_user:
            return await callback_query.answer(tr('❌ Not enough coins or not registered!', lang), show_alert=True)
        set_line = None
        try:
            set_line = await apply_set_completion(int(user_id), updated_user.get('characters') or [], char.get('anime'))
        except Exception as exc:
            logger.warning('set completion check failed: %s', exc)
        new_balance = int(updated_user.get('balance', 0) or 0)
        buyer_name = html.escape(str(callback_query.from_user.first_name or 'Collector'))
        success_caption = character_info_card(
            char.get('name', 'Unknown'),
            char.get('anime', 'Unknown'),
            char.get('rarity', 'Unknown'),
            char.get('id', '?'),
            heading="Purchase Successful",
            heading_icon="✅",
            extra_lines=[
                f"👑 <b>Buyer</b> · <a href='tg://user?id={int(user_id)}'>{buyer_name}</a>",
                f"💰 <b>Spent</b> · <code>{price:,}</code> coins",
                f"👛 <b>New wallet</b> · <code>{new_balance:,}</code> coins",
                *([set_line] if set_line else []),
            ],
        )
        success_keyboard = InlineKeyboardMarkup([[
            premium_button('Back to shop', emoji='LEFT_CHEVRON', style='PRIMARY', callback_data='open_shop'),
        ]])
        await _edit_shop_message_media(
            msg=callback_query.message,
            media_url=char.get('vid_url') or char.get('img_url') or char.get('image') or char.get('url') or SHOP_IMAGE_URL,
            caption=success_caption,
            reply_markup=success_keyboard,
        )
        await callback_query.answer(tr('🎉 Purchase complete!', lang))
    finally:
        shop_claim_locks.discard(user_id)

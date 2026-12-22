import logging
from aoiwaifu.unit.rich_ui import (
    reply_media_panel,
    reply_panel,
    edit_media_caption,
    edit_panel,
    premium_button,
    premium_text,
    rich_card,
    reply_notice,
)
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t
from aoiwaifu.unit.aoi_rarity import rarity_emoji_id, rarity_premium_html, rarity_premium_icon
from aoiwaifu import *
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, CallbackQuery, Message
from pyrogram.errors import ChatAdminRequired, UserNotParticipant
from collections import Counter
from itertools import groupby
import math
from html import escape
from pyrogram import enums


logger = logging.getLogger(__name__)


async def _edit_harem_panel(message, text: str, reply_markup=None) -> bool:
    """Edit native media by caption, while keeping text and Richgram edits intact."""
    if any(
        getattr(message, field, None) is not None
        for field in ("photo", "video", "animation", "document", "audio", "voice", "video_note")
    ):
        return await edit_media_caption(message, text, reply_markup=reply_markup)
    return await edit_panel(message, text, reply_markup=reply_markup)


async def check_support_channel(client: Client, user_id: int) -> bool:
    if user_id == x:
        return True
    try:
        await client.get_chat_member(SUPPORT_CHANNEL, user_id)
        return True
    except UserNotParticipant:
        return False
    except ChatAdminRequired:
        logger.warning(f'Bot needs admin privileges in {SUPPORT_CHANNEL} to check membership.')
        return False
    except Exception as e:
        logger.warning(f'Error checking support channel membership: {e}')
        return False

async def fetch_user_characters(user_id):
    user = await user_collection.find_one({'id': user_id})
    if not user:
        return (None, 'You have not guessed any characters yet. Use /waifu and try again.')
    raw_characters = user.get('characters') or []
    if not isinstance(raw_characters, list):
        return (None, '⚠️ Your character collection data is invalid. Please contact support.')
    characters = [c for c in raw_characters if isinstance(c, dict) and c.get('id') is not None]
    if not characters:
        return (None, 'No valid characters found in your collection.')
    return (characters, None)


def _filter_collection_by_anime(characters, query):
    """Case-insensitively filter owned characters by an anime title fragment."""
    query = str(query or '').strip().casefold()
    if not query:
        return list(characters)
    return [
        character for character in characters
        if query in str(character.get('anime') or '').casefold()
    ]


def _build_harem_keyboard(user_id, page, total_pages, filter_rarity, anime_filter, lang):
    """Build the collection shortcuts, rarity filter, and owner-scoped navigation."""
    keyboard = [
        [
            premium_button(
                tr('Collection', lang),
                emoji='GLOBE_LANG',
                style='PRIMARY',
                switch_inline_query_current_chat=f'collection.{user_id}',
            ),
            premium_button(
                tr('AMV', lang),
                emoji='VIDEO_ON',
                style='SUCCESS',
                switch_inline_query_current_chat=f'collection.{user_id}.AMV',
            ),
        ],
        [
            premium_button(
                tr('Change rarity' if filter_rarity else 'Filter by rarity', lang),
                emoji='SLIDERS_EQ',
                style='PRIMARY',
                callback_data=f'harem_rarity_filter:{user_id}:{page}',
            )
        ],
    ]

    noop_callback = 'harem_page_indicator:noop'
    nav_buttons = []
    if page > 0:
        nav_buttons.append(
            premium_button(
                '⬅️',
                emoji='BACK_ARROW',
                style='PRIMARY',
                callback_data=f"harem:{page - 1}:{user_id}:{filter_rarity or 'None'}",
            )
        )
    else:
        nav_buttons.append(premium_button('🚫', emoji='BAN_BLOCK', style='DANGER', callback_data=noop_callback))
    nav_buttons.append(
        premium_button(f'{page + 1} / {total_pages}', emoji='GRID', style='SUCCESS', callback_data=noop_callback)
    )
    if page < total_pages - 1:
        nav_buttons.append(
            premium_button(
                '➡️',
                emoji='FORWARD_ARROW',
                style='PRIMARY',
                callback_data=f"harem:{page + 1}:{user_id}:{filter_rarity or 'None'}",
            )
        )
    else:
        nav_buttons.append(premium_button('🚫', emoji='BAN_BLOCK', style='DANGER', callback_data=noop_callback))
    keyboard.append(nav_buttons)

    if anime_filter:
        keyboard.append([
            premium_button(
                tr('Clear anime filter', lang),
                emoji='CLOSE',
                style='DANGER',
                callback_data=f'remove_anime_filter:{user_id}',
            )
        ])
    if filter_rarity:
        keyboard.append([
            premium_button(
                tr('Remove filter', lang),
                emoji='CLOSE',
                style='DANGER',
                callback_data=f'remove_filter:{user_id}',
            )
        ])
    return InlineKeyboardMarkup(keyboard)


def _build_rarity_filter_keyboard(user_id, current_filter=None, lang='en', return_page=None):
    """Render a selectable rarity grid, optionally with a link back to /harem."""
    keyboard = []
    row = []
    for index, (rarity, emoji) in enumerate(rarity_map2.items(), 1):
        label = rarity.split(maxsplit=1)[1] if ' ' in rarity else rarity
        if label.endswith(' Edition'):
            label = label[:-len(' Edition')]
        selected = rarity == current_filter
        button_text = f"{'✅ ' if selected else ''}{emoji} {label}"
        row.append(premium_button(
            tr(button_text, lang),
            emoji=rarity_emoji_id(rarity),
            style='SUCCESS' if selected else 'PRIMARY',
            callback_data=f'set_rarity:{user_id}:{rarity}',
        ))
        if index % 3 == 0:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    keyboard.append([
        premium_button(
            tr('✅ All rarities' if current_filter is None else 'All rarities', lang),
            emoji='GRID',
            style='SUCCESS' if current_filter is None else 'PRIMARY',
            callback_data=f'set_rarity:{user_id}:None',
        )
    ])
    if return_page is not None:
        keyboard.append([
            premium_button(
                tr('Back to collection', lang),
                emoji='BACK_ARROW',
                style='PRIMARY',
                callback_data=f"harem:{return_page}:{user_id}:{current_filter or 'None'}",
            )
        ])
    return InlineKeyboardMarkup(keyboard)


def _build_rarity_filter_panel(current_filter=None):
    current = escape(str(current_filter or 'All rarities'))
    return rich_card(
        'Collection filter',
        f"Choose a rarity to narrow your collection.\nCurrent filter: <b>{current}</b>\nYour choice applies immediately.",
        '💎',
    )


async def _fetch_catalog_anime_counts(anime_titles):
    """Count catalog characters for several anime titles with one query."""
    anime_titles = list(dict.fromkeys(anime_titles))
    if not anime_titles:
        return {}
    cursor = collection.aggregate([
        {'$match': {'anime': {'$in': anime_titles}}},
        {'$group': {'_id': '$anime', 'count': {'$sum': 1}}},
    ])
    counts = await cursor.to_list(length=None)
    return {item['_id']: item.get('count', 0) for item in counts}


def _invalidate_inline_collection_cache(user_id):
    try:
        from aoiwaifu.modules.inlinequery import user_collection_cache
        user_collection_cache.pop(str(user_id), None)
    except Exception:
        pass


def _build_pinned_characters_view(user_id, user, lang):
    """Build a safe pinned-character panel with one-tap unpin actions."""
    pinned = [str(cid) for cid in user.get('pinned_characters') or []]
    if not pinned:
        return (
            premium_text(rich_card(
                'Pinned characters',
                tr("You haven't pinned any characters yet. Use /pincharacter <character_id>.", lang),
                '📌',
            )),
            None,
        )

    owned_by_id = {}
    for char in user.get('characters') or []:
        if isinstance(char, dict) and char.get('id') is not None:
            owned_by_id.setdefault(str(char['id']), char)

    lines = []
    keyboard = []
    for index, character_id in enumerate(pinned, 1):
        char = owned_by_id.get(character_id)
        if char:
            name = escape(str(char.get('name', 'Unknown Character')))
            rarity = rarity_premium_html(str(char.get('rarity', 'Unknown')))
            lines.append(f"{index}. <b>{name}</b> — {rarity} <code>#{escape(character_id)}</code>")
        else:
            lines.append(f'{index}. <code>#{escape(character_id)}</code> — <i>not in current collection</i>')
        if character_id.isdigit():
            keyboard.append([premium_button(
                tr(f'Unpin #{character_id}', lang),
                emoji='CLOSE',
                style='DANGER',
                callback_data=f'pinnedchars:remove:{user_id}:{character_id}',
            )])

    lines.append(f'\n{len(pinned)}/10 pinned')
    return (
        premium_text(rich_card('Your pinned characters', '\n'.join(lines), '📌')),
        InlineKeyboardMarkup(keyboard) if keyboard else None,
    )


@app.on_message(filters.command(['pincharacter', 'hpin']))
async def pin_character_handler(client: Client, message: Message):
    lang = await get_effective_lang(message)
    if not message.from_user:
        return
    if len(message.command) < 2 or not message.command[1].isdigit():
        return await reply_notice(message, tr('Usage: /pincharacter <character_id>\nExample: /pincharacter 205', lang))
    user_id = message.from_user.id
    character_id = str(message.command[1])
    user = await user_collection.find_one({'id': user_id})
    if not user:
        return await reply_notice(message, tr('Your collection is empty.', lang))
    owned = any((isinstance(char, dict) and str(char.get('id')) == character_id for char in user.get('characters') or []))
    if not owned:
        return await reply_notice(message, tr("You don't own this character.", lang))
    pinned = [str(cid) for cid in user.get('pinned_characters') or []]
    if character_id in pinned:
        return await reply_notice(message, tr(f'Character #{character_id} is already pinned.', lang))
    if len(pinned) >= 10:
        return await reply_notice(message, tr('You can pin a maximum of 10 characters. Use /unpincharacter <id> first.', lang))
    pinned.append(character_id)
    await user_collection.update_one({'id': user_id}, {'$set': {'pinned_characters': pinned}})
    _invalidate_inline_collection_cache(user_id)
    await reply_notice(message, tr(f'📌 Character #{character_id} pinned. It will appear at the top of your inline collection.', lang))

@app.on_message(filters.command(['unpincharacter', 'hunpin']))
async def unpin_character_handler(client: Client, message: Message):
    lang = await get_effective_lang(message)
    if not message.from_user:
        return
    if len(message.command) < 2 or not message.command[1].isdigit():
        return await reply_notice(message, tr('Usage: /unpincharacter <character_id>\nExample: /unpincharacter 205', lang))
    user_id = message.from_user.id
    character_id = str(message.command[1])
    user = await user_collection.find_one({'id': user_id})
    pinned = [str(cid) for cid in user.get('pinned_characters') or []] if user else []
    if character_id not in pinned:
        return await reply_notice(message, tr(f'Character #{character_id} is not pinned.', lang))
    pinned.remove(character_id)
    await user_collection.update_one({'id': user_id}, {'$set': {'pinned_characters': pinned}})
    _invalidate_inline_collection_cache(user_id)
    await reply_notice(message, tr(f'📌 Character #{character_id} unpinned.', lang))

@app.on_message(filters.command(['pinnedcharacters', 'pinlist']))
async def pinlist_handler(client: Client, message: Message):
    lang = await get_effective_lang(message)
    if not message.from_user:
        return
    user = await user_collection.find_one({'id': message.from_user.id}) or {}
    panel, keyboard = _build_pinned_characters_view(message.from_user.id, user, lang)
    return await reply_panel(message,
        panel,
        reply_markup=keyboard,
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
    )


@app.on_callback_query(filters.regex('^pinnedchars:remove:'))
async def pinned_character_remove_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        _, action, user_id, character_id = callback_query.data.split(':', 3)
        user_id = int(user_id)
        if action != 'remove' or callback_query.from_user.id != user_id:
            await callback_query.answer(tr("It's not your pinned list!", lang), show_alert=True)
            return
        user = await user_collection.find_one({'id': user_id}) or {}
        pinned = [str(cid) for cid in user.get('pinned_characters') or []]
        if character_id not in pinned:
            await callback_query.answer(tr('This character is no longer pinned.', lang), show_alert=True)
            return
        pinned.remove(character_id)
        await user_collection.update_one({'id': user_id}, {'$set': {'pinned_characters': pinned}})
        _invalidate_inline_collection_cache(user_id)
        user['pinned_characters'] = pinned
        panel, keyboard = _build_pinned_characters_view(user_id, user, lang)
        await callback_query.answer(tr(f'Character #{character_id} unpinned.', lang))
        await _edit_harem_panel(callback_query.message, panel, keyboard)
    except Exception as exc:
        logger.warning(f'Error removing pinned collection character: {exc}')
        try:
            await callback_query.answer(tr('Could not update your pinned list. Please try again.', lang), show_alert=True)
        except Exception:
            pass


@app.on_message(filters.command(['harem', 'collection', 'claimlist']))
async def harem_handler(client: Client, message: Message):
    user_id = message.from_user.id
    page = 0
    user = await user_collection.find_one({'id': user_id})
    filter_rarity = user.get('filter_rarity', None) if user else None
    anime_filter = ' '.join((message.command or [])[1:]).strip()
    if user:
        if anime_filter:
            await user_collection.update_one(
                {'id': user_id},
                {'$set': {'collection_anime_filter': anime_filter}},
            )
        else:
            await user_collection.update_one(
                {'id': user_id},
                {'$unset': {'collection_anime_filter': ''}},
            )
    await display_harem(client, message, user_id, page, filter_rarity, is_initial=True)

async def display_harem(client, message, user_id, page, filter_rarity, is_initial=False, callback_query=None):
    # Initialize language before any operation that can fail, so error handlers can use it too.
    lang = await get_effective_lang(callback_query or message, user_id=user_id)
    try:
        user_db = await user_collection.find_one({'id': user_id})
        fallback_name = message.from_user.first_name if is_initial and getattr(message, 'from_user', None) and message.from_user.first_name else 'Collector'
        user_first_name = (user_db.get('first_name') if user_db else None) or fallback_name
        characters, error = await fetch_user_characters(user_id)
        if error:
            error_text = premium_text(tr(error, lang))
            if is_initial:
                return await reply_panel(message,error_text, parse_mode=enums.ParseMode.HTML)
            await _edit_harem_panel(callback_query.message, error_text)
            return
        characters = sorted(characters, key=lambda x: (str(x.get('anime', '')), str(x.get('id', ''))))
        all_characters = characters
        anime_filter = (user_db or {}).get('collection_anime_filter')
        if anime_filter:
            characters = _filter_collection_by_anime(characters, anime_filter)
            if not characters:
                clear_button = [[premium_button(
                    tr('Clear anime filter', lang),
                    emoji='CLOSE',
                    style='DANGER',
                    callback_data=f'remove_anime_filter:{user_id}',
                )]]
                empty_text = rich_card(
                    'Collection filter',
                    f"No characters found for anime: <b>{escape(str(anime_filter))}</b>. Try a shorter title or clear the filter.",
                    '🔎',
                )
                if is_initial:
                    return await reply_panel(message,
                        premium_text(tr(empty_text, lang)),
                        reply_markup=InlineKeyboardMarkup(clear_button),
                        parse_mode=enums.ParseMode.HTML,
                    )
                await _edit_harem_panel(callback_query.message, tr(empty_text, lang), InlineKeyboardMarkup(clear_button))
                return
        if filter_rarity:
            filtered_characters = [c for c in characters if c.get('rarity') == filter_rarity]
            if not filtered_characters:
                keyboard = [
                    [premium_button(
                        tr('Change rarity', lang),
                        emoji='SLIDERS_EQ',
                        style='PRIMARY',
                        callback_data=f'harem_rarity_filter:{user_id}:0',
                    )],
                    [premium_button(
                        tr('Remove filter', lang),
                        emoji='CLOSE',
                        style='DANGER',
                        callback_data=f'remove_filter:{user_id}',
                    )],
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)
                empty_filter_text = rich_card(
                    'Collection filter',
                    f"No characters found with rarity: <b>{escape(str(filter_rarity))}</b>. Clear this filter to browse your full collection.",
                    '🔎',
                )
                if is_initial:
                    return await reply_panel(message,
                        premium_text(tr(empty_filter_text, lang)),
                        reply_markup=reply_markup,
                        parse_mode=enums.ParseMode.HTML,
                    )
                await _edit_harem_panel(callback_query.message, tr(empty_filter_text, lang), reply_markup)
                return
            characters = filtered_characters
        total_items = len(characters)
        character_counts = Counter(str(character.get('id', '')) for character in characters)
        unique_characters = list({str(character.get('id')): character for character in characters}.values())
        items_per_page = 10
        total_pages = max(1, math.ceil(len(unique_characters) / items_per_page))
        if page < 0 or page >= total_pages:
            page = 0
        lang = await get_effective_lang(callback_query or message, user_id=user_id)
        if anime_filter:
            title_mode = f" | {escape(str(anime_filter))}"
        elif filter_rarity:
            title_mode = f" | {rarity_premium_html(str(filter_rarity))}"
        else:
            title_mode = ""
        harem_message = (
            f"🎒 <b>{escape(user_first_name)}'s Collection</b>{title_mode} "
            f"(Total: {total_items:,})\n"
        )
        current_characters = unique_characters[page * items_per_page:(page + 1) * items_per_page]
        current_grouped_characters = {k: list(v) for k, v in groupby(current_characters, key=lambda x: x.get('anime', 'Unknown Anime'))}
        catalog_anime_counts = await _fetch_catalog_anime_counts(current_grouped_characters)
        for anime, chars in current_grouped_characters.items():
            total_anime_chars = catalog_anime_counts.get(anime, 0)
            owned_in_anime = len({
                str(character.get('id'))
                for character in all_characters
                if character.get('anime', 'Unknown Anime') == anime
            })
            harem_message += (
                f"\n <b>{escape(str(anime))}</b>  {owned_in_anime}/{total_anime_chars}\n"
            )
            for character in chars:
                character_id = str(character.get('id', '?'))
                count = character_counts.get(character_id, 1)
                rarity_emoji = rarity_premium_icon(character.get('rarity'))
                harem_message += (
                    f"◈ <code>{escape(character_id)}</code> "
                    f"⌠{rarity_emoji}⌡ {escape(str(character.get('name', 'Unknown Character')))} ×{count}\n"
                )
            harem_message += "\n"
        harem_message += f"\n<b>Page: {page + 1}/{total_pages}</b>"
        reply_markup = _build_harem_keyboard(
            user_id,
            page,
            total_pages,
            filter_rarity,
            anime_filter,
            lang,
        )

        # Summon-bot parity: media is sent only for the favorite ("cover")
        # character — never a random wallpaper when there is no favorite.
        harem_photo = None
        if not anime_filter:
            fav_ids = (user_db.get('favorites') or []) if user_db else []
            if fav_ids:
                fav_char = next((c for c in characters if str(c.get('id')) == str(fav_ids[0]) and (c.get('vid_url') or c.get('img_url'))), None)
                if fav_char:
                    harem_photo = fav_char.get('vid_url') or fav_char.get('img_url')

        localized_caption = tr(harem_message, lang)
        if is_initial:
            if harem_photo:
                try:
                    return await reply_media_panel(message,
                        media_url=harem_photo,
                        caption=localized_caption,
                        reply_markup=reply_markup,
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    logger.warning('harem cover media failed; falling back to a text card')
            return await reply_panel(message,
                premium_text(localized_caption),
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML,
            )
        await _edit_harem_panel(callback_query.message, localized_caption, reply_markup)
    except Exception as e:
        logger.warning(f'Error in display_harem: {e}')
        error_msg = premium_text(tr('⚠️ Could not load this collection page. Please try again.', lang))
        if is_initial:
            await reply_panel(message,error_msg, parse_mode=enums.ParseMode.HTML)
        elif callback_query:
            await _edit_harem_panel(callback_query.message, error_msg)

@app.on_callback_query(filters.regex('^remove_filter'))
async def remove_filter_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        _, user_id = callback_query.data.split(':')
        user_id = int(user_id)
        if callback_query.from_user.id != user_id:
            await callback_query.answer(tr("It's not your Harem!", lang), show_alert=True)
            return
        await user_collection.update_one({'id': user_id}, {'$set': {'filter_rarity': None}}, upsert=True)
        await callback_query.answer(tr('Filter removed. Showing all rarities.', lang))
        await display_harem(
            client,
            callback_query.message,
            user_id,
            page=0,
            filter_rarity=None,
            is_initial=False,
            callback_query=callback_query,
        )
    except Exception as e:
        logger.warning(f'Error in remove_filter callback: {e}')
@app.on_callback_query(filters.regex('^remove_anime_filter:'))
async def remove_anime_filter_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        _, user_id = callback_query.data.split(':')
        user_id = int(user_id)
        if callback_query.from_user.id != user_id:
            await callback_query.answer(tr("It's not your Harem!", lang), show_alert=True)
            return
        await user_collection.update_one(
            {'id': user_id},
            {'$unset': {'collection_anime_filter': ''}},
        )
        await callback_query.answer(tr('Anime filter removed.', lang))
        user = await user_collection.find_one({'id': user_id}, {'filter_rarity': 1}) or {}
        await display_harem(
            client,
            callback_query.message,
            user_id,
            page=0,
            filter_rarity=user.get('filter_rarity'),
            is_initial=False,
            callback_query=callback_query,
        )
    except Exception as exc:
        logger.warning(f'Error removing anime collection filter: {exc}')
@app.on_callback_query(filters.regex(r'^harem_rarity_filter:\d+:\d+$'))
async def harem_rarity_filter_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        _, raw_user_id, raw_page = callback_query.data.split(':')
        user_id = int(raw_user_id)
        page = max(0, int(raw_page))
        if getattr(getattr(callback_query, 'from_user', None), 'id', None) != user_id:
            await callback_query.answer(tr("It's not your Harem!", lang), show_alert=True)
            return
        if callback_query.message is None:
            await callback_query.answer(tr('This collection panel is no longer available.', lang), show_alert=True)
            return
        user = await user_collection.find_one({'id': user_id}) or {}
        current_filter = user.get('filter_rarity')
        keyboard = _build_rarity_filter_keyboard(
            user_id,
            current_filter=current_filter,
            lang=lang,
            return_page=page,
        )
        prompt = _build_rarity_filter_panel(current_filter)
        await callback_query.answer()
        await _edit_harem_panel(
            callback_query.message,
            premium_text(tr(prompt, lang)),
            reply_markup=keyboard,
        )
    except Exception as exc:
        logger.warning(f'Error opening harem rarity filter: {exc}')
        try:
            await callback_query.answer(tr('Could not open the rarity filter. Please try again.', lang), show_alert=True)
        except Exception:
            pass


@app.on_callback_query(filters.regex('^harem:'))
async def harem_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        data = callback_query.data
        _, page, user_id, filter_rarity = data.split(':')
        page = int(page)
        user_id = int(user_id)
        filter_rarity = None if filter_rarity == 'None' else filter_rarity
        if callback_query.from_user.id != user_id:
            await callback_query.answer(tr("It's not your Harem!", lang), show_alert=True)
            return
        await callback_query.answer()
        await display_harem(client, callback_query.message, user_id, page, filter_rarity, is_initial=False, callback_query=callback_query)
    except Exception as e:
        logger.warning(f'Error in harem callback: {e}')
@app.on_callback_query(filters.regex('^harem_page_indicator:'))
async def harem_page_indicator_callback(client: Client, callback_query: CallbackQuery):
    """No-op for the disabled 🚫 edge buttons and the page indicator."""
    await callback_query.answer()


@app.on_callback_query(filters.regex('^harem_refresh:'))
async def harem_refresh_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        data = callback_query.data
        _, page, user_id, filter_rarity = data.split(':')
        page = int(page)
        user_id = int(user_id)
        filter_rarity = None if filter_rarity == 'None' else filter_rarity
        if callback_query.from_user.id != user_id:
            await callback_query.answer(tr("It's not your Harem!", lang), show_alert=True)
            return
        await callback_query.answer(tr('Refreshing your collection...', lang))
        await display_harem(client, callback_query.message, user_id, page, filter_rarity, is_initial=False, callback_query=callback_query)
    except Exception as e:
        logger.warning(f'Error in harem_refresh callback: {e}')
@app.on_message(filters.command('hmode'))
async def hmode_handler(client: Client, message: Message):
    lang = await get_effective_lang(message)
    if not message.from_user:
        return
    user_id = message.from_user.id
    user = await user_collection.find_one({'id': user_id}) or {}
    current_filter = user.get('filter_rarity')
    keyboard = _build_rarity_filter_keyboard(
        user_id,
        current_filter=current_filter,
        lang=lang,
    )
    prompt = _build_rarity_filter_panel(current_filter)
    return await reply_panel(
        message,
        premium_text(tr(prompt, lang)),
        reply_markup=keyboard,
        parse_mode=enums.ParseMode.HTML,
    )

@app.on_callback_query(filters.regex('^set_rarity'))
async def set_rarity_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    try:
        _, user_id, filter_rarity = callback_query.data.split(':')
        user_id = int(user_id)
        filter_rarity = None if filter_rarity == 'None' else filter_rarity
        if callback_query.from_user.id != user_id:
            await callback_query.answer(tr("It's not your Harem!", lang), show_alert=True)
            return
        await user_collection.update_one({'id': user_id}, {'$set': {'filter_rarity': filter_rarity}}, upsert=True)
        selected = filter_rarity or 'All'
        await callback_query.answer(tr(f"Showing {selected} rarities", lang))
        await display_harem(
            client,
            callback_query.message,
            user_id,
            page=0,
            filter_rarity=filter_rarity,
            is_initial=False,
            callback_query=callback_query,
        )
    except Exception as e:
        logger.warning(f'Error in set_rarity callback: {e}')
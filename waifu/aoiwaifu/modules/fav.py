from aoiwaifu.unit.rich_ui import (
    reply_photo_panel,
    reply_video_panel,
    edit_panel,
    premium_button,
    premium_text,
    rich_card,
    reply_notice,
)
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr, tr_panel
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, CallbackQuery
from pymongo import MongoClient
from aoiwaifu import app, user_collection
import html

@app.on_message(filters.command('fav'))
async def fav_command(client, message):
    lang = await get_effective_lang(message)
    user_id = message.from_user.id
    if len(message.command) < 2:
        await reply_notice(message, tr('Please provide a character ID. ❌', lang))
        return
    character_id = message.command[1]
    user = await user_collection.find_one({'id': user_id})
    if not user:
        await reply_notice(message, tr('You have not guessed any characters yet. ❌', lang))
        return
    character = next((c for c in user.get('characters', []) if isinstance(c, dict) and str(c.get('id')) == str(character_id)), None)
    if not character:
        await reply_notice(message, tr('This character is not in your collection. ❌', lang))
        return
    if character.get('vid_url'):
        keyboard = InlineKeyboardMarkup([[
            premium_button('Add favorite', emoji='HEART', style='SUCCESS', callback_data=f'fav_yes_{character_id}_{user_id}'),
            premium_button('Cancel', emoji='CLOSE', style='DANGER', callback_data=f'fav_no_{user_id}'),
        ]])
        caption = premium_text(rich_card('Set favorite', f"Make <b>{html.escape(str(character.get('name', 'Unknown')))}</b> your featured character?", '💖'))
        await reply_video_panel(message,video=character['vid_url'], caption=tr(caption, lang), parse_mode='html', reply_markup=keyboard)
    elif 'img_url' in character:
        keyboard = InlineKeyboardMarkup([[
            premium_button('Add favorite', emoji='HEART', style='SUCCESS', callback_data=f'fav_yes_{character_id}_{user_id}'),
            premium_button('Cancel', emoji='CLOSE', style='DANGER', callback_data=f'fav_no_{user_id}'),
        ]])
        caption = premium_text(rich_card('Set favorite', f"Make <b>{html.escape(str(character.get('name', 'Unknown')))}</b> your featured character?", '💖'))
        await reply_photo_panel(message,photo=character['img_url'], caption=tr(caption, lang), parse_mode='html', reply_markup=keyboard)
    else:
        await reply_notice(message, tr('This character has no media (image or video) associated with it. ❌', lang))

@app.on_callback_query(filters.regex('fav_yes_(.+?)_(\\d+)'))
async def fav_yes(client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    payload = callback_query.data[len('fav_yes_'):]
    character_id, sep, user_id_raw = payload.rpartition('_')
    if not sep or not character_id or not user_id_raw.isdigit():
        return await callback_query.answer(tr('Invalid favorite request. Please try /fav again.', lang), show_alert=True)
    character_id, user_id = (character_id, int(user_id_raw))
    if callback_query.from_user.id != user_id:
        await callback_query.answer(tr('This button is not for you! ❌', lang), show_alert=True)
        return
    user = await user_collection.find_one({'id': user_id})
    if not user:
        await reply_notice(callback_query.message, tr('User not found. ❌', lang))
        return
    character = next((c for c in user.get('characters', []) if isinstance(c, dict) and str(c.get('id')) == str(character_id)), None)
    if not character:
        await reply_notice(callback_query.message, tr('Character not found in your collection. ❎', lang))
        return
    user['favorites'] = [character_id]
    await user_collection.update_one({'id': user_id}, {'$set': {'favorites': user['favorites']}})
    await edit_panel(
        callback_query.message,
        tr_panel(rich_card('Favorite updated', f"<b>{html.escape(str(character.get('name', 'Unknown')))}</b> is now featured on your profile.", '💖'), lang),
        reply_markup=None,
    )
    await callback_query.answer(tr('Character added to favorites.', lang))

@app.on_callback_query(filters.regex('^fav_no'))
async def fav_no(client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    owner_raw = callback_query.data[len('fav_no_'):] if callback_query.data.startswith('fav_no_') else None
    if owner_raw and owner_raw.isdigit() and callback_query.from_user.id != int(owner_raw):
        await callback_query.answer(tr('This button is not for you! ❌', lang), show_alert=True)
        return
    await edit_panel(
        callback_query.message,
        rich_card('Favorite unchanged', 'You can try again any time with /fav.', 'ℹ️'),
        reply_markup=None,
    )
    await callback_query.answer(tr('Action canceled.', lang))

from aoiwaifu.unit.rich_ui import (
    character_info_card,
    reply_photo_panel,
    reply_video_panel,
    reply_panel,
    edit_panel,
    edit_media_caption,
    premium_button,
    premium_text,
    rich_showcase_panel,
    reply_notice,
)
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
from aoiwaifu import app, collection as character_collection, user_collection
from aoiwaifu.admin.blocklist import get_blocklisted_id_variants
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardMarkup, CallbackQuery
from html import escape
import logging

logger = logging.getLogger(__name__)


def _character_id_candidates(raw_id):
    """Match current string IDs plus legacy zero-padded/numeric catalog IDs."""
    value = str(raw_id or "").strip()
    candidates = [value]
    if value.isdigit():
        candidates.extend((value.zfill(2), int(value)))
    return list(dict.fromkeys(candidates))


@app.on_message(filters.command('check'))
async def check_character(client, message):
    lang = await get_effective_lang(message)
    args = message.command
    if len(args) < 2:
        await reply_notice(message, tr('Please provide a Character ID: `/check <character_id>`', lang))
        return
    character_id = args[1]
    id_candidates = _character_id_candidates(character_id)
    character = await character_collection.find_one({'id': {'$in': id_candidates}})
    if not character:
        await reply_notice(message, tr('Character not found.', lang))
        return
    stored_character_id = character.get('id', character_id)
    keyboard = InlineKeyboardMarkup([[
        premium_button(
            'Find collectors',
            emoji='USERS_GROUP',
            style='PRIMARY',
            callback_data=f'whohaveit_{stored_character_id}',
        )
    ]])
    text = character_info_card(
        character.get('name', 'Unknown'),
        character.get('anime', 'Unknown'),
        character.get('rarity', 'Unknown'),
        stored_character_id,
        heading='Character Info',
        heading_icon='🔍',
        footer="<p><i>Tap the button below to find collectors who own this character.</i></p>",
    )
    caption = premium_text(tr(text, lang))
    if character.get('vid_url'):
        await reply_video_panel(message,character['vid_url'], caption=caption, parse_mode=enums.ParseMode.HTML, reply_markup=keyboard)
    elif character.get('img_url'):
        await reply_photo_panel(message,character['img_url'], caption=caption, parse_mode=enums.ParseMode.HTML, reply_markup=keyboard)
    else:
        await reply_panel(message,caption, parse_mode=enums.ParseMode.HTML, reply_markup=keyboard)

@app.on_callback_query(filters.regex('^whohaveit_'))
async def who_have_it(client, callback_query):
    lang = await get_effective_lang(callback_query)
    character_id = callback_query.data[len('whohaveit_'):]
    id_candidates = _character_id_candidates(character_id)
    blocked_ids = await get_blocklisted_id_variants()
    users = await user_collection.find(
        {'characters.id': {'$in': id_candidates}, 'id': {'$nin': blocked_ids}}
    ).to_list(length=10)
    if not users:
        await callback_query.answer(tr('No one owns this character yet!', lang), show_alert=True)
        return
    owner_lines = []
    for i, user in enumerate(users, 1):
        user_name = escape(str(user.get('first_name', 'Collector')))
        count = sum(
            1 for char in user.get('characters', [])
            if isinstance(char, dict) and str(char.get('id')) == str(character_id)
        )
        owner_lines.append(f"{i}. <a href='tg://user?id={user['id']}'>{user_name}</a> · x{count}")
    owner_body = (
        "<blockquote>" + "\n".join(owner_lines) + "</blockquote>\n"
        "<p><i>Showing up to 10 collectors for this character.</i></p>"
    )
    owner_text = rich_showcase_panel('COLLECTOR OWNERS', owner_body, '🏆')
    caption = tr(owner_text, lang)
    # Inline media captions only support a small tag set (b/i/code/blockquote/
    # links/custom emoji) — the rich-message <h4>/<p> markup above would degrade
    # to plain text there, so the inline edit uses card-style markup instead.
    inline_caption = tr(
        "<b>🏆 COLLECTOR OWNERS</b>\n"
        "<blockquote>" + "\n".join(owner_lines) + "</blockquote>\n"
        "<i>Showing up to 10 collectors for this character.</i>",
        lang,
    )

    # Inline-result cards send a callback with `inline_message_id` and no
    # `message` — editing through the chat path is a silent no-op there, so
    # the card must be edited through the inline-message API instead.
    inline_message_id = getattr(callback_query, 'inline_message_id', None)
    edited = False
    if inline_message_id:
        try:
            edited = await client.edit_inline_caption(
                inline_message_id,
                caption=premium_text(inline_caption),
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as exc:
            logger.warning(f'edit_inline_caption failed for collectors card: {exc}')
        if not edited:
            try:
                edited = await client.edit_inline_text(
                    inline_message_id,
                    text=premium_text(inline_caption),
                    parse_mode=enums.ParseMode.HTML,
                    disable_web_page_preview=True,
                )
            except Exception as exc:
                logger.warning(f'edit_inline_text failed for collectors card: {exc}')
    else:
        # The message being edited is the photo/video card that /check just
        # sent — a media message: Telegram can only change its caption, and
        # only with native Telegram HTML. The rich/text edit lanes cannot
        # touch media and used to blank the caption outright, so the caption
        # edit goes first with the same compact markup the inline lane uses.
        msg = getattr(callback_query, 'message', None)
        if msg is not None:
            edited = await edit_media_caption(msg, inline_caption)
        if not edited:
            edited = await edit_panel(callback_query.message, caption)
        if not edited:
            # Rich-lane edit can fail for richly-sent cards; guarantee the
            # collector list still reaches the user as a fresh reply.
            try:
                await reply_panel(callback_query.message, caption)
            except Exception as exc:
                logger.warning(f'collectors reply fallback failed: {exc}')
                edited = False
            else:
                edited = True

    if edited:
        await callback_query.answer()
    else:
        await callback_query.answer(tr('Could not load collectors right now. Please try again.', lang), show_alert=True)

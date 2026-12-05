import logging
from aoiwaifu.unit.rich_ui import (
    reply_photo_panel,
    reply_video_panel,
    reply_panel,
    premium_button,
    premium_text,
    rich_card,
    edit_panel,
    edit_media_caption,
    reply_notice,
    character_info_card,
    send_media_panel,
    send_panel,
)
# ==============================================================================
# How to Use:
#   - Purpose: Manages character gifting (/gift) between users and records
#     temporary in-memory gift logs (non-Mongo) for the VIP Admin Panel.
#   - Components: gift command handler, confirm/cancel callback, auto_cancel_gift,
#     _announce_gift (private receiver DM with a 'Say thanks' button, delivered by
#     on_gift_thanks; nothing persisted). The public 'Gift delivered!' card is the
#     confirmation message edited in place — no separate card is posted to the chat.
#   - Roots / Routes:
#       * Command: /gift <character_id> (reply to recipient)
#       * Callbacks: confirm_gift, cancel_gift
#   - Usage: Loaded automatically by aoiwaifu/__main__.py.
# ==============================================================================

from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
import asyncio
import html
import time
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup
from pyrogram.enums import ParseMode
from aoiwaifu import user_collection, ZYRO
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.owner_alert import notify_owner_alert


logger = logging.getLogger(__name__)
pending_gifts = {}


async def auto_cancel_gift(sender_id, receiver_id):
    await asyncio.sleep(3600)
    if (sender_id, receiver_id) in pending_gifts and (not pending_gifts[sender_id, receiver_id]['processed']):
        pending_gifts.pop((sender_id, receiver_id), None)
        logger.info(f'Gift from {sender_id} to {receiver_id} auto-cancelled after 1 hour.')
@ZYRO.on_message(filters.command('gift'))
async def gift(client, message):
    lang = await get_effective_lang(message)
    sender_id = message.from_user.id
    if await is_user_blocklisted(sender_id):
        return await reply_notice(message, tr('🚫 Blocklisted users cannot send or receive character gifts.', lang))
    for _sender_id, _ in pending_gifts.keys():
        if _sender_id == sender_id:
            await reply_notice(message, tr('You already have a gift processing. Please confirm or cancel it before sending another gift.', lang), parse_mode=ParseMode.HTML)
            return
    if not message.reply_to_message:
        await reply_notice(message, tr("You need to reply to a user's message to gift a character!", lang), parse_mode=ParseMode.HTML)
        return
    receiver_user = message.reply_to_message.from_user
    receiver_id = receiver_user.id
    if getattr(receiver_user, 'is_bot', False):
        return await reply_notice(message, tr('❌ <b>Not Allowed!</b> You cannot gift characters to a bot account.', lang), parse_mode=ParseMode.HTML)
    if await is_user_blocklisted(receiver_id):
        return await reply_notice(message, tr('🚫 This user is blocklisted and cannot receive character gifts.', lang))
    receiver_username = message.reply_to_message.from_user.username
    receiver_first_name = message.reply_to_message.from_user.first_name
    if sender_id == receiver_id:
        await reply_notice(message, tr("You can't gift a character to yourself!", lang), parse_mode=ParseMode.HTML)
        return
    if len(message.command) != 2:
        await reply_notice(message, tr('You need to provide a character ID!', lang), parse_mode=ParseMode.HTML)
        return
    character_id = message.command[1]
    sender = await user_collection.find_one({'id': sender_id})
    if not sender:
        return await reply_notice(message, tr('⚠️ Your profile was not found. Use /waifu first, then try /gift again.', lang))
    sender_characters = sender.get('characters') or []
    if not isinstance(sender_characters, list):
        return await reply_notice(message, tr('⚠️ Your character collection data is invalid. Please contact support.', lang))
    character = next((char for char in sender_characters if isinstance(char, dict) and str(char.get('id')) == str(character_id)), None)
    if not character:
        await reply_notice(message, tr("You don't have this character in your collection!", lang), parse_mode=ParseMode.HTML)
        return
    pending_gifts[sender_id, receiver_id] = {
        'character': character,
        'sender_first_name': message.from_user.first_name or 'User',
        'receiver_username': receiver_username,
        'receiver_first_name': receiver_first_name,
        'processed': False,
    }
    keyboard = InlineKeyboardMarkup([[
        premium_button('Confirm gift', emoji='GIFT', style='SUCCESS', callback_data='confirm_gift'),
        premium_button('Cancel', emoji='CLOSE', style='DANGER', callback_data='cancel_gift'),
    ]])
    character_name = html.escape(str(character.get('name', 'Unknown')))
    recipient_name = html.escape(str(receiver_first_name or 'your friend'))
    caption = rich_card(
        'Gift preview',
        f"Send <b>{character_name}</b> to <b>{recipient_name}</b>?\n"
        "Confirm to transfer one copy from your collection. This request expires in one hour.",
        '🎁',
    )
    if character.get('vid_url'):
        await reply_video_panel(message,
            video=character['vid_url'],
            caption=premium_text(tr(caption, lang)),
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
    elif character.get('img_url'):
        await reply_photo_panel(message,
            photo=character['img_url'],
            caption=premium_text(tr(caption, lang)),
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
    else:
        await reply_panel(message,
            premium_text(tr(caption, lang)),
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
    _spawn_background(auto_cancel_gift(sender_id, receiver_id))


@ZYRO.on_callback_query(filters.create(lambda _, __, query: query.data in ['confirm_gift', 'cancel_gift']))
async def on_callback_query(client, callback_query):
    lang = await get_effective_lang(callback_query)
    sender_id = callback_query.from_user.id
    for (_sender_id, receiver_id), gift_item in pending_gifts.items():
        if _sender_id == sender_id:
            break
    else:
        await callback_query.answer(tr('This is not for you!', lang), show_alert=True)
        return
    if callback_query.data == 'confirm_gift':
        if gift_item['processed']:
            await callback_query.answer(tr('This gift has already been processed.', lang), show_alert=True)
            return
        # Claim synchronously — no awaits between the guard and the flag, so a
        # concurrent double tap bails out above instead of transferring twice.
        gift_item['processed'] = True
        try:
            receiver_user = await client.get_users(receiver_id)
        except Exception:
            receiver_user = None
        if receiver_user and getattr(receiver_user, 'is_bot', False):
            pending_gifts.pop((sender_id, receiver_id), None)
            await callback_query.answer(tr('❌ Not Allowed! Characters cannot be gifted to bot accounts.', lang), show_alert=True)
            return
        if await is_user_blocklisted(sender_id) or await is_user_blocklisted(receiver_id):
            pending_gifts.pop((sender_id, receiver_id), None)
            await callback_query.answer(tr('🚫 Gift cancelled: a participant is blocklisted.', lang), show_alert=True)
            return
        sender = await user_collection.find_one({'id': sender_id})
        receiver = await user_collection.find_one({'id': receiver_id})
        if not sender:
            await callback_query.answer(tr('❌ Your profile was not found. Gift cancelled.', lang), show_alert=True)
            pending_gifts.pop((sender_id, receiver_id), None)
            return
        sender_characters = sender.get('characters') or []
        sender_characters_before = list(sender_characters) if isinstance(sender_characters, list) else None
        if not isinstance(sender_characters, list):
            await callback_query.answer(tr('⚠️ Your character collection is invalid. Contact support.', lang), show_alert=True)
            pending_gifts.pop((sender_id, receiver_id), None)
            return
        gift_character = gift_item.get('character')
        if not isinstance(gift_character, dict) or not any((isinstance(char, dict) and str(char.get('id')) == str(gift_character.get('id')) for char in sender_characters)):
            await callback_query.answer(tr('❌ This character is no longer in your collection. Gift cancelled.', lang), show_alert=True)
            pending_gifts.pop((sender_id, receiver_id), None)
            return
        _removed_one = False
        _filtered_sender_chars = []
        for char in sender_characters:
            if not _removed_one and isinstance(char, dict) and (str(char.get('id')) == str(gift_character.get('id'))):
                _removed_one = True
                continue
            _filtered_sender_chars.append(char)
        sender_characters = _filtered_sender_chars
        await user_collection.update_one({'id': sender_id}, {'$set': {'characters': sender_characters}})
        try:
            if receiver:
                await user_collection.update_one({'id': receiver_id}, {'$push': {'characters': gift_character}})
            else:
                await user_collection.insert_one({'id': receiver_id, 'username': gift_item['receiver_username'], 'first_name': gift_item['receiver_first_name'], 'characters': [gift_item['character']]})
        except Exception as exc:
            logger.exception('Gift receiver credit failed (sender %s -> receiver %s); rolling back sender: %s', sender_id, receiver_id, exc)
            try:
                await user_collection.update_one({'id': sender_id}, {'$set': {'characters': sender_characters_before}})
            except Exception:
                logger.exception('Gift rollback failed; character %s may be missing for user %s', gift_character.get('id'), sender_id)
                await notify_owner_alert(
                    "gift-rollback-failed",
                    "Gift rollback FAILED — character may be missing",
                    f"sender={sender_id} receiver={receiver_id} character={gift_character.get('id') if isinstance(gift_character, dict) else gift_character}",
                )
            pending_gifts.pop((sender_id, receiver_id), None)
            await callback_query.answer(tr('⚠️ The gift could not be delivered — nothing was transferred.', lang), show_alert=True)
            return

        # Gift history is intentionally not persisted; this preserves the existing privacy policy.
        pending_gifts.pop((sender_id, receiver_id), None)
        await callback_query.answer(tr('Gift sent successfully!', lang))
        # Celebrate by EDITING the confirmation into the public 'Gift
        # delivered!' card — no separate card is posted to the chat.
        msg = getattr(callback_query, 'message', None)
        group_caption, _dm_caption, group_keyboard, _dm_keyboard = _gift_delivery_cards(
            gift_item, gift_character, sender_id, receiver_id
        )
        # Media card: only the caption can be edited — the rich/text lane
        # blanks the caption on media messages.
        if msg is not None and (getattr(msg, 'video', None) is not None or getattr(msg, 'photo', None) is not None):
            if not await edit_media_caption(msg, tr(group_caption, lang), reply_markup=group_keyboard):
                await edit_panel(callback_query.message, tr(group_caption, lang), reply_markup=group_keyboard)
        else:
            await edit_panel(callback_query.message, tr(group_caption, lang), reply_markup=group_keyboard)
        # ...and the receiver still gets their private delivery card.
        try:
            await _announce_gift(client, callback_query, gift_item, gift_character, receiver_id)
        except Exception:
            logger.warning('Gift receiver DM failed (gift was already transferred).', exc_info=True)
    else:
        pending_gifts.pop((sender_id, receiver_id), None)
        await callback_query.answer(tr('Gift cancelled.', lang))
        msg = getattr(callback_query, 'message', None)
        cancel_card = rich_card('Gift cancelled', 'No character was transferred.', '❌')
        if msg is not None and (getattr(msg, 'video', None) is not None or getattr(msg, 'photo', None) is not None):
            if not await edit_media_caption(msg, cancel_card, reply_markup=None):
                await edit_panel(callback_query.message, cancel_card, reply_markup=None)
        else:
            await edit_panel(callback_query.message, cancel_card, reply_markup=None)


_GIFT_FLAVOR_LINES = (
    'Generosity suits this chat.',
    'Someone just made a collector\'s day.',
    'The collection gods smile upon them.',
    'A rare act of kindness — literally.',
    'One wallet lighter, one friend brighter.',
    'The trading post will hear of this.',
)


def _gift_delivery_parts(gift_item, gift_character, sender_id, receiver_id):
    """Shared fragments for the public and private delivery cards."""
    name = str(gift_character.get('name') or 'Unknown')
    anime = str(gift_character.get('anime') or 'Unknown')
    rarity = str(gift_character.get('rarity') or '?')
    cid = str(gift_character.get('id') or '?')
    flavor = _GIFT_FLAVOR_LINES[sum(bytearray(cid.encode('utf-8'))) % len(_GIFT_FLAVOR_LINES)]
    sender_name = html.escape(str(gift_item.get('sender_first_name') or 'A collector'))
    receiver_name = html.escape(str(gift_item.get('receiver_first_name') or 'friend'))

    if sender_id is not None:
        from_line = f"🎁 <b>From</b> · <a href='tg://user?id={int(sender_id)}'>{sender_name}</a>"
    else:
        from_line = f"🎁 <b>From</b> · {sender_name}"
    to_line = f"💌 <b>To</b> · <a href='tg://user?id={int(receiver_id)}'>{receiver_name}</a>"
    return name, anime, rarity, cid, flavor, from_line, to_line


def _gift_delivery_cards(gift_item, gift_character, sender_id, receiver_id):
    """Build (public_caption, dm_caption, public_keyboard, dm_keyboard)."""
    name, anime, rarity, cid, flavor, from_line, to_line = _gift_delivery_parts(
        gift_item, gift_character, sender_id, receiver_id
    )
    public_caption = character_info_card(
        name, anime, rarity, cid,
        heading='Gift delivered!',
        heading_icon='🎁',
        extra_lines=[from_line, to_line],
        footer=f'<i>{flavor}</i>',
    )
    dm_caption = character_info_card(
        name, anime, rarity, cid,
        heading="A gift arrived!",
        heading_icon='🎁',
        extra_lines=[from_line],
        footer=f"<i>Open /waifu — <b>{html.escape(name)}</b> is yours now 💝</i>",
    )
    public_keyboard = InlineKeyboardMarkup([[
        premium_button('See collection', emoji='USERS_GROUP', style='PRIMARY',
                       switch_inline_query_current_chat=f'collection.{int(receiver_id)}'),
    ]])
    dm_buttons = [premium_button('My collection', emoji='USERS_GROUP', style='PRIMARY',
                                 switch_inline_query_current_chat=f'collection.{int(receiver_id)}')]
    if sender_id is not None:
        dm_buttons.append(
            premium_button('Say thanks', emoji='GIFT', style='SUCCESS',
                           callback_data=f'giftthanks:{int(sender_id)}:{cid}')
        )
    dm_keyboard = InlineKeyboardMarkup([dm_buttons])
    return public_caption, dm_caption, public_keyboard, dm_keyboard


async def _announce_gift(client, callback_query, gift_item, gift_character, receiver_id):
    """DM the receiver their private 'a gift arrived' card (best effort).

    The public card is no longer posted as a new message — the confirm edit
    turns the confirmation message into it. The receiver keeps a private copy
    so they learn about the gift without watching the group. A failed DM
    never fails (or rolls back) the transfer. Nothing is persisted
    (gift-history privacy policy unchanged). The flavor line is picked
    deterministically from the character id so the card always renders the
    same footer.
    """
    lang = await get_effective_lang(callback_query)
    sender = getattr(callback_query, 'from_user', None)
    sender_id = getattr(sender, 'id', None)
    receiver_id = int(receiver_id)

    _, dm_caption, _, dm_keyboard = _gift_delivery_cards(
        gift_item, gift_character, sender_id, receiver_id
    )
    vid_url = gift_character.get('vid_url')
    img_url = gift_character.get('img_url')
    try:
        if vid_url:
            await send_media_panel(client, chat_id=receiver_id, video=vid_url, caption=tr(dm_caption, lang), reply_markup=dm_keyboard)
        elif img_url:
            await send_media_panel(client, chat_id=receiver_id, photo=img_url, caption=tr(dm_caption, lang), reply_markup=dm_keyboard)
        else:
            await send_panel(client, receiver_id, tr(dm_caption, lang), reply_markup=dm_keyboard)
    except Exception:
        logger.info('Gift DM to %s failed (user may have DMs closed)', receiver_id)


# Best-effort anti-spam for the "Say thanks" button: one thanks per
# (tapper, giver, character) per 10 minutes, in-memory only.
_thanks_guard: dict[tuple, float] = {}
_THANKS_COOLDOWN = 600


@ZYRO.on_callback_query(filters.regex(r"^giftthanks:\d+:"))
async def on_gift_thanks(client, callback_query):
    lang = await get_effective_lang(callback_query)
    tapper = callback_query.from_user
    if tapper is None:
        return await callback_query.answer()
    try:
        parts = callback_query.data.split(":", 2)
        sender_id = int(parts[1])
        character_id = parts[2] if len(parts) > 2 else "?"
    except (ValueError, IndexError):
        return await callback_query.answer(tr('Malformed thanks button.', lang), show_alert=True)

    tapper_name = tapper.first_name or 'Someone'
    if tapper.id == sender_id:
        return await callback_query.answer(tr('That gift is from you 😄', lang), show_alert=True)

    now = time.monotonic()
    if len(_thanks_guard) > 4096:
        # Bounded cache: drop expired entries first, then the oldest.
        expired = [k for k, v in _thanks_guard.items() if now - v >= _THANKS_COOLDOWN]
        for k in expired:
            _thanks_guard.pop(k, None)
        if len(_thanks_guard) > 4096:
            _thanks_guard.pop(next(iter(_thanks_guard)), None)
    key = (tapper.id, sender_id, character_id)
    if now - _thanks_guard.get(key, 0) < _THANKS_COOLDOWN:
        return await callback_query.answer(tr('You already said thanks for this one 💝', lang), show_alert=True)
    _thanks_guard[key] = now

    # Best-effort character lookup — falls back to the raw id.
    char_name = f"#{character_id}"
    try:
        doc = await user_collection.find_one({'id': tapper.id}, {'characters': 1})
        characters = (doc or {}).get('characters') or []
        match = next(
            (c for c in characters
             if isinstance(c, dict) and str(c.get('id')) == str(character_id)),
            None,
        )
        if match:
            char_name = str(match.get('name') or char_name)
    except Exception:
        logger.info('Thanks-button character lookup failed for cid %s', character_id, exc_info=True)

    thanks_card = rich_card(
        'A thank-you note',
        f"💌 <b>{html.escape(tapper_name)}</b> says thanks for the gift of "
        f"<b>{html.escape(str(char_name))}</b>!",
        '💝',
    )
    try:
        await send_panel(client, sender_id, tr(thanks_card, lang))
    except Exception:
        logger.info('Could not deliver gift thanks to %s (DMs closed?)', sender_id)
        return await callback_query.answer(tr('Could not deliver — their DMs are closed.', lang), show_alert=True)
    await callback_query.answer(tr('Your thanks was delivered 💝', lang), show_alert=True)

# Strong references to fire-and-forget tasks — without this, the event loop
# may garbage-collect a task before it finishes (PEP 3156), which would
# silently drop the 1-hour auto-cancel of pending gifts.
_BACKGROUND_TASKS: set = set()


def _spawn_background(coro):
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task

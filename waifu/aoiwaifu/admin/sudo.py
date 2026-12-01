from aoiwaifu.unit.rich_ui import (
    reply_notice,
    premium_button,
)
# ==============================================================================
# How to Use:
#   - Purpose: Manages sudo users and their granular power flags
#     (add_character / delete_character / update_character / approve_request /
#     approve_inventory_request / VIP) stored in MongoDB's sudo_users collection.
#   - Components: add_sudo, remove_sudo, edit_sudo, toggle_power, sudo_list, noop_callback.
#   - Roots / Routes:
#       * Commands: /saddsudo, /sremovesudo, /seditsudo, /waifusudolist
#       * Callbacks: toggle_<uid>_<power>, close_keyboard
#       * DB Collection: db.sudo_users
#   - Usage: Loaded automatically by aoiwaifu/__main__.py.
# ==============================================================================

from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup, CallbackQuery
from aoiwaifu import OWNER_ID, SUDO
from aoiwaifu import app, db, require_power
import html
import logging
from aoiwaifu.unit.aoi_parse_fix import SudoUsersHybrid
from aoiwaifu.unit.sudo_mirror import mirror_to_music, unmirror_from_music

sudo_users = SudoUsersHybrid(db['sudo_users'], SUDO, OWNER_ID)
ALL_POWERS = ['add_character', 'delete_character', 'update_character', 'approve_request', 'approve_inventory_request', 'VIP']


@app.on_callback_query(filters.regex('^noop$'))
async def noop_callback(client, callback_query):
    """No-op for label-only buttons (the power-name column of the toggle keyboard)."""
    await callback_query.answer()


def _powers_keyboard(user_id: int, powers: dict):
    """Premium toggle keyboard for sudo power flags."""
    buttons = []
    for power in ALL_POWERS:
        enabled = bool(powers.get(power, False))
        toggle = premium_button(
            'Enabled' if enabled else 'Disabled',
            emoji='CHECK_CIRCLE' if enabled else 'CROSS_BADGE',
            style='SUCCESS' if enabled else 'DANGER',
            callback_data=f'toggle_{user_id}_{power}',
        )
        buttons.append([premium_button(power, emoji='KEY_ACCESS', style='PRIMARY', callback_data='noop'), toggle])
    buttons.append([premium_button('Close', emoji='CLOSE', style='DANGER', callback_data='close_keyboard')])
    return InlineKeyboardMarkup(buttons)


@app.on_message(filters.command('saddsudo') & filters.reply)
@require_power('VIP')
async def add_sudo(client, message):
    lang = await get_effective_lang(message)
    replied_user_id = message.reply_to_message.from_user.id
    existing_user = await sudo_users.find_one({'_id': replied_user_id})
    mirrored = await mirror_to_music(replied_user_id)
    music_note = 'music sudo granted' if mirrored else "music mirror unavailable — music sudo NOT granted"
    if existing_user:
        await reply_notice(
            message,
            tr(f'User <code>{replied_user_id}</code> is already a sudo. Mirror check: {music_note}.', lang),
        )
        return
    await sudo_users.update_one(
        {'_id': replied_user_id},
        {'$set': {'powers': {power: True for power in ALL_POWERS}}},
        upsert=True,
    )
    await reply_notice(
        message,
        tr(
            f"User <code>{replied_user_id}</code> has been added as a full staff sudo on the collector side "
            f"({music_note}). Reply with /seditsudo to narrow powers, or /sremovesudo to revoke.",
            lang,
        ),
    )


@app.on_message(filters.command('sremovesudo'))
@require_power('VIP')
async def remove_sudo(client, message):
    lang = await get_effective_lang(message)
    if message.reply_to_message:
        user_id = message.reply_to_message.from_user.id
    elif len(message.command) > 1 and message.command[1].isdigit():
        user_id = int(message.command[1])
    else:
        await reply_notice(message, tr('❌ Please reply to a user or provide a valid user ID.', lang))
        return
    existing_user = await sudo_users.find_one({'_id': user_id})
    mirrored = await unmirror_from_music(user_id)
    music_note = 'music sudo revoked' if mirrored else 'music mirror unavailable'
    if not existing_user:
        await reply_notice(
            message,
            tr(f'⚠️ User <code>{user_id}</code> is not a collector sudo. Mirror check: {music_note}.', lang),
        )
        return
    await sudo_users.delete_one({'_id': user_id})
    await reply_notice(
        message,
        tr(f"✅ User <a href='tg://user?id={user_id}'>{user_id}</a> has been removed from the collector and music sudo ({music_note}).", lang),
    )


@app.on_message(filters.command('seditsudo') & filters.reply)
@require_power('VIP')
async def edit_sudo(client, message):
    lang = await get_effective_lang(message)
    replied_user_id = message.reply_to_message.from_user.id
    user_data = await sudo_users.find_one({'_id': replied_user_id})
    if not user_data:
        await reply_notice(message, tr('This user is not a sudo.', lang))
        return
    powers = user_data.get('powers', {})
    keyboard = _powers_keyboard(replied_user_id, powers)
    await reply_notice(message, tr(f'Edit powers for <code>{replied_user_id}</code>:', lang), reply_markup=keyboard)


@app.on_callback_query(filters.regex('^toggle_(\\d+)_(\\w+)$'))
@require_power('VIP')
async def toggle_power(client, callback_query):
    lang = await get_effective_lang(callback_query)
    user_id = int(callback_query.matches[0].group(1))
    power = callback_query.matches[0].group(2)
    user_data = await sudo_users.find_one({'_id': user_id})
    if not user_data:
        await callback_query.answer(tr('User not found.', lang), show_alert=True)
        return
    current_status = user_data.get('powers', {}).get(power, False)
    new_status = not current_status
    await sudo_users.update_one({'_id': user_id}, {'$set': {f'powers.{power}': new_status}})

    await callback_query.answer(tr(f"Power '{power}' updated to {('Yes' if new_status else 'No')}.", lang), show_alert=True)
    user_data = await sudo_users.find_one({'_id': user_id})
    powers = user_data.get('powers', {})
    keyboard = _powers_keyboard(user_id, powers)
    await callback_query.message.edit_reply_markup(reply_markup=keyboard)


@app.on_callback_query(filters.regex('^close_keyboard$'))
@require_power('VIP')
async def close_keyboard(client, callback_query):
    lang = await get_effective_lang(callback_query)
    await callback_query.message.edit_reply_markup(reply_markup=None)
    await callback_query.answer(tr('Keyboard closed.', lang), show_alert=True)


@app.on_message(filters.command('waifusudolist'))
async def sudo_list(client, message):
    lang = await get_effective_lang(message)
    if message.from_user.id != OWNER_ID:
        await reply_notice(message, tr('You do not have permission to use this command.', lang))
        return
    try:
        users = await sudo_users.find().to_list(length=None)
    except Exception:
        logging.getLogger(__name__).exception("waifusudolist: database read failed")
        return await reply_notice(message, tr('⚠️ Could not load the sudo list right now — the database is unreachable. Please try again shortly.', lang))
    if not users:
        await reply_notice(message, tr('There are no sudo users.', lang))
        return
    sudo_list_text = '🛠 <b>Sudo Users List:</b>\n\n'
    for user in users:
        user_id = user.get('_id')
        granted = ', '.join(
            html.escape(power) for power in ALL_POWERS
            if (user.get('powers') or {}).get(power)
        )
        flags = f' — {granted or "no powers enabled"}'
        try:
            user_info = await client.get_users(user_id)
            name = html.escape(str(user_info.first_name or 'Unknown'))
            uname = getattr(user_info, 'username', None)
        except Exception:
            name = 'Unknown'
            uname = None
        if uname:
            link = f'<a href="https://t.me/{html.escape(str(uname), quote=True)}">{name}</a>'
        else:
            link = name
        sudo_list_text += f'➤ {link} (<code>{user_id}</code>){flags}\n'
    await reply_notice(message, tr(sudo_list_text, lang))

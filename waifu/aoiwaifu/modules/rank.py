from aoiwaifu.unit.rich_ui import (
    reply_photo_panel,
    reply_panel,
    edit_panel,
    premium_button,
    premium_text,
    rich_card,
    rich_table,
    sans_bold,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr_panel
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardMarkup
from pyrogram.errors import MessageNotModified
import asyncio
import html
from aoiwaifu import app as Client
from aoiwaifu import PHOTO_URL, WAIFU_LEADERBOARD_IMAGE, user_collection, top_global_groups_collection
from aoiwaifu.admin.blocklist import get_blocklisted_id_variants


def _medal(rank):
    return {1: '🥇', 2: '🥈', 3: '🥉'}.get(rank, f'<code>{rank:02}</code>')


def leaderboard_header(title, subtitle):
    return rich_card(sans_bold(str(title)), f"<i>{html.escape(str(subtitle))}</i>", "🏆") + "\n\n"


def leaderboard_buttons(active_button=None):
    specs = [
        ('top', 'Collectors', 'TOP_PODIUM'),
        ('top_group', 'Groups', 'USERS_GROUP'),
        ('mtop', 'Coins', 'COIN'),
        ('dollars', 'Stars', 'STAR'),
        ('amv', 'AMV', 'STAR'),
    ]
    buttons = [
        premium_button(
            f"✓ {label}" if active_button == key else label,
            emoji=icon,
            style='SUCCESS' if active_button == key else 'PRIMARY',
            callback_data=key,
        )
        for key, label, icon in specs
    ]
    return InlineKeyboardMarkup([buttons[:2], buttons[2:4], buttons[4:]])


async def resolve_user_display_name(client: Client, user_id: int, current_first_name: str = None, current_username: str = None) -> str:
    """Use names already stored in MongoDB; avoid slow Telegram API lookups."""
    if current_first_name and str(current_first_name).strip() and str(current_first_name).strip().lower() not in ('unknown', 'none'):
        return str(current_first_name).strip()
    return f'Player {user_id}' if user_id else 'Collector'


def _rank_table(rows, score_label='SCORE'):
    return rich_table(('RANK', 'COLLECTOR', score_label), rows)


def add_rank_line(rank, name, value, user_id=None, label=''):
    """Compatibility helper retained for callers/tests; prefer _rank_table."""
    medal = _medal(rank)
    safe_name = html.escape(str(name or 'Collector')[:24])
    safe_label = f' <i>{html.escape(str(label))}</i>' if label else ''
    return f'{medal} <b>{safe_name}</b> <b>{value}</b>{safe_label}\n'


def rank_row(rank, name, value, label='', you=False):
    safe_name = html.escape(str(name or 'Collector')[:20])
    name_cell = f'👉 <b>{safe_name} (you)</b>' if you else f'<b>{safe_name}</b>'
    safe_label = f' <i>{html.escape(str(label))}</i>' if label else ''
    return _medal(rank), name_cell, f'<b>{value}</b>{safe_label}'


async def _blocked_ids():
    try:
        return await get_blocklisted_id_variants()
    except Exception:
        return []


_CHAR_COUNT_PROJECT = {
    '$project': {
        '_id': 0,
        'id': 1,
        'first_name': 1,
        'username': 1,
        'char_count': {'$size': {'$ifNull': ['$characters', []]}},
    }
}


async def _top_collectors(blocked):
    return await user_collection.aggregate([
        {'$match': {'id': {'$nin': blocked}}},
        _CHAR_COUNT_PROJECT,
        {'$sort': {'char_count': -1, 'id': 1}},
        {'$limit': 10},
    ]).to_list(length=10)


async def _personal_standing(user_id, blocked):
    """(cards, global position, total ranked collectors) for one user."""
    try:
        me = await user_collection.aggregate([
            {'$match': {'id': int(user_id)}},
            {'$project': {'_id': 0, 'char_count': {'$size': {'$ifNull': ['$characters', []]}}}},
        ]).to_list(length=1)
        my_count = int(me[0]['char_count']) if me else 0
        ahead = await user_collection.aggregate([
            {'$match': {'id': {'$nin': blocked}}},
            _CHAR_COUNT_PROJECT,
            {'$match': {'char_count': {'$gt': my_count}}},
            {'$count': 'n'},
        ]).to_list(length=1)
        position = (int(ahead[0]['n']) if ahead else 0) + 1
        total = await user_collection.count_documents({'id': {'$nin': blocked}})
        return my_count, position, int(total or 0)
    except Exception:
        return None


def _personal_line(standing):
    if not standing:
        return ''
    count, position, total = standing
    if position <= 10:
        return f'\n🎉 <b>You are in the top 10</b> — <code>{count:,}</code> cards to your name.\n'
    return f'\n🎯 <b>Your rank:</b> <code>#{position:,}</code> of <code>{total:,}</code> · <code>{count:,}</code> cards\n'


async def _collector_caption(client, highlight_id=None):
    blocked = await _blocked_ids()
    data = await _top_collectors(blocked)
    caption = leaderboard_header('GLOBAL COLLECTOR RANK', 'The top 10 Fiona collectors')
    if not data:
        caption += '🌸 <i>No collectors yet. Be the first to claim the crown!</i>\n'
    else:
        names = await asyncio.gather(*[
            resolve_user_display_name(client, u.get('id'), u.get('first_name'), u.get('username'))
            for u in data
        ])
        rows = [
            rank_row(
                i,
                name,
                f"{int(user.get('char_count', 0) or 0):,}",
                you=(highlight_id is not None and int(user.get('id') or 0) == int(highlight_id)),
            )
            for i, (user, name) in enumerate(zip(data, names, strict=False), start=1)
        ]
        caption += _rank_table(rows, 'CARDS') + '\n'
        if highlight_id is not None:
            caption += _personal_line(await _personal_standing(highlight_id, blocked))
    caption += '\n<i>Every character counts. Keep collecting and climb the leaderboard! ✨</i>'
    return caption


@Client.on_message(filters.command(['rank', 'top']))
async def rank(client, message):
    lang = await get_effective_lang(message)

    # Send the visual response immediately; update this same message after DB work.
    loading_caption = premium_text(leaderboard_header('GLOBAL COLLECTOR RANK', 'Syncing the leaderboard…') + '⏳ <b>Loading rankings...</b>\n\n<i>Fetching the top collectors. Please wait.</i>')
    photo = WAIFU_LEADERBOARD_IMAGE if WAIFU_LEADERBOARD_IMAGE else (PHOTO_URL[0] if PHOTO_URL else None)
    if photo:
        progress = await reply_photo_panel(message,
            photo=photo,
            caption=loading_caption,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=leaderboard_buttons('top'),
        )
    else:
        progress = await reply_panel(message,
            loading_caption,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=leaderboard_buttons('top'),
        )

    try:
        highlight = message.from_user.id if message.from_user else None
        caption = await _collector_caption(client, highlight_id=highlight)
        await edit_panel(progress, tr_panel(caption, lang), reply_markup=leaderboard_buttons('top'))
    except Exception:
        await edit_panel(
            progress,
            tr_panel(leaderboard_header('LEADERBOARD UNAVAILABLE', 'We could not load the rankings right now.') +
                     '⚠️ <i>Please try /rank again in a moment.</i>', lang),
            reply_markup=leaderboard_buttons('top'),
        )


async def update_caption(callback_query, caption, active_button):
    try:
        await edit_panel(
            callback_query.message,
            tr_panel(caption, await get_effective_lang(callback_query)),
            reply_markup=leaderboard_buttons(active_button),
        )
    except MessageNotModified:
        pass
    finally:
        await callback_query.answer()


@Client.on_callback_query(filters.regex('^top$'))
async def top_callback(client, callback_query):
    highlight = callback_query.from_user.id if callback_query.from_user else None
    caption = await _collector_caption(client, highlight_id=highlight)
    await update_caption(callback_query, caption, 'top')


@Client.on_callback_query(filters.regex('^top_group$'))
async def top_group_callback(client, callback_query):
    cursor = top_global_groups_collection.aggregate([{'$project': {'group_name': 1, 'count': 1}}, {'$sort': {'count': -1}}, {'$limit': 10}])
    leaderboard_data = await cursor.to_list(length=10)
    caption = leaderboard_header('GROUP LEADERBOARD', 'Communities collecting together')
    if not leaderboard_data:
        caption += '🌸 <i>No group rankings available yet.</i>\n'
    else:
        rows = [rank_row(i, group.get('group_name'), f"{int(group.get('count', 0) or 0):,}") for i, group in enumerate(leaderboard_data, start=1)]
        caption += _rank_table(rows, 'CATCHES')
    caption += '\n<i>Invite your friends and grow your collection together 💫</i>'
    await update_caption(callback_query, caption, 'top_group')


@Client.on_callback_query(filters.regex('^mtop$'))
async def mtop_callback(client, callback_query):
    blocked_ids = await _blocked_ids()
    top_users = await user_collection.find({'id': {'$nin': blocked_ids}}).sort('balance', -1).limit(10).to_list(length=10)
    caption = leaderboard_header('COIN CHAMPIONS', 'The richest collectors')
    if not top_users:
        caption += '🌸 <i>No coin rankings available yet.</i>\n'
    else:
        resolved_names = await asyncio.gather(*[resolve_user_display_name(client, u.get('id'), u.get('first_name'), u.get('username')) for u in top_users])
        highlight = callback_query.from_user.id if callback_query.from_user else None
        rows = [rank_row(rank, name, f"💰 {int(user.get('balance', 0) or 0):,}", you=(highlight is not None and int(user.get('id') or 0) == int(highlight))) for rank, (user, name) in enumerate(zip(top_users, resolved_names, strict=False), start=1)]
        caption += _rank_table(rows, 'COINS')
    caption += '\n<i>Keep playing to stack up more coins 💸</i>'
    await update_caption(callback_query, caption, 'mtop')


@Client.on_callback_query(filters.regex('^tokens$'))
async def tokens_callback_legacy(client, callback_query):
    """Old 'Tokens' button from pre-rename panels — forward to the Stars tab."""
    await dollars_callback(client, callback_query)


@Client.on_callback_query(filters.regex('^dollars$'))
async def dollars_callback(client, callback_query):
    blocked_ids = await _blocked_ids()
    top_users = await user_collection.find({'id': {'$nin': blocked_ids}}).sort('tokens', -1).limit(10).to_list(length=10)
    caption = leaderboard_header('STAR LEADERBOARD', 'Top holders of Fiona stars')
    highlight = callback_query.from_user.id if callback_query.from_user else None
    if not top_users:
        caption += '🌸 <i>No star rankings available yet.</i>\n'
    else:
        resolved_names = await asyncio.gather(*[resolve_user_display_name(client, u.get('id'), u.get('first_name'), u.get('username')) for u in top_users])
        rows = [rank_row(rank, name, f"⭐ {int(user.get('tokens', 0) or 0):,}", you=(highlight is not None and int(user.get('id') or 0) == int(highlight))) for rank, (user, name) in enumerate(zip(top_users, resolved_names, strict=False), start=1)]
        caption += _rank_table(rows, 'STARS')
    caption += '\n<i>Your star balance is stored safely in your wallet 💎</i>'
    await update_caption(callback_query, caption, 'dollars')


@Client.on_callback_query(filters.regex('^amv$'))
async def amv_callback(client, callback_query):
    blocked_ids = await _blocked_ids()
    cursor = user_collection.aggregate([{'$project': {'_id': 0, 'id': 1, 'first_name': 1, 'username': 1, 'amv_count': {'$size': {'$filter': {'input': {'$ifNull': ['$characters', []]}, 'as': 'character', 'cond': {'$eq': ['$$character.rarity', '🎥 AMV Edition']}}}}}}, {'$match': {'amv_count': {'$gt': 0}, 'id': {'$nin': blocked_ids}}}, {'$sort': {'amv_count': -1, 'id': 1}}, {'$limit': 10}])
    leaderboard_data = await cursor.to_list(length=10)
    caption = leaderboard_header('AMV COLLECTION', 'Top collectors of AMV Edition characters 🎥')
    highlight = callback_query.from_user.id if callback_query.from_user else None
    if not leaderboard_data:
        caption += '🌸 <i>No AMV Edition characters collected yet. Be the first!</i>\n'
    else:
        resolved_names = await asyncio.gather(*[resolve_user_display_name(client, u.get('id'), u.get('first_name'), u.get('username')) for u in leaderboard_data])
        rows = [rank_row(rank, name, f"{int(user.get('amv_count', 0) or 0):,}", 'AMV', you=(highlight is not None and int(user.get('id') or 0) == int(highlight))) for rank, (user, name) in enumerate(zip(leaderboard_data, resolved_names, strict=False), start=1)]
        caption += _rank_table(rows, 'AMV')
    caption += '\n<i>Collect more AMV Edition characters to reach the top! ✨</i>'
    await update_caption(callback_query, caption, 'amv')

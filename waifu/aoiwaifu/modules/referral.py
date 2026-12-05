from aoiwaifu.unit.rich_ui import (
    send_panel,
    reply_panel,
    edit_panel,
    premium_button,
    premium_text,
    rich_card,
    reply_notice,
)
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
import html
import re
import time
import urllib.parse
from datetime import datetime
from pyrogram import Client, filters, enums
from pyrogram.types import InlineKeyboardMarkup, CallbackQuery
from pyrogram.errors import MessageNotModified
import logging
from aoiwaifu import app, user_collection, db, GLOG
from aoiwaifu.unit.economy import apply_wallet_delta
logger = logging.getLogger(__name__)
referrals_collection = db['referrals']
REFERRAL_DOLLARS = 25
REFERRAL_COINS = 1000
_referral_index_ready = False

async def _ensure_referral_indexes() -> None:
    """Best-effort unique index on referred_id (partial: numbers only).

    Makes the $setOnInsert claim in process_referral race-proof for new
    referrals; legacy docs keep NULLs out of the index via the partial filter.
    """
    global _referral_index_ready
    if _referral_index_ready:
        return
    try:
        await referrals_collection.create_index(
            'referred_id',
            unique=True,
            partialFilterExpression={'referred_id': {'$type': 'number'}},
        )
        _referral_index_ready = True
    except Exception as exc:
        logger.warning('Referral index setup skipped: %s', exc)


async def _settle_referral_reward(referral: dict) -> bool:
    """Idempotently apply the durable reward linked to a referral claim."""
    referred_id = int(referral.get("referred_id") or 0)
    referrer_id = int(referral.get("referrer_id") or 0)
    if referred_id <= 0 or referrer_id <= 0 or referred_id == referrer_id:
        return False
    history = {
        "user_id": referred_id,
        "name": str(referral.get("referred_name") or f"User {referred_id}"),
        "username": str(referral.get("referred_username") or ""),
        "date": str(referral.get("date_str") or ""),
    }
    result = await apply_wallet_delta(
        referrer_id,
        operation_id=f"referral:{referred_id}",
        coins=int(referral.get("coins") or REFERRAL_COINS),
        tokens=int(referral.get("dollars") or REFERRAL_DOLLARS),
        extra_inc={"referrals_count": 1},
        extra_add_to_set={"referral_history": history},
    )
    if not result.get("ok"):
        return False
    await referrals_collection.update_one(
        {"_id": referral["_id"], "reward_status": "pending"},
        {"$set": {"reward_status": "complete", "rewarded_at": datetime.utcnow()}},
    )
    return True


async def recover_pending_referral_rewards(limit: int = 500) -> dict[str, int]:
    """Finish reward claims interrupted before or during their durable wallet write."""
    limit = max(1, int(limit))
    cursor = referrals_collection.find({"reward_status": "pending"}).sort("created_at", 1).limit(limit)
    pending = await cursor.to_list(length=limit)
    completed = 0
    remaining = 0
    for referral in pending:
        try:
            if await _settle_referral_reward(referral):
                completed += 1
            else:
                remaining += 1
        except Exception as exc:
            remaining += 1
            logger.warning("Referral reward recovery remains pending (%s).", type(exc).__name__)
    return {"completed": completed, "pending": remaining}


async def _get_bot_username(client: Client) -> str:
    if getattr(client, 'me', None) and getattr(client.me, 'username', None):
        return client.me.username
    try:
        me = await client.get_me()
        if me and me.username:
            return me.username
    except Exception:
        pass
    return ''

async def build_referral_text(bot_username: str, user_id: int, referrals_count: int, lang: str='en') -> str:
    total_dollars = referrals_count * REFERRAL_DOLLARS
    total_coins = referrals_count * REFERRAL_COINS
    ref_link = f'https://t.me/{bot_username}?start=ref_{user_id}'
    cursor = referrals_collection.find({'referrer_id': user_id}).sort('created_at', -1).limit(5)
    recent_refs = await cursor.to_list(length=5)
    if recent_refs:
        history_lines = []
        for idx, r in enumerate(recent_refs, start=1):
            r_uid = r.get('referred_id', 0)
            r_name = html.escape(str(r.get('referred_name') or f'User {r_uid}')[:18])
            r_date = html.escape(str(r.get('date_str') or ''))
            date_part = f' <i>({r_date})</i>' if r_date else ''
            history_lines.append(f'  {idx}. <a href="tg://user?id={r_uid}"><b>{r_name}</b></a>{date_part}')
        history_block = '\n'.join(history_lines)
    else:
        history_block = '  <i>No referrals yet — share your link below!</i>'
    text = t('refer_caption', lang, ref_dollars=REFERRAL_DOLLARS, ref_coins=REFERRAL_COINS, referrals_count=referrals_count, total_dollars=total_dollars, total_coins=total_coins, history_block=history_block, ref_link=ref_link)
    return text

def build_referral_keyboard(bot_username: str, user_id: int) -> InlineKeyboardMarkup:
    ref_link = f'https://t.me/{bot_username}?start=ref_{user_id}'
    share_msg = 'Join Nyxa and claim free rewards! 🎁 Play games and collect anime waifus!'
    encoded_url = urllib.parse.quote(ref_link, safe='')
    encoded_text = urllib.parse.quote(share_msg, safe='')
    share_url = f'https://t.me/share/url?url={encoded_url}&text={encoded_text}'
    return InlineKeyboardMarkup([[
        premium_button('Share', emoji='SHARE', style='SUCCESS', url=share_url),
        premium_button('History', emoji='DOCUMENT_RULES', style='PRIMARY', callback_data=f'refer_list:{user_id}'),
        premium_button('Refresh', emoji='REFRESH', style='PRIMARY', callback_data=f'refer_refresh:{user_id}'),
    ]])

@app.on_message(filters.command(['refer', 'referral']))
async def refer_command(client: Client, message):
    user_id = message.from_user.id
    user_doc = await user_collection.find_one({'id': user_id})
    referrals_count = int(user_doc.get('referrals_count') or 0) if user_doc else 0
    bot_username = await _get_bot_username(client)
    if not bot_username:
        return await reply_notice(message, 'Referral links are unavailable until the bot username is configured.')
    lang = await get_effective_lang(message, user_id=user_id)
    caption = await build_referral_text(bot_username, user_id, referrals_count, lang=lang)
    keyboard = build_referral_keyboard(bot_username, user_id)
    await reply_panel(message,text=premium_text(tr(caption, lang)), reply_markup=keyboard, parse_mode=enums.ParseMode.HTML)

@app.on_callback_query(filters.regex('^refer_refresh:(\\d+)$'))
async def refer_refresh_callback(client: Client, callback_query: CallbackQuery):
    target_user_id = int(callback_query.matches[0].group(1))
    if getattr(callback_query.from_user, 'id', None) != target_user_id:
        await callback_query.answer('This referral card belongs to someone else.', show_alert=True)
        return
    user_doc = await user_collection.find_one({'id': target_user_id})
    referrals_count = int(user_doc.get('referrals_count') or 0) if user_doc else 0
    bot_username = await _get_bot_username(client)
    if not bot_username:
        return await callback_query.answer('Referral links are unavailable until the bot username is configured.', show_alert=True)
    lang = await get_effective_lang(callback_query, user_id=target_user_id)
    caption = await build_referral_text(bot_username, target_user_id, referrals_count, lang=lang)
    keyboard = build_referral_keyboard(bot_username, target_user_id)
    try:
        await edit_panel(callback_query.message, premium_text(tr(caption, lang)), reply_markup=keyboard)
    except MessageNotModified:
        pass
    finally:
        await callback_query.answer(tr('🔄 Referral stats refreshed!', lang))

@app.on_callback_query(filters.regex('^refer_list:(\\d+)$'))
async def refer_list_callback(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    target_user_id = int(callback_query.matches[0].group(1))
    if getattr(callback_query.from_user, 'id', None) != target_user_id:
        await callback_query.answer('This referral card belongs to someone else.', show_alert=True)
        return
    cursor = referrals_collection.find({'referrer_id': target_user_id}).sort('created_at', -1).limit(25)
    records = await cursor.to_list(length=25)
    bot_username = await _get_bot_username(client)
    ref_link = f'https://t.me/{bot_username}?start=ref_{target_user_id}'
    if not records:
        rec_text = "<i>You haven't referred anyone yet. Share your link to start earning!</i>"
    else:
        lines = []
        for idx, r in enumerate(records, start=1):
            r_uid = r.get('referred_id', 0)
            r_name = html.escape(str(r.get('referred_name') or f'User {r_uid}')[:20])
            r_uname = r.get('referred_username')
            uname_str = f' (@{html.escape(r_uname)})' if r_uname else ''
            r_date = html.escape(str(r.get('date_str') or ''))
            lines.append(
                f'{idx}. <a href=\"tg://user?id={r_uid}\"><b>{r_name}</b></a>{uname_str} — <code>{r_uid}</code>\n'
                f'📅 <i>{r_date}</i>  •  🎁 <code>+{REFERRAL_DOLLARS} ⭐ &amp; +{REFERRAL_COINS:,} coins</code>'
            )
        rec_text = "\n".join(lines)
    text = rich_card(
        'Referral history',
        f"👥 <b>Total invited:</b> {len(records)}\n\n{rec_text}\n\n🔗 <b>Invite link:</b> <code>{ref_link}</code>",
        '📋',
    )
    kb = InlineKeyboardMarkup([[
        premium_button('Back to referral card', emoji='BACK_ARROW', style='PRIMARY', callback_data=f'refer_refresh:{target_user_id}')
    ]])
    try:
        await edit_panel(callback_query.message, premium_text(tr(text, lang)), reply_markup=kb)
    except MessageNotModified:
        pass
    finally:
        await callback_query.answer()

async def process_referral(client: Client, new_user, ref_arg: str, is_new_start: bool=True):
    """
    Process referral reward when a user starts the bot via:
    /start ref_<user_id>, /start ref=<user_id>, /start start=ref=<user_id>, or /start <user_id>.
    Gives referrer 25 Nyxa stars and 1,000 coins and records full history.
    """
    if not ref_arg or not new_user:
        return
    clean_arg = ref_arg.strip()
    if clean_arg.startswith(('g_', 'game_', 'du_')):
        return
    m = re.search('(?:ref[_=-]?|r[_=-]?)?(\\d{5,15})', clean_arg, re.IGNORECASE)
    if not m:
        return
    referrer_id = int(m.group(1))
    new_user_id = new_user.id
    if not referrer_id or referrer_id == new_user_id:
        return
    existing_user = await user_collection.find_one({'id': new_user_id})
    if existing_user and existing_user.get('referred_by'):
        return
    if not is_new_start and existing_user:
        if len(existing_user.get('characters', [])) > 0 or existing_user.get('balance', 0) > 100:
            return
    await _ensure_referral_indexes()
    referrer_doc = await user_collection.find_one({'id': referrer_id})
    referrer_name = (referrer_doc.get('first_name') if referrer_doc else None) or ''
    if not referrer_name:
        try:
            tg_ref = await client.get_users(referrer_id)
            if tg_ref:
                referrer_name = tg_ref.first_name or tg_ref.username or f'User {referrer_id}'
        except Exception:
            referrer_name = f'User {referrer_id}'
    now = time.time()
    date_str = datetime.utcnow().strftime('%d %b %Y, %H:%M UTC')
    new_user_name = str(new_user.first_name or 'User')
    new_user_uname = str(new_user.username or '')
    claim = await referrals_collection.update_one(
        {"referred_id": new_user_id},
        {
            "$setOnInsert": {
                "referrer_id": referrer_id,
                "referrer_name": referrer_name,
                "referred_id": new_user_id,
                "referred_name": new_user_name,
                "referred_username": new_user_uname,
                "dollars": REFERRAL_DOLLARS,
                "coins": REFERRAL_COINS,
                "created_at": now,
                "date_str": date_str,
                "reward_status": "pending",
            }
        },
        upsert=True,
    )
    referral = await referrals_collection.find_one({"referred_id": new_user_id})
    if not referral:
        logger.warning("Referral %s was claimed but could not be read back.", new_user_id)
        return
    if getattr(claim, "upserted_id", None) is None and referral.get("reward_status") != "pending":
        # Existing completed/legacy claim: never pay it again.
        return

    referrer_id = int(referral["referrer_id"])
    referrer_name = str(referral.get("referrer_name") or referrer_name)
    date_str = str(referral.get("date_str") or date_str)
    new_user_name = str(referral.get("referred_name") or new_user_name)
    new_user_uname = str(referral.get("referred_username") or new_user_uname)
    await user_collection.update_one(
        {"id": new_user_id},
        {"$set": {"referred_by": referrer_id, "referred_by_name": referrer_name, "referred_at": date_str}},
        upsert=True,
    )
    try:
        if not await _settle_referral_reward(referral):
            logger.warning("Referral %s reward remains pending recovery.", new_user_id)
            return
    except Exception:
        logger.exception("Referral %s recorded but its reward is still pending recovery", new_user_id)
        return
    updated_ref_doc = await user_collection.find_one({'id': referrer_id})
    new_count = int(updated_ref_doc.get('referrals_count', 1)) if updated_ref_doc else 1
    safe_new_name = html.escape(new_user_name)
    safe_ref_name = html.escape(referrer_name)
    notify_referrer_text = premium_text(rich_card(
        "New referral joined",
        f'👤 <b>Invited user:</b> <a href="tg://user?id={new_user_id}"><b>{safe_new_name}</b></a> (<code>{new_user_id}</code>)\n'
        f'📅 <b>Date:</b> <code>{date_str}</code>\n\n'
        f'🎁 <b>Your referral bonus:</b>\n• ⭐ <b>+{REFERRAL_DOLLARS} Nyxa Stars</b>\n'
        f'• 💰 <b>+{REFERRAL_COINS:,} Coins</b>\n\n'
        f'👥 <b>Total friends referred:</b> <code>{new_count} Users</code>',
        "🎉",
    ))
    try:
        await send_panel(client,chat_id=referrer_id, text=notify_referrer_text, parse_mode=enums.ParseMode.HTML)
    except Exception:
        pass
    notify_new_user_text = premium_text(rich_card(
        "Referral connected",
        f'You joined Nyxa via <a href="tg://user?id={referrer_id}"><b>{safe_ref_name}</b></a>\'s referral link!',
        "🎁",
    ))
    try:
        await send_panel(client,chat_id=new_user_id, text=notify_new_user_text, parse_mode=enums.ParseMode.HTML)
    except Exception:
        pass
    log_text = f'🔗 <b>#NEW_REFERRAL_LOG</b>\n\n• 👤 <b>Referrer:</b> <a href="tg://user?id={referrer_id}"><b>{safe_ref_name}</b></a> (<code>{referrer_id}</code>)\n• 🆕 <b>Referred User:</b> <a href="tg://user?id={new_user_id}"><b>{safe_new_name}</b></a> (<code>{new_user_id}</code>)\n• 🎁 <b>Reward Given:</b> <code>+{REFERRAL_DOLLARS} ⭐ &amp; +{REFERRAL_COINS:,} coins</code>\n• 📊 <b>Referrer Total Invites:</b> <code>{new_count}</code>'
    try:
        await send_panel(client,chat_id=GLOG, text=log_text, parse_mode=enums.ParseMode.HTML)
    except Exception:
        pass

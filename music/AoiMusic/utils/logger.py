import html
import logging

#
# Logger play-log — classic tree card, sent as photo (thumbnail) + caption.

from pyrogram.enums import ParseMode

from config import LOG, LOGGER_ID, OWNER_ID as MUSIC_OWNER_IDS
from AoiMusic import app
from AoiMusic.utils.database import is_on_off

log = logging.getLogger(__name__)


def _or_dash(value):
    value = str(value or "").strip()
    return value if value else "—"


async def play_logs(message, streamtype, thumbnail=None):
    if not await is_on_off(LOG):
        return
    destinations = [LOGGER_ID] if LOGGER_ID else []
    try:
        from aoiwaifu import OWNER_ID as WAIFU_OWNER_ID
        from aoiwaifu.unit.event_logger import configured_owner_ids

        destinations.extend(configured_owner_ids(WAIFU_OWNER_ID, MUSIC_OWNER_IDS))
    except Exception as exc:
        log.warning("Could not resolve owner play-log destinations (%s).", type(exc).__name__)
    destinations = list(dict.fromkeys(target for target in destinations if target))
    if message.chat.id in destinations:
        return
    if not destinations:
        log.warning("Play logging is enabled but no LOGGER_ID or OWNER_ID is configured.")
        return

    user = message.from_user
    try:
        query = message.text.split(None, 1)[1]
    except Exception:
        query = message.text or "N/A"
    query = _or_dash(query)[:120]

    if message.chat.username:
        username = f"@{message.chat.username}"
        chat_link = f"https://t.me/{message.chat.username}"
        chat_name = (
            f'<a href="{chat_link}">'
            f"{html.escape(str(message.chat.title or 'Unknown'))}</a>"
        )
    else:
        username = "—"
        chat_name = html.escape(str(message.chat.title or "Private Group"))

    bot_name = html.escape(str(getattr(app, "name", None) or "AoiMusic"))

    user_name = html.escape(str(getattr(user, "first_name", None) or "User"))
    try:
        user_id = int(getattr(user, "id", 0) or 0)
    except (TypeError, ValueError):
        user_id = 0
    user_html_mention = (
        f'<a href="tg://user?id={user_id}">{user_name}</a>' if user_id else user_name
    )

    text = (
        f"🎵 <b>{bot_name} play log</b>\n\n"
        "🏰 <b>Chat info</b>\n"
        f"• Chat: {chat_name}\n"
        f"• Chat ID: <code>{_or_dash(message.chat.id)}</code>\n"
        f"• Username: {html.escape(str(username))}\n\n"
        "👤 <b>Requested by</b>\n"
        f"• Name: {user_html_mention}\n"
        f"• User ID: <code>{_or_dash(getattr(user, 'id', None))}</code>\n"
        f"• Username: {html.escape('@' + str(getattr(user, 'username', None))) if getattr(user, 'username', None) else '—'}\n\n"
        "🎶 <b>Track details</b>\n"
        f"• Query: {html.escape(str(query))}\n"
        f"• Stream: {html.escape(str(streamtype))}\n\n"
        "⚡ Mode: Direct stream · Premium UI"
    )

    for destination in destinations:
        photo_sent = False
        if thumbnail and str(thumbnail).startswith(("http://", "https://")):
            try:
                await app.send_photo(
                    chat_id=destination,
                    photo=str(thumbnail),
                    caption=text,
                    parse_mode=ParseMode.HTML,
                )
                photo_sent = True
            except Exception as exc:
                log.warning(
                    "Could not send play-log photo to %r (%s); falling back to text.",
                    destination,
                    type(exc).__name__,
                )
        if photo_sent:
            continue
        try:
            await app.send_message(
                chat_id=destination,
                text=text,
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            log.warning("Could not send play log to %r (%s).", destination, type(exc).__name__)

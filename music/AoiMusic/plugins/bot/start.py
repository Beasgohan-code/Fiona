import logging

#
# Start module — rich-message cards (Bot API 10.3) + AoiMusic branding.
#

import asyncio
import html
import time

from py_yt import VideosSearch
from pyrogram import filters
from pyrogram.enums import ChatType
from pyrogram.types import Message

import config
from config import BANNED_USERS, START_IMG_URL
from config.config import OWNER_ID
from strings import command, get_string
from AoiMusic import LOGGER, Platform, app
from AoiMusic.misc import SUDOERS, _boot_
from AoiMusic.plugins.bot.help import build_help_view
from AoiMusic.plugins.play.playlist import del_plist_msg
from AoiMusic.plugins.sudo.sudoers import sudoers_list
from AoiMusic.utils.database import (
    add_served_chat,
    add_served_user,
    blacklisted_chats,
    get_assistant,
    get_lang,
    get_userss,
    is_on_off,
    is_served_private_chat,
)
from AoiMusic.utils.decorators.language import LanguageStart
from AoiMusic.utils.formatters import get_readable_time
from AoiMusic.utils.functions import MARKDOWN, WELCOMEHELP
from AoiMusic.utils.inline import private_panel, start_pannel
from AoiMusic.utils.rich_msg import (
    edit_any,
    edit_rich,
    pemoji,
    rich_button,
    rich_button_row,
    rich_url_button,
    rich_esc,
    rich_heading,
    rich_img,
    rich_user_link,
    send_note,
    send_rich,
)


logger = logging.getLogger(__name__)
try:
    loop = asyncio.get_running_loop()
except RuntimeError:
    # Imported outside a running loop (sync import, tests, tooling): the plugin
    # must still register its handlers instead of vanishing silently.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)


async def _is_log_on() -> bool:
    """Log toggles must never gate /start itself — fail closed (no log) on DB errors."""
    try:
        return bool(await is_on_off(config.LOG))
    except Exception:
        return False

def _logger_user(user) -> str:
    """Identity block for logger messages: name, username, id.

    Rich-message notes cannot render <a href="tg://user…"> mentions (the tag
    shows up as raw text), so the name links to the t.me profile when a
    username exists and stays plain text otherwise. The username is the
    searchable identifier; printing only the first name was spoofable.
    """
    name = html.escape(str(user.first_name or "ᴜɴᴋɴᴏᴡɴ"))
    if user.username:
        _uname_str = html.escape(str(user.username or ""), quote=True)
        user_line = f'<a href="https://t.me/{_uname_str}">{name}</a>'
        uname_line = f"@{_uname_str}"
    else:
        user_line = name
        uname_line = "ɴᴏ ᴜꜱᴇʀɴᴀᴍᴇ"
    return (
        f"<p>{pemoji('👤')} ᴜꜱᴇʀ: {user_line}</p>"
        f"<p>{pemoji('🔗')} ᴜꜱᴇʀɴᴀᴍᴇ: {uname_line}</p>"
        f"<p>{pemoji('🆔')} ɪᴅ: <code>{user.id}</code></p>"
    )


@app.on_message(command("START_COMMAND") & filters.private & ~BANNED_USERS)
@LanguageStart
async def start_comm(client, message: Message, _):
    chat_id = message.chat.id
    text = message.text or ""
    logger.info(
        "/start received: user=%s username=@%s chat=%s type=%s args=%r",
        getattr(message.from_user, "id", None),
        getattr(message.from_user, "username", None),
        chat_id,
        getattr(message.chat, "type", None),
        text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else "",
    )
    try:
        is_first_start = await add_served_user(message.from_user.id)
    except Exception as exc:
        logger.warning("add_served_user failed (%s); continuing with /start", exc)
        is_first_start = False
    if is_first_start:
        try:
            from aoiwaifu import GLOG
            from aoiwaifu.unit.event_logger import actor_details, send_event_logs

            destinations = [GLOG]
            if config.LOGGER_ID and await is_on_off(config.LOG):
                destinations.append(config.LOGGER_ID)
            await send_event_logs(
                client,
                destinations,
                "<b>🌱 New user started Nyxa</b>\n\n"
                + actor_details(message.from_user, label="User"),
                logger_name="Nyxa.UserEvents",
            )
        except Exception as exc:
            LOGGER("Nyxa.UserEvents").warning(
                "New-user event logging failed (%s).", type(exc).__name__
            )
    async def _loading():
        try:
            from aoiwaifu.unit.loading import loading_sequence
            await loading_sequence(message)
        except Exception:
            pass

    if len(message.text.split()) > 1:
        name = message.text.split(None, 1)[1]
        if name.casefold() == "secretary":
            try:
                from aoiwaifu.unit.plugin_manager import plugin_manager
                plugin = plugin_manager.modules.get("chatbot")
                if plugin is not None and plugin._secretary_private(message):
                    return await plugin._secretary_panel(message, client)
            except Exception as exc:
                logger.warning("Secretary deep link unavailable (%s)", type(exc).__name__)
            return await send_rich(chat_id, "<p>Secretary controls are unavailable. Ask the bot owner to enable the chatbot plugin.</p>")
        # Shared deep-link router: collection referrals and the home-card button
        # stay on Telegram's one canonical /start handler, then dispatch here.
        if name.lower() == "waifu" or name.lower().startswith(("ref_", "ref=", "r_")) or name.isdigit():
            from aoiwaifu.modules.start import start_private_command

            return await start_private_command(client, message)
        if name[0:4] == "help":
            return await send_rich(chat_id, await build_help_view(0, chat_id, _, close=True))
        if name[0:4] == "song":
            await send_rich(chat_id, f"<p>{rich_esc(_['song_2'])}</p>")
            return
        if name == "mkdwn_help":
            await send_rich(
                chat_id,
                rich_heading(f'{pemoji("🧾")} ᴛᴇxᴛ ꜰᴏʀᴍᴀᴛ ɴᴏᴛᴇꜱ', level=4)
                + f"<pre>{rich_esc(MARKDOWN)}</pre>",
            )
        if name == "greetings":
            await send_rich(
                chat_id,
                rich_heading(f'{pemoji("✨")} ᴇᴄᴏ-ᴡᴇʟᴄᴏᴍᴇ ᴠɪʙᴇꜱ', level=4)
                + f"<pre>{rich_esc(WELCOMEHELP)}</pre>",
            )
        if name[0:3] == "sta":
            mid = await send_rich(
                chat_id,
                rich_heading(f'{pemoji("⏳")} ᴄᴏʟʟᴇᴄᴛɪɴɢ ʏᴏᴜʀ ꜱᴛᴀᴛꜱ...', level=4),
            )
            stats = await get_userss(message.from_user.id)
            tot = len(stats)
            if not stats:
                await asyncio.sleep(1)
                return await edit_rich(chat_id, mid, f"<p>{rich_esc(_['ustats_1'])}</p>")

            def get_stats():
                msg = ""
                limit = 0
                results = {}
                for i in stats:
                    top_list = stats[i]["spot"]
                    results[str(i)] = top_list
                    list_arranged = dict(
                        sorted(
                            results.items(),
                            key=lambda item: item[1],
                            reverse=True,
                        )
                    )
                if not results:
                    return None
                tota = 0
                videoid = None
                for vidid, count in list_arranged.items():
                    tota += count
                    if limit == 10:
                        continue
                    if limit == 0:
                        videoid = vidid
                    limit += 1
                    details = stats.get(vidid)
                    title = (details["title"][:35]).title()
                    if vidid == "telegram":
                        msg += f"{pemoji('🔗')} ᴛᴇʟᴇɢʀᴀᴍ ꜰɪʟᴇꜱ  {count}x \n"
                    else:
                        msg += f"{pemoji('🔗')} {html.escape(str(title))}  {count}x \n"
                msg = rich_esc(_["ustats_2"].format(tot, tota, limit)) + msg
                return videoid, msg

            try:
                got = await loop.run_in_executor(None, get_stats)
            except Exception as e:
                logger.warning(e)
                return
            if got is None:
                return await edit_rich(chat_id, mid, f"<p>{rich_esc(_['ustats_1'])}</p>")
            videoid, msg = got
            thumbnail = await Platform.youtube.thumbnail(videoid, True)
            body = rich_img(thumbnail)
            body += f"<p>{msg}</p>"
            await edit_rich(chat_id, mid, body)
            return
        if name[0:3] == "sud":
            await sudoers_list(client=client, message=message, _=_)
            await asyncio.sleep(1)
            if await _is_log_on():
                return await send_rich(
                    config.LOGGER_ID,
                    f"<p>{pemoji('🧮')} <b>#Sudolist_Open</b></p>"
                    + _logger_user(message.from_user),
                )
            return
        if name[0:3] == "lyr":
            query = (str(name)).replace("lyrics_", "", 1)
            lyrical = config.lyrical
            lyrics = lyrical.get(query)
            if lyrics:
                await Platform.telegram.send_split_text(message, lyrics)
                return
            else:
                await send_rich(chat_id, "<p>Failed to get lyrics </p>")
                return
        if name[0:3] == "del":
            await del_plist_msg(client=client, message=message, _=_)
            await asyncio.sleep(1)
        if name[0:3] == "inf":
            mid = await send_rich(
                chat_id,
                rich_heading(f'{pemoji("⏳")} ᴄᴏʟʟᴇᴄᴛɪɴɢ ɪɴꜰᴏ...', level=4),
            )
            query = (str(name)).replace("info_", "", 1)
            query = f"https://www.youtube.com/watch?v={query}"
            results = VideosSearch(query, limit=1)
            try:
                search_result = (
                    await asyncio.wait_for(results.next(), 15)
                ).get("result") or []
            except asyncio.TimeoutError:
                search_result = []
            if not search_result:
                await edit_rich(
                    chat_id,
                    mid,
                    f"<p>{rich_esc('❌ ᴜɴᴀʙʟᴇ ᴛᴏ ꜰɪɴᴅ ᴛʜᴀᴛ ᴛʀᴀᴄᴋ ᴏɴ ʏᴏᴜᴛᴜʙᴇ.')}</p>",
                )
                return
            for result in search_result:
                title = result["title"]
                duration = result["duration"]
                views = result["viewCount"]["short"]
                thumbnail = result["thumbnails"][0]["url"].split("?")[0]
                channel = result["channel"]["name"]
                link = result["link"]
                published = result["publishedTime"]
            body = rich_img(thumbnail)
            body += (
                f"<p><b>{html.escape(str(title))}</b></p>"
                f"<p>{pemoji('⏳')} <b>ᴅᴜʀᴀᴛɪᴏɴ</b>: {html.escape(str(duration))} ᴍɪɴꜱ\n"
                f"{pemoji('👀')} <b>ᴠɪᴇᴡꜱ</b>: {html.escape(str(views))}\n"
                f"{pemoji('⏰')} <b>ᴘᴜʙʟɪꜱʜᴇᴅ</b>: {html.escape(str(published))}\n"
                f"{pemoji('🎥')} <b>ᴄʜᴀɴɴᴇʟ</b>: {html.escape(str(channel))}</p>"
            )
            body += rich_button_row(
                rich_url_button(f"{pemoji('👀')} ᴡᴀᴛᴄʜ ᴏɴ ʏᴏᴜᴛᴜʙᴇ", link, style="primary"),
                rich_button(f"{pemoji('❌')} ᴄʟᴏꜱᴇ", callback_data="close", style="danger"),
            )
            await edit_rich(chat_id, mid, body)
            await asyncio.sleep(1)
            if await _is_log_on():
                return await send_rich(
                    config.LOGGER_ID,
                    f"<p>{pemoji('🚀')} <b>#Track_Info</b> {html.escape(str(title))}</p>"
                    + _logger_user(message.from_user),
                )
    else:
        await _loading()
        try:
            await app.resolve_peer(OWNER_ID[0])
            OWNER = OWNER_ID[0]
        except Exception:
            OWNER = None
        out = private_panel(_, app.username, OWNER)
        body = rich_img(START_IMG_URL) if config.START_IMG_URL else ""
        body += _['start_1'].format(rich_esc(app.name))
        body += out
        await send_rich(chat_id, body)
        logger.info("/start: home panel sent to chat %s", chat_id)

        if await _is_log_on():
            return await send_rich(
                config.LOGGER_ID,
                f"<p>{pemoji('👋')} <b>#New_Start</b></p>"
                + _logger_user(message.from_user),
            )


@app.on_message(command("START_COMMAND") & filters.group & ~BANNED_USERS)
@LanguageStart
async def testbot(client, message: Message, _):
    try:
        from aoiwaifu.unit.loading import loading_sequence
        await loading_sequence(message)
    except Exception:
        pass
    uptime = int(time.time() - _boot_)
    chat_id = message.chat.id
    logger.info(
        "/start received in group: chat=%s user=%s",
        chat_id,
        getattr(message.from_user, "id", None),
    )
    await send_note(chat_id, _["start_7"].format(get_readable_time(uptime)))

    return await add_served_chat(message.chat.id)


@app.on_message(filters.new_chat_members, group=-1)
async def welcome(client, message: Message):
    chat_id = message.chat.id
    if config.PRIVATE_BOT_MODE == str(True):
        if not await is_served_private_chat(message.chat.id):
            await send_note(
                chat_id,
                "<b>ᴛʜɪꜱ ʙᴏᴛ'ꜱ ᴘʀɪᴠᴀᴛᴇ ᴍᴏᴅᴇ ʜᴀꜱ ʙᴇᴇɴ ᴇɴᴀʙʟᴇᴅ ᴏɴʟʏ ᴍʏ ᴏᴡɴᴇʀ ᴄᴀɴ ᴜꜱᴇ ᴛʜɪꜱ ɪꜰ ᴡᴀɴᴛ ᴛᴏ ᴜꜱᴇ ᴛʜɪꜱ ɪɴ ʏᴏᴜʀ ᴄʜᴀᴛ ꜱᴏ ꜱᴀʏ ᴛᴏ ᴍʏ ᴏᴡɴᴇʀ ᴛᴏ ᴀᴜᴛʜᴏʀɪᴢᴇ ʏᴏᴜʀ ᴄʜᴀᴛ.</b>"
            )
            return await app.leave_chat(message.chat.id)
    else:
        await add_served_chat(chat_id)
    for member in message.new_chat_members:
        try:
            language = await get_lang(message.chat.id)
            _ = get_string(language)
            if member.id == app.id:
                chat_type = message.chat.type
                if chat_type != ChatType.SUPERGROUP:
                    await send_note(chat_id, _["start_5"])
                    return await app.leave_chat(message.chat.id)
                if chat_id in await blacklisted_chats():
                    await send_note(
                        chat_id,
                        _["start_6"].format(
                            f"https://t.me/{app.username}?start=sudolist"
                        ),
                    )
                    return await app.leave_chat(chat_id)
                userbot = await get_assistant(message.chat.id)
                out = start_pannel(_)
                body = _['start_2'].format(rich_esc(app.name), rich_esc(userbot.username), userbot.id)
                body += out
                await send_rich(chat_id, body)
            if member.id in config.OWNER_ID:
                return await send_note(
                    chat_id,
                    _["start_3"].format(app.name, rich_user_link(member)),
                )
            if member.id in SUDOERS:
                return await send_note(
                    chat_id,
                    _["start_4"].format(app.name, rich_user_link(member)),
                )
            return
        except Exception:

            return

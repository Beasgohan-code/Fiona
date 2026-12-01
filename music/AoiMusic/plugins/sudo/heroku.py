
#
import html
import asyncio
import math
import os
import shutil
import socket
from datetime import datetime

import dotenv
try:
    import heroku3
except ImportError:
    heroku3 = None
import requests
import urllib3
os.environ.setdefault("GIT_PYTHON_REFRESH", "quiet")
try:
    from git import Repo
    from git.exc import GitCommandError, InvalidGitRepositoryError
except ImportError:
    Repo = None
    GitCommandError = Exception
    InvalidGitRepositoryError = Exception
from pyrogram import filters
from pyrogram.types import LinkPreviewOptions, Message
from pyrogram.enums import ChatType

import config
from config import BANNED_USERS
from strings import command
from AoiMusic import app
from AoiMusic.core.call import AoiCall
from AoiMusic.misc import HAPP, SUDOERS, XCB, db
from AoiMusic.utils.database import (
    get_active_chats,
    get_cmode,
    remove_active_chat,
    remove_active_video_chat,
)
from AoiMusic.utils.decorators import AdminActual, language
from AoiMusic.utils.pastebin import AoiBin
from AoiMusic.utils.rich_msg import send_note, send_rich
from AoiMusic.utils.rich_msg import reply_note, rich_esc, status_card

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def _restart_cmd() -> str:
    """Relaunch command: systemd unit when configured, else self re-exec.

    The re-exec (`kill -9 <pid> && python3 -m AoiMusic`) also survives on bare
    hosts — the spawned shell outlives the killed interpreter — but systemd
    owns the lifecycle cleanly, so SERVICE_NAME wins when set.
    """
    name = str(config.SERVICE_NAME or "").strip()
    if name and shutil.which("systemctl"):
        # The bot runs as the unprivileged unit user; -n fails fast instead of
        # hanging on a password prompt, and sudoers grants only these units.
        return f"sudo -n systemctl restart {name}"
    return f"kill -9 {os.getpid()} && python3 -m AoiMusic"


async def is_heroku():
    return "heroku" in socket.getfqdn()


async def paste_neko(code: str):
    return await AoiBin(code)


@app.on_message(command("GETLOG_COMMAND") & SUDOERS)
@language
async def log_(client, message, _):
    async def _get_log():
        log = open(config.LOG_FILE_NAME)
        lines = log.readlines()
        log.close()
        data = ""
        try:
            NUMB = int(message.text.split(None, 1)[1])
        except Exception:
            NUMB = 100
        for x in lines[-NUMB:]:
            data += x
        link = await AoiBin(data)
        return link

    try:
        if await is_heroku():
            if HAPP is None:
                if os.path.exists(config.LOG_FILE_NAME):
                    return await reply_note(message, await _get_log())
                return await reply_note(message, _["heroku_1"])
            data = HAPP.get_log()
            link = await AoiBin(data)
            return await reply_note(message, link)
        else:
            if os.path.exists(config.LOG_FILE_NAME):
                link = await _get_log()
                return await reply_note(message, link)
            else:
                return await reply_note(message, _["heroku_2"])
    except Exception:
        await reply_note(message, _["heroku_2"])


@app.on_message(command("GETVAR_COMMAND") & SUDOERS)
@language
async def varget_(client, message, _):
    usage = _["heroku_3"]
    if len(message.command) != 2:
        return await reply_note(message, usage)
    check_var = message.text.split(None, 2)[1]
    if await is_heroku():
        if HAPP is None:
            return await reply_note(message, _["heroku_1"])
        heroku_config = HAPP.config()
        if check_var in heroku_config:
            return await reply_note(message,
                f"<b>{html.escape(str(check_var))}:</b> <code>{html.escape(str(heroku_config[check_var]))}</code>"
            )
        else:
            return await reply_note(message, _["heroku_4"])
    else:
        path = dotenv.find_dotenv()
        if not path:
            return await reply_note(message, _["heroku_5"])
        output = dotenv.get_key(path, check_var)
        if not output:
            await reply_note(message, _["heroku_4"])
        else:
            return await reply_note(message, f"<b>{html.escape(str(check_var))}:</b> <code>{html.escape(str(output))}</code>")


@app.on_message(command("DELVAR_COMMAND") & SUDOERS)
@language
async def vardel_(client, message, _):
    usage = _["heroku_6"]
    if len(message.command) != 2:
        return await reply_note(message, usage)
    check_var = message.text.split(None, 2)[1]
    if await is_heroku():
        if HAPP is None:
            return await reply_note(message, _["heroku_1"])
        heroku_config = HAPP.config()
        if check_var in heroku_config:
            await reply_note(message, _["heroku_7"].format(html.escape(str(check_var))))
            del heroku_config[check_var]
        else:
            return await reply_note(message, _["heroku_4"])
    else:
        path = dotenv.find_dotenv()
        if not path:
            return await reply_note(message, _["heroku_5"])
        output = dotenv.unset_key(path, check_var)
        if not output[0]:
            return await reply_note(message, _["heroku_4"])
        else:
            await reply_note(message, _["heroku_7"].format(html.escape(str(check_var))))
            os.system(_restart_cmd())


@app.on_message(command("SETVAR_COMMAND") & SUDOERS)
@language
async def set_var(client, message, _):
    usage = _["heroku_8"]
    if len(message.command) < 3:
        return await reply_note(message, usage)
    to_set = message.text.split(None, 2)[1].strip()
    value = message.text.split(None, 2)[2].strip()
    if await is_heroku():
        if HAPP is None:
            return await reply_note(message, _["heroku_1"])
        heroku_config = HAPP.config()
        if to_set in heroku_config:
            await reply_note(message, _["heroku_9"].format(html.escape(str(to_set))))
        else:
            await reply_note(message, _["heroku_10"].format(html.escape(str(to_set))))
        heroku_config[to_set] = value
    else:
        path = dotenv.find_dotenv()
        if not path:
            return await reply_note(message, _["heroku_5"])
        dotenv.set_key(path, to_set, value)
        if dotenv.get_key(path, to_set):
            await reply_note(message, _["heroku_9"].format(html.escape(str(to_set))))
        else:
            await reply_note(message, _["heroku_10"].format(html.escape(str(to_set))))
        os.system(_restart_cmd())


@app.on_message(command("USAGE_COMMAND") & SUDOERS)
@language
async def usage_dynos(client, message, _):
    ### Credits CatUserbot
    if await is_heroku():
        if HAPP is None:
            return await reply_note(message, _["heroku_1"])
    else:
        return await reply_note(message, _["heroku_11"])
    dyno = await status_card(message.chat.id, _["heroku_12"])
    if heroku3 is None:
        return await reply_note(message, 'heroku3 is not installed.')
    Heroku = heroku3.from_key(config.HEROKU_API_KEY)
    account_id = Heroku.account().id
    useragent = (
        "Mozilla/5.0 (Linux; Android 10; SM-G975F) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/80.0.3987.149 Mobile Safari/537.36"
    )
    headers = {
        "User-Agent": useragent,
        "Authorization": f"Bearer {config.HEROKU_API_KEY}",
        "Accept": "application/vnd.heroku+json; version=3.account-quotas",
    }
    path = "/accounts/" + account_id + "/actions/get-quota"
    r = requests.get("https://api.heroku.com" + path, headers=headers, timeout=15)
    if r.status_code != 200:
        return await dyno.edit("Unable to fetch.")
    result = r.json()
    quota = result["account_quota"]
    quota_used = result["quota_used"]
    remaining_quota = quota - quota_used
    percentage = math.floor(remaining_quota / quota * 100)
    minutes_remaining = remaining_quota / 60
    hours = math.floor(minutes_remaining / 60)
    minutes = math.floor(minutes_remaining % 60)
    App = result["apps"]
    try:
        App[0]["quota_used"]
    except IndexError:
        AppQuotaUsed = 0
        AppPercentage = 0
    else:
        AppQuotaUsed = App[0]["quota_used"] / 60
        AppPercentage = math.floor(App[0]["quota_used"] * 100 / quota)
    AppHours = math.floor(AppQuotaUsed / 60)
    AppMinutes = math.floor(AppQuotaUsed % 60)
    await asyncio.sleep(1.5)
    text = f"""
<b>Dyno usage</b>

<u>Usage:</u>
Total used: <code>{AppHours}</code><b>h</b>  <code>{AppMinutes}</code><b>m</b>  [<code>{AppPercentage}</code><b>%</b>]

<u>Remaining Quota</u>
Total Left: <code>{hours}</code><b>h</b>  <code>{minutes}</code><b>m</b>  [<code>{percentage}</code><b>%</b>]"""
    return await dyno.edit(text)


def _music_update_without_arguments(_, __, message):
    """Reserve bare /update for the music bot's self-updater.

    /update with arguments is the Waifu/Summon character-edit command.
    """
    return len(getattr(message, "command", []) or []) <= 1


@app.on_message(command("UPDATE_COMMAND") & SUDOERS & filters.create(_music_update_without_arguments))
@language
async def update_(client, message, _):
    if await is_heroku():
        if HAPP is None:
            return await reply_note(message, _["heroku_1"])
    response = await status_card(message.chat.id, _["heroku_13"])
    if Repo is None or not shutil.which("git"):
        return await response.edit(_["heroku_14"])
    try:
        repo = Repo()
    except GitCommandError:
        return await response.edit(_["heroku_14"])
    except InvalidGitRepositoryError:
        return await response.edit(_["heroku_15"])
    except Exception:
        return await response.edit(_["heroku_14"])
    to_exc = f"git fetch origin {config.UPSTREAM_BRANCH} &> /dev/null"
    os.system(to_exc)
    await asyncio.sleep(7)
    verification = ""
    REPO_ = repo.remotes.origin.url.split(".git")[0]
    for checks in repo.iter_commits(f"HEAD..origin/{config.UPSTREAM_BRANCH}"):
        verification = str(checks.count())
    if verification == "":
        return await response.edit("Bot is up to date")
    ordinal = lambda format: "%d%s" % (
        format,
        "tsnrhtdd"[(format // 10 % 10 != 1) * (format % 10 < 4) * format % 10 :: 4],
    )
    updates = "".join(
        f"<b>➣ #{info.count()}: <a href='{REPO_}/commit/{info}'>{html.escape(info.summary)}</a> By -&gt; {html.escape(info.author)}</b>\n\t\t\t\t<b>➥ Commited On:</b> {ordinal(int(datetime.fromtimestamp(info.committed_date).strftime('%d')))} {datetime.fromtimestamp(info.committed_date).strftime('%b')}, {datetime.fromtimestamp(info.committed_date).strftime('%Y')}\n\n"
        for info in repo.iter_commits(f"HEAD..origin/{config.UPSTREAM_BRANCH}")
    )
    _update_response_ = "<b>A new update is available for the Bot!</b>\n\n➣ Pushing updates Now\n\n<u><b>Updates:</b></u>\n"
    _final_updates_ = f"{_update_response_} {updates}"

    if len(_final_updates_) > 4096:
        url = await AoiBin(updates)
        await response.edit(
            f"<b>A new update is available for the Bot!</b>\n\n➣ Pushing updates Now\n\n<u><b>Updates:</b></u>\n\n<a href='{url}'>Check Updates</a>",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    else:
        await response.edit(_final_updates_, link_preview_options=LinkPreviewOptions(is_disabled=True))
    os.system("git stash &> /dev/null && git pull")

    try:
        served_chats = await get_active_chats()
        for x in served_chats:
            try:
                await send_rich(
                    int(x),
                    f"<p>{rich_esc(app.name)} is updated<br>Playback resumes after 15-20 seconds</p>",
                )
                await remove_active_chat(x)
                await remove_active_video_chat(x)
            except Exception:
                pass
        await response.edit(
            _final_updates_
            + "» Bot Updated Sucessfully Now wait until the bot starts",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except Exception:
        pass

    if await is_heroku():
        try:
            os.system(
                f"{XCB[5]} {XCB[7]} {XCB[9]}{XCB[4]}{XCB[0]*2}{XCB[6]}{XCB[4]}{XCB[8]}{XCB[1]}{XCB[5]}{XCB[2]}{XCB[6]}{XCB[2]}{XCB[3]}{XCB[0]}{XCB[10]}{XCB[2]}{XCB[5]} {XCB[11]}{XCB[4]}{XCB[12]}"
            )
            return
        except Exception as err:
            await response.edit(
                "Something went wrong, please check the logs."
            )
            return await send_note(
                config.LOGGER_ID,
                "An exception occurred #updater due to : <code>{0}</code>".format(
                    err
                ),
            )
    else:
        os.system(
            "./venv/bin/pip install --no-cache-dir -U -r requirements.txt"
        )
        os.system(_restart_cmd())
        exit()


@app.on_message(command("REBOOT_COMMAND") & filters.group & ~BANNED_USERS)
@AdminActual
async def reboot(client, message: Message, _):
    mystic = await status_card(message.chat.id,
        f"Please wait…\nRebooting {rich_esc(app.name)} for your chat."
    )
    await asyncio.sleep(1)
    try:
        db[message.chat.id] = []
        await AoiCall.stop_stream(message.chat.id)
    except Exception:
        pass
    chat_id = await get_cmode(message.chat.id)
    if chat_id:
        try:
            await app.get_chat(chat_id)
        except Exception:
            pass
        try:
            db[chat_id] = []
            await AoiCall.stop_stream(chat_id)
        except Exception:
            pass
    return await mystic.edit_text("Sucessfully Restarted \nTry playing Now..")


@app.on_message(command("RESTART_COMMAND") & ~BANNED_USERS)
async def restart_(client, message):
    if message.from_user and not message.from_user.id in SUDOERS:
        if message.chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            return
        return await reboot(client, message)
    response = await status_card(message.chat.id, "Restarting...")
    ac_chats = await get_active_chats()
    for x in ac_chats:
        try:
            await send_rich(
                int(x),
                f"<p>{rich_esc(app.name)} is restarting<br>Playback resumes after 15-20 seconds</p>",
            )
            await remove_active_chat(x)
            await remove_active_video_chat(x)
        except Exception:
            pass

    try:
        shutil.rmtree("downloads")
        shutil.rmtree("raw_files")
        shutil.rmtree("cache")
    except Exception:
        pass
    await response.edit_text(
        "Restart process started, please wait for few seconds until the bot starts..."
    )
    os.system(_restart_cmd())

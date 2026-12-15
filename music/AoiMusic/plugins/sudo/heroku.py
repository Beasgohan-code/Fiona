
#
import asyncio
import base64
import html
import logging
import math
import os
import re
import shutil
import socket
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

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
from AoiMusic.misc import HAPP, SUDOERS, db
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
logger = logging.getLogger(__name__)


def _restart_cmd() -> list[str]:
    """Return an argv-safe restart command, never a shell command string."""
    name = str(config.SERVICE_NAME or "").strip()
    systemctl = shutil.which("systemctl")
    sudo = shutil.which("sudo")
    if name and systemctl and sudo:
        # SERVICE_NAME may be managed through /setvar; keep it a single argv
        # value so punctuation cannot become shell syntax.
        return [sudo, "-n", systemctl, "restart", name]
    # Relaunch the unified entrypoint, not the music-only module.
    launcher = Path(__file__).resolve().parents[4] / "launcher.py"
    return [sys.executable, str(launcher)]


async def _restart_process():
    command = _restart_cmd()
    if command[0] == sys.executable:
        os.execvpe(command[0], command, os.environ.copy())
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        code = await asyncio.wait_for(process.wait(), timeout=30)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise RuntimeError("service restart timed out") from None
    if code:
        raise RuntimeError("service restart failed")
    return process


async def _restart_after_config(message):
    try:
        await _restart_process()
    except Exception as exc:
        logger.warning("Configuration saved but restart failed (%s)", type(exc).__name__)
        await reply_note(message, "⚠️ Configuration changed, but the restart failed. Restart Nyxa from your hosting panel.")


def _validated_upstream_branch(value: str) -> str:
    """Accept ordinary Git branch names only, before using them in refspecs."""
    branch = str(value or "").strip()
    parts = branch.split("/")
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch)
        or ".." in branch
        or "//" in branch
        or branch.endswith(("/", ".", "@"))
        or any(
            part in {"", ".", ".."}
            or part.startswith(".")
            or part.endswith(".")
            or part.endswith(".lock")
            for part in parts
        )
    ):
        raise ValueError("UPSTREAM_BRANCH must be a valid Git branch name")
    return branch


def _heroku_git_url(app_name: str) -> str:
    """Build a Heroku Git URL from a path-escaped app name."""
    app_name = str(app_name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", app_name):
        raise ValueError("HEROKU_APP_NAME is missing or invalid")
    return f"https://git.heroku.com/{quote(app_name, safe='')}.git"


def _heroku_git_environment(api_key: str) -> dict[str, str]:
    """Provide Git's Heroku auth header via environment, not argv or remote URL."""
    api_key = str(api_key or "").strip()
    if not api_key:
        raise ValueError("HEROKU_API_KEY is missing")
    credential = base64.b64encode(f"heroku:{api_key}".encode("utf-8")).decode("ascii")
    env = os.environ.copy()
    env.update(
        {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://git.heroku.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {credential}",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return env


async def _run_process(args, *, cwd=None, env=None, timeout=120):
    """Run a child process without a shell and reap it if the timeout expires."""
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    return process.returncode, stdout, stderr


def _local_env_path(create=False):
    """Use the unified launcher's root dotenv, independent of the current cwd."""
    path = Path(__file__).resolve().parents[4] / ".env"
    if create:
        # Do not copy the template: blank defaults must not shadow host secrets.
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    return str(path) if path.is_file() else None


def _valid_var_name(name):
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name))


_LOCAL_ENV_NOTICE = (
    "Local .env updated. Hosting-panel variables can override this file "
    "on a fresh host restart, and temporary disks may lose changes on redeploy. "
    "For durable changes, update your hosting panel too."
)


async def is_heroku():
    return "heroku" in socket.getfqdn()


async def paste_neko(code: str):
    return await AoiBin(code)


@app.on_message(command("GETLOG_COMMAND") & SUDOERS)
@language
async def log_(client, message, _):
    async def _get_log():
        with open(config.LOG_FILE_NAME) as log:
            lines = log.readlines()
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
        path = _local_env_path()
        if not path:
            return await reply_note(message, _["heroku_5"])
        output = dotenv.get_key(path, check_var)
        if output is None:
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
        path = _local_env_path()
        if not path:
            return await reply_note(message, _["heroku_5"])
        output = dotenv.unset_key(path, check_var)
        if not output[0]:
            return await reply_note(message, _["heroku_4"])
        else:
            os.environ.pop(check_var, None)
            await reply_note(message, _["heroku_7"].format(html.escape(str(check_var))) + "\n\n" + _LOCAL_ENV_NOTICE)
            await _restart_after_config(message)


@app.on_message(command("SETVAR_COMMAND") & SUDOERS)
@language
async def set_var(client, message, _):
    usage = _["heroku_8"]
    if len(message.command) < 3:
        return await reply_note(message, usage)
    to_set = message.text.split(None, 2)[1].strip()
    value = message.text.split(None, 2)[2].strip()
    if not _valid_var_name(to_set):
        return await reply_note(message, "❌ Invalid variable name. Use letters, digits and underscores; it cannot start with a digit.")
    if to_set == "RICH_IMAGE_MESSAGES":
        return await reply_note(message, "⚠️ This restored version does not support RICH_IMAGE_MESSAGES. Photos use the existing compatible renderer.")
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
        try:
            path = _local_env_path(create=True)
            if not path:
                raise OSError("local dotenv unavailable")
            existed = to_set in dotenv.dotenv_values(path, interpolate=False)
            success, saved_name, saved_value = dotenv.set_key(path, to_set, value)
            if not success:
                raise OSError("dotenv write failed")
        except OSError as exc:
            logger.warning("Could not write local dotenv (%s)", type(exc).__name__)
            return await reply_note(message, "❌ Cannot write the local .env file. Set this variable in your hosting panel instead.")
        # The direct process restart inherits these values, and the launcher
        # deliberately gives host environment precedence over local files.
        os.environ[to_set] = value
        result = _["heroku_9" if existed else "heroku_10"].format(html.escape(to_set))
        await reply_note(message, result + "\n\n" + _LOCAL_ENV_NOTICE)
        await _restart_after_config(message)


def _fetch_heroku_usage_data(api_key: str) -> dict | None:
    """Fetch account quota from Heroku; call this helper in a worker thread."""
    if heroku3 is None:
        raise RuntimeError("heroku3 is not installed")
    api_key = str(api_key or "").strip()
    if not api_key:
        raise ValueError("HEROKU_API_KEY is not configured")

    account_id = str(heroku3.from_key(api_key).account().id or "").strip()
    if not account_id:
        raise ValueError("Heroku account ID is missing")
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 10; SM-G975F) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/80.0.3987.149 Mobile Safari/537.36"
        ),
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/vnd.heroku+json; version=3.account-quotas",
    }
    path = "/accounts/" + quote(account_id, safe="") + "/actions/get-quota"
    response = requests.get(
        "https://api.heroku.com" + path,
        headers=headers,
        timeout=(5, 15),
    )
    try:
        if response.status_code != 200:
            return None
        payload = response.json()
    finally:
        response.close()
    if not isinstance(payload, dict):
        raise ValueError("Heroku returned an invalid quota response")
    return payload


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
        return await reply_note(message, "heroku3 is not installed.")
    try:
        result = await asyncio.to_thread(
            _fetch_heroku_usage_data,
            config.HEROKU_API_KEY,
        )
    except Exception as exc:
        logger.warning("Heroku quota request failed (%s)", type(exc).__name__)
        return await dyno.edit("Unable to fetch.")
    if result is None:
        return await dyno.edit("Unable to fetch.")

    try:
        quota = float(result["account_quota"])
        quota_used = float(result["quota_used"])
        apps = result["apps"]
        if not isinstance(apps, list) or quota <= 0 or quota_used < 0:
            raise ValueError("invalid Heroku quota fields")
        app_quota_used = 0.0
        if apps:
            if not isinstance(apps[0], dict):
                raise ValueError("invalid Heroku app quota fields")
            app_quota_used = float(apps[0].get("quota_used", 0) or 0)
        if (
            not math.isfinite(quota)
            or not math.isfinite(quota_used)
            or not math.isfinite(app_quota_used)
            or app_quota_used < 0
        ):
            raise ValueError("invalid Heroku quota values")
    except (KeyError, TypeError, ValueError, OverflowError):
        logger.warning("Heroku returned invalid quota data")
        return await dyno.edit("Unable to fetch.")

    remaining_quota = max(0.0, quota - quota_used)
    percentage = min(100, math.floor(remaining_quota / quota * 100))
    minutes_remaining = remaining_quota / 60
    hours = math.floor(minutes_remaining / 60)
    minutes = math.floor(minutes_remaining % 60)
    app_quota_minutes = app_quota_used / 60
    app_percentage = math.floor(min(1.0, app_quota_used / quota) * 100)
    app_hours = math.floor(app_quota_minutes / 60)
    app_minutes = math.floor(app_quota_minutes % 60)
    text = f"""
<b>Dyno usage</b>

<u>Usage:</u>
Total used: <code>{app_hours}</code><b>h</b>  <code>{app_minutes}</code><b>m</b>  [<code>{app_percentage}</code><b>%</b>]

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
    try:
        branch = _validated_upstream_branch(config.UPSTREAM_BRANCH)
        await asyncio.to_thread(repo.remotes.origin.fetch, branch)
        commits = await asyncio.to_thread(
            lambda: list(repo.iter_commits(f"HEAD..origin/{branch}"))
        )
    except Exception:
        return await response.edit(
            "Unable to check for updates. Verify the upstream remote and UPSTREAM_BRANCH."
        )
    if not commits:
        return await response.edit("Bot is up to date")
    REPO_ = repo.remotes.origin.url.split(".git")[0]
    ordinal = lambda format: "%d%s" % (
        format,
        "tsnrhtdd"[(format // 10 % 10 != 1) * (format % 10 < 4) * format % 10 :: 4],
    )
    updates = "".join(
        f"<b>➣ #{info.count()}: <a href='{REPO_}/commit/{info}'>{html.escape(info.summary)}</a> By -&gt; {html.escape(info.author)}</b>\n\t\t\t\t<b>➥ Commited On:</b> {ordinal(int(datetime.fromtimestamp(info.committed_date).strftime('%d')))} {datetime.fromtimestamp(info.committed_date).strftime('%b')}, {datetime.fromtimestamp(info.committed_date).strftime('%Y')}\n\n"
        for info in commits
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
    try:
        await asyncio.to_thread(repo.git.stash, "push", "--include-untracked")
        await asyncio.to_thread(repo.git.pull, "--ff-only")
    except Exception:
        return await response.edit(
            "Update could not be applied safely. Check the repository state and logs."
        )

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
            returncode, _, _ = await _run_process(
                [
                    "git",
                    "push",
                    _heroku_git_url(config.HEROKU_APP_NAME),
                    "HEAD:main",
                ],
                cwd=repo.working_tree_dir,
                env=_heroku_git_environment(config.HEROKU_API_KEY),
                timeout=120,
            )
            if returncode != 0:
                raise RuntimeError(f"Heroku Git push exited with status {returncode}")
            return
        except Exception as err:
            await response.edit("Deployment failed; please check the logs.")
            return await send_note(
                config.LOGGER_ID,
                "An exception occurred #updater due to: <code>{0}</code>".format(
                    html.escape(str(err))
                ),
            )

    requirements = os.path.join(repo.working_tree_dir, "requirements.txt")
    if not os.path.isfile(requirements):
        return await response.edit("Could not find the project requirements file.")
    try:
        returncode, _, _ = await _run_process(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-cache-dir",
                "-U",
                "-r",
                requirements,
            ],
            cwd=repo.working_tree_dir,
            timeout=600,
        )
    except Exception as exc:
        return await response.edit(
            f"Dependency update failed: {html.escape(type(exc).__name__)}"
        )
    if returncode != 0:
        return await response.edit(
            f"Dependency update failed with exit status {returncode}."
        )
    await _restart_process()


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
    await _restart_process()

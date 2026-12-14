#!/usr/bin/env python3
"""Run the music and character-collection plugins on one Telegram bot client."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
import os
import signal
import sys
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
MUSIC_ROOT = ROOT / "music"
WAIFU_ROOT = ROOT / "waifu"


def _prepare_runtime_paths() -> None:
    """Make the music/ and waifu/ packages importable for the merged runtime.

    Kept out of module scope so importing this module (tests, CI rehearsal,
    tooling) has no import-time side effects on sys.path or os.environ. Must
    run before anything imports config / AoiMusic / aoiwaifu.
    """
    # The merged runtime owns command registration and module loading. Disable
    # the music-only menu and remote plugin auto-install path before importing
    # config.
    os.environ["SET_CMDS"] = "False"
    os.environ["EXTRA_PLUGINS"] = "False"
    for package_path in (str(ROOT), str(MUSIC_ROOT), str(WAIFU_ROOT)):
        if package_path not in sys.path:
            sys.path.insert(0, package_path)

# Keep the music development module (which trusts the whole SUDOERS set)
# disabled. Waifu eval/shell stay disabled unless ENABLE_TRUSTED_EXECUTION is
# explicitly true; then OWNER_ID, EXTRA_ADMIN_ID, and EVAL_USERS form the allowlist.
DISABLED_MUSIC_MODULES = {"AoiMusic.plugins.sudo.dev"}
DISABLED_WAIFU_MODULES = {"aoiwaifu.modules.ping"}


def _attach_waifu_to_music_client(music_app, waifu) -> None:
    """Point all Waifu decorators/helpers at the single shared bot client."""
    for name in ("AOI", "ZYRO", "app", "bot"):
        setattr(waifu, name, music_app)


# One line we can honestly promise after any failure: the user is never left
# staring at a silent bot. Pyrogram routes every handler exception to its
# ErrorHandler callbacks; without one it only logs and moves on — which reads
# to users as "the bot is dead". Registered once on the shared client, so both
# music and collection handlers are covered.
_ERROR_SAFETY_REPLY = "⚠️ Something went wrong on my side — please try again in a moment."
_ERROR_REPLY_TIMEOUT = 5
_error_clock = time.monotonic


def _chat_id_from_raw_update(update) -> Optional[int]:
    """Best-effort raw MTProto update → high-level chat id (None when unknown).

    Defensive by contract: never raises, returns None on anything unexpected.
    """
    try:
        from pyrogram.utils import get_peer_id
    except Exception:
        return None

    for attr in (
        "message",
        "edited_message",
        "channel_post",
        "edited_channel_post",
        "new_message",
        "edit_message",
    ):
        msg = getattr(update, attr, None)
        peer = getattr(msg, "peer_id", None) if msg is not None else None
        if peer is not None:
            try:
                return get_peer_id(peer)
            except Exception:
                return None

    # Callback-query style updates: answer where the button was pressed.
    peer = getattr(update, "peer", None)
    if peer is not None:
        try:
            return get_peer_id(peer)
        except Exception:
            pass

    # Short-form DM updates carry no peer object; the other party is the chat.
    for attr in ("user_id", "from_id"):
        value = getattr(update, attr, None)
        if isinstance(value, int) and value:
            return value

    raw_chat_id = getattr(update, "chat_id", None)
    if isinstance(raw_chat_id, int) and raw_chat_id:
        return -abs(raw_chat_id)
    return None


def _install_global_error_safety(app) -> None:
    """Log every handler exception loudly and send one apology instead of silence.

    The apology is best-effort: if delivery itself fails (user blocked the bot,
    peer unresolvable), the failure is logged and the dispatcher continues.
    """
    logger = logging.getLogger("Nyxa.ErrorSafety")
    recent_apologies = OrderedDict()

    @app.on_error(group=-999)
    async def _on_handler_error(client, exc, handler, update, users, chats):
        logger.error(
            "Unhandled exception in %s: %s",
            type(handler).__name__ if handler is not None else "handler",
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        chat_id = _chat_id_from_raw_update(update)
        if chat_id is None:
            return
        # A broken handler in a busy group should not flood the chat. All
        # exceptions are still logged; the cooldown affects only the apology.
        now = _error_clock()
        if now - recent_apologies.get(chat_id, float("-inf")) < 10:
            return
        recent_apologies[chat_id] = now
        recent_apologies.move_to_end(chat_id)
        while len(recent_apologies) > 1024:
            recent_apologies.popitem(last=False)
        try:
            await asyncio.wait_for(client.send_message(chat_id, _ERROR_SAFETY_REPLY), timeout=_ERROR_REPLY_TIMEOUT)
        except Exception as apology_exc:
            if recent_apologies.get(chat_id) == now:
                recent_apologies.pop(chat_id, None)
            logger.warning(
                "Error-safety apology to chat %s was rejected: %s", chat_id, apology_exc
            )


def _install_waifu_modules(waifu) -> int:
    from aoiwaifu.modules import ALL_MODULES as waifu_modules
    from aoiwaifu.admin import ALL_ADMIN_MODULES

    loaded = 0
    from AoiMusic import LOGGER

    failed: list[str] = []
    for name in waifu_modules:
        module = f"aoiwaifu.modules.{name}"
        if module in DISABLED_WAIFU_MODULES:
            continue
        try:
            importlib.import_module(module)
        except Exception as exc:
            failed.append(module)
            LOGGER("Nyxa").error("Collection plugin %s FAILED TO LOAD: %s", module, exc)
            continue
        loaded += 1

    for name in ALL_ADMIN_MODULES:
        module = f"aoiwaifu.admin.{name}"
        if module in DISABLED_WAIFU_MODULES:
            continue
        try:
            importlib.import_module(module)
        except Exception as exc:
            failed.append(module)
            LOGGER("Nyxa").error("Collection admin plugin %s FAILED TO LOAD: %s", module, exc)
            continue
        loaded += 1
    if failed:
        LOGGER("Nyxa").critical(
            "COLLECTION MODULES FAILED TO LOAD (%d/%d): %s — those commands stay down, the rest of the bot stays up.",
            len(failed), len(waifu_modules) + len(ALL_ADMIN_MODULES), ", ".join(failed),
        )
    return loaded


def _install_music_modules(module_names: list[str], helpable: dict) -> int:
    """Import music plugins one by one — one bad module must never kill boot.

    A single import-time exception used to unwind the whole startup and the
    process exited (Render restarted straight into the same failure), leaving
    every command in DM and groups dead. Failed modules are logged loudly and
    skipped; everything else still loads and answers.
    """
    from AoiMusic import LOGGER

    loaded = 0
    failed: list[str] = []
    for module_name in module_names:
        if module_name in DISABLED_MUSIC_MODULES:
            continue
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:
            failed.append(module_name)
            LOGGER("Nyxa").error("Music plugin %s FAILED TO LOAD: %s", module_name, exc)
            continue
        if getattr(module, "__MODULE__", None) and getattr(module, "__HELP__", None):
            helpable[module.__MODULE__.lower()] = module
        loaded += 1
    if failed:
        LOGGER("Nyxa").critical(
            "MUSIC MODULES FAILED TO LOAD (%d/%d): %s — those commands stay down, the rest of the bot stays up.",
            len(failed), len(module_names), ", ".join(failed),
        )
    return loaded


async def _start_ptb(application) -> None:
    await application.initialize()
    if application.post_init:
        await application.post_init(application)
    await application.start()


async def _set_unified_menu(app) -> None:
    from pyrogram.types import (
        BotCommand,
        BotCommandScopeAllChatAdministrators,
        BotCommandScopeAllGroupChats,
        BotCommandScopeAllPrivateChats,
        BotCommandScopeChat,
    )
    from unified_commands import ADMIN_COMMANDS, GROUP_COMMANDS, PRIVATE_COMMANDS
    from aoiwaifu import OWNER_ID

    def convert(rows):
        return [BotCommand(command, description) for command, description in rows]

    await app.set_bot_commands(convert(PRIVATE_COMMANDS), scope=BotCommandScopeAllPrivateChats())
    await app.set_bot_commands(convert(GROUP_COMMANDS), scope=BotCommandScopeAllGroupChats())
    await app.set_bot_commands(convert(ADMIN_COMMANDS), scope=BotCommandScopeAllChatAdministrators())
    if OWNER_ID:
        owner_commands = (*PRIVATE_COMMANDS, ("owner", "Open owner tools"))
        await app.set_bot_commands(
            convert(owner_commands), scope=BotCommandScopeChat(chat_id=OWNER_ID)
        )


def _connected_assistants(assistant_client) -> bool:
    """Report unhealthy when any configured assistant is disconnected."""
    clients = getattr(assistant_client, "clients", ())
    return bool(clients) and all(getattr(client, "is_connected", False) for client in clients)


def _assistants_ready(clients, initialized) -> bool:
    """A connected session is not ready until its identity was also loaded."""
    return bool(clients) and set(initialized) == set(range(1, len(clients) + 1)) and all(
        getattr(client, "is_connected", False) for client in clients
    )


async def _health_heartbeat(bot_client, assistant_client) -> None:
    """Publish event-loop heartbeats together with Telegram connection health."""
    from AoiMusic.core.keep_alive import beat
    from fiona_shared.music_control import music_control

    while True:
        beat(
            {
                "telegram_bot": bool(getattr(bot_client, "is_connected", False)),
                "assistant_session": (not music_control.enabled or _connected_assistants(assistant_client)),
            }
        )
        await asyncio.sleep(30)


async def _wait_for_shutdown_signal(logger) -> str:
    """Wait for a host shutdown signal and log which signal initiated teardown."""
    loop = asyncio.get_running_loop()
    shutdown_event = asyncio.Event()
    received: list[str] = []
    loop_signals = []
    fallback_signals = []

    def request_shutdown(signum: int) -> None:
        if received:
            return
        name = signal.Signals(signum).name
        received.append(name)
        logger.info("Received %s; beginning graceful shutdown.", name)
        shutdown_event.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, request_shutdown, signum)
            loop_signals.append(signum)
        except (NotImplementedError, RuntimeError):
            previous = signal.getsignal(signum)

            def fallback_handler(received_signal, _frame):
                loop.call_soon_threadsafe(request_shutdown, received_signal)

            signal.signal(signum, fallback_handler)
            fallback_signals.append((signum, previous))

    if not loop_signals and not fallback_signals:
        raise RuntimeError("Could not register a graceful-shutdown signal handler")

    try:
        await shutdown_event.wait()
        return received[0]
    finally:
        for signum in loop_signals:
            loop.remove_signal_handler(signum)
        for signum, previous in fallback_signals:
            signal.signal(signum, previous)


async def run() -> None:
    _prepare_runtime_paths()
    # Import the music package first: it owns the one Telegram bot client and
    # voice-call stack. The Waifu package is attached to that client before its
    # command modules are imported, so no second bot-token polling client runs.
    import AoiMusic
    import aoiwaifu
    import config

    from AoiMusic import LOGGER, app, userbot
    from AoiMusic.core.call import AoiCall
    from AoiMusic.plugins import ALL_MODULES as MUSIC_MODULES
    from AoiMusic.utils.database import get_banned_users, get_gbanned
    from AoiMusic.utils.premium import install_text_entities_patch, validate_db
    from AoiMusic.utils.premium_emoji import patch_pyrogram_premium_emoji
    from AoiMusic.core.keep_alive import (
        beat,
        health_snapshot,
        set_ready,
        start_server,
        stop_server,
    )
    from aoiwaifu.unit.event_logger import send_event_logs
    from aoiwaifu.unit.plugin_manager import plugin_manager
    from fiona_shared.music_control import music_control
    from fiona_shared.plain_commands import plain_command_control
    from fiona_shared.reply_dispatch import install_reply_dispatch_recovery
    from pyrogram.handlers import EditedMessageHandler, MessageHandler
    from pyrogram.types import Message

    await plain_command_control.initialize(aoiwaifu.db["runtime_settings"])
    _attach_waifu_to_music_client(app, aoiwaifu)
    install_reply_dispatch_recovery(app, Message, MessageHandler, EditedMessageHandler)
    _install_global_error_safety(app)
    install_text_entities_patch()
    patch_pyrogram_premium_emoji()

    # Register all collection/group features on the shared client before start.
    waifu_loaded = _install_waifu_modules(aoiwaifu)

    ptb = aoiwaifu.application
    await _start_ptb(ptb)
    client_started = False
    trim_task = None
    health_server = None
    heartbeat_task = None
    runtime_started_at = time.monotonic()
    service_ready = False
    shutdown_trigger = None
    shutdown_health = {}
    shutdown_failures: list[str] = []
    feature_plugins_loaded = 0

    async def shutdown_step(name, operation, timeout: float = 20) -> None:
        """Keep one cleanup failure from skipping the remaining shutdown steps."""
        try:
            result = operation()
            if inspect.isawaitable(result):
                await asyncio.wait_for(result, timeout=timeout)
        except Exception as exc:
            shutdown_failures.append(name)
            LOGGER("Nyxa").warning(
                "Shutdown step '%s' failed (%s).", name, type(exc).__name__
            )

    try:
        health_server = start_server()
        try:
            feature_plugins_loaded = await plugin_manager.initialize(app)
            LOGGER("Nyxa").info(
                "Loaded %d enabled built-in feature plugins.", feature_plugins_loaded
            )
        except Exception as exc:
            feature_plugins_loaded = len(plugin_manager.modules)
            LOGGER("Nyxa").error(
                "Built-in feature plugin initialization failed (%s); continuing without affected plugins.",
                type(exc).__name__,
                exc_info=True,
            )
        await app.start()
        client_started = True

        try:
            for user_id in await asyncio.wait_for(get_gbanned(), timeout=15):
                config.BANNED_USERS.add(user_id)
            for user_id in await asyncio.wait_for(get_banned_users(), timeout=15):
                config.BANNED_USERS.add(user_id)
        except Exception as exc:
            LOGGER("Nyxa").warning("Could not preload bans (%s).", type(exc).__name__)

        try:
            await asyncio.wait_for(validate_db(app), timeout=20)
        except Exception as exc:
            LOGGER("Nyxa").warning("Premium emoji validation skipped (%s).", type(exc).__name__)

        music_loaded = _install_music_modules(MUSIC_MODULES, AoiMusic.HELPABLE)
        LOGGER("Nyxa").info(
            "Loaded %d music plugins and %d collection/group plugins on one bot client.",
            music_loaded,
            waifu_loaded,
        )
        # One-shot boot self-test for the music command filter. Production
        # answered nothing for any command while the identical code passed
        # offline, so dump the filter's real internal state once per boot.
        try:
            import logging as _probe_logging
            import re as _probe_re

            import strings as _strings_mod
            from pyrogram.enums import ChatType as _ProbeChatType
            from strings import command as _probe_cmd, get_command as _probe_cmds

            # The probes exercise the matcher on purpose — silence its
            # per-call INFO logs so boot logs stay readable.
            _cmd_logger = getattr(_strings_mod, "LOGGER", None)
            _saved_cmd_level = _cmd_logger.level if _cmd_logger is not None else None
            if _cmd_logger is not None:
                _cmd_logger.setLevel(_probe_logging.CRITICAL)

            _probe_owner = (getattr(config, "OWNER_ID", None) or [0])[0]

            class _ProbeChat:
                id = _probe_owner
                type = _ProbeChatType.PRIVATE

            class _ProbeUser:
                id = _probe_owner

            class _ProbeMessage:
                def __init__(self):
                    self.chat = _ProbeChat()
                    self.from_user = _ProbeUser()
                    self.text = "/start"
                    self.caption = None
                    self.command = None

            _probe_filter = _probe_cmd("START_COMMAND")
            _probe_res = await _probe_filter.__call__(app, _ProbeMessage())
            try:
                _probe_username = getattr(getattr(app, "me", None), "username", "") or ""
                _probe_regex = bool(
                    _probe_re.match(
                        rf"^(?:start(?:@?{_probe_username})?)(?:\s|$)",
                        "start",
                        _probe_re.IGNORECASE,
                    )
                )
            except Exception as _regex_exc:  # noqa: BLE001
                _probe_regex = f"ERROR {type(_regex_exc).__name__}: {_regex_exc}"
            try:
                _probe_cmds_en = _probe_cmds("en")
                _probe_start = _probe_cmds_en.get("START_COMMAND") if isinstance(_probe_cmds_en, dict) else None
            except Exception as _cmds_exc:  # noqa: BLE001
                _probe_start = f"ERROR {type(_cmds_exc).__name__}: {_cmds_exc}"
            # Deferred registrations (cbgram add_handler defers via background
            # task when a loop is running) need loop iterations to land.
            await asyncio.sleep(2)
            _groups = getattr(app.dispatcher, "groups", {}) or {}
            _total_handlers = sum(len(_h) for _h in _groups.values())
            _start_loaded = any(
                getattr(getattr(_h, "callback", None), "__module__", "") == "AoiMusic.plugins.bot.start"
                for _h in [_h for _hh in _groups.values() for _h in _hh]
            )
            try:
                _lang_probe = await __import__("AoiMusic.utils.database", fromlist=["get_lang"]).get_lang(_probe_owner)
            except Exception as _lang_exc:  # noqa: BLE001
                _lang_probe = f"ERROR {type(_lang_exc).__name__}: {_lang_exc}"
            try:
                from pyrogram.types.messages_and_media.message import Str as _ProbeStr
                _probe_msg2 = _ProbeMessage()
                _probe_msg2.text = _ProbeStr("/start")
                _probe_res2 = await _probe_filter.__call__(app, _probe_msg2)
            except Exception as _str_exc:  # noqa: BLE001
                _probe_res2 = f"ERROR {type(_str_exc).__name__}: {_str_exc}"
            # Regression probe for the group-0 catch-all that used to swallow
            # every private command before the music handlers could run.
            _dm_catchall = "not-registered"
            try:
                from pyrogram import ContinuePropagation as _ProbeContinue

                _flow_handlers = [
                    _h
                    for _group_handlers in _groups.values()
                    for _h in _group_handlers
                    if getattr(getattr(_h, "callback", None), "__module__", "") == "aoiwaifu.modules.owner"
                    and getattr(getattr(_h, "callback", None), "__name__", "").startswith("owner_flow")
                ]
                if _flow_handlers:
                    from pyrogram.types import (
                        Chat as _ProbeChatCls,
                        Message as _ProbeMessageCls,
                        User as _ProbeUserCls,
                    )

                    _dm_chat = _ProbeChatCls(client=app, id=_probe_owner, type=_ProbeChatType.PRIVATE)
                    _dm_user = _ProbeUserCls(
                        client=app, id=_probe_owner, is_bot=False,
                        username="selftest_probe", first_name="selftest",
                    )
                    _dm_msg = _ProbeMessageCls(
                        client=app, id=0, from_user=_dm_user, sender_chat=None,
                        date=datetime.now(timezone.utc), chat=_dm_chat, text="/start",
                    )
                    _dm_catchall = None
                    for _h in _flow_handlers:
                        try:
                            _dm_ok = await asyncio.wait_for(_h.check(app, _dm_msg), timeout=5)
                        except Exception:
                            continue
                        if not _dm_ok:
                            continue
                        try:
                            await asyncio.wait_for(_h.callback(app, _dm_msg), timeout=5)
                            _dm_catchall = False  # completed normally -> blocks the chain
                        except _ProbeContinue:
                            _dm_catchall = True  # yields to later handlers -> healthy
                        except Exception as _exc:  # noqa: BLE001
                            _dm_catchall = f"error:{type(_exc).__name__}"
                        break
                    if _dm_catchall is None:
                        _dm_catchall = "filter-rejects-probe"
            except Exception as _dm_exc:  # noqa: BLE001
                _dm_catchall = f"error:{type(_dm_exc).__name__}"

            try:
                _maint_fn = getattr(
                    __import__("AoiMusic.utils.database", fromlist=["get_maintenance_state"]),
                    "get_maintenance_state",
                    None,
                )
                _maintenance = (
                    await asyncio.wait_for(_maint_fn(), timeout=10)
                    if _maint_fn is not None
                    else "unavailable"
                )
                if _maintenance is None:
                    _maintenance = "unknown"
            except Exception as _maint_exc:  # noqa: BLE001
                _maintenance = f"error:{type(_maint_exc).__name__}"

            _selftest_payload = {
                "music_plugins_loaded": music_loaded,
                "collection_plugins_loaded": waifu_loaded,
                "feature_plugins_loaded": feature_plugins_loaded,
                "maintenance_mode": _maintenance,
                "dm_catchall_pass_through": _dm_catchall,
                "matched": bool(_probe_res) if isinstance(_probe_res, bool) else _probe_res,
                "matched_str": _probe_res2,
                "prefixes": sorted(_probe_filter.prefixes) if getattr(_probe_filter, "prefixes", None) is not None else None,
                "start_cmds": _probe_start,
                "me_type": type(getattr(app, "me", None)).__name__,
                "me_username": getattr(getattr(app, "me", None), "username", None),
                "regex_probe": _probe_regex,
                "languages": sorted(_strings_mod.commands),
                "handlers": _total_handlers,
                "start_plugin_handlers": _start_loaded,
                "lang_of_owner": _lang_probe,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
            try:
                from AoiMusic.core.keep_alive import set_selftest

                set_selftest(_selftest_payload)
            except Exception as _selftest_exc:  # noqa: BLE001
                LOGGER("Nyxa").debug("self-test endpoint unavailable: %s", _selftest_exc)
            if _cmd_logger is not None and _saved_cmd_level is not None:
                _cmd_logger.setLevel(_saved_cmd_level)
            LOGGER("Nyxa").warning("SELFTEST command-filter: %s", _selftest_payload)
        except Exception as _probe_exc:  # noqa: BLE001
            try:
                _cmd_logger_any = locals().get("_cmd_logger")
                _saved_cmd_level_any = locals().get("_saved_cmd_level")
                if _cmd_logger_any is not None and _saved_cmd_level_any is not None:
                    _cmd_logger_any.setLevel(_saved_cmd_level_any)
            except Exception:  # noqa: BLE001
                pass
            LOGGER("Nyxa").warning(
                "SELFTEST command-filter could not run: %s: %s",
                type(_probe_exc).__name__,
                _probe_exc,
            )

        # Help gets one combined catalogue entry rather than a second /help handler.
        try:
            waifu_help = importlib.import_module("AoiMusic.plugins.waifu_help")
            AoiMusic.HELPABLE[waifu_help.__MODULE__.lower()] = waifu_help
        except Exception as exc:
            LOGGER("Nyxa").warning("waifu_help failed to import (%s); continuing without it.", type(exc).__name__)

        async def start_music():
            if not userbot.clients:
                raise RuntimeError("Music requires at least one assistant session.")
            from AoiMusic.core.userbot import assistants, assistantids
            assistants.clear()
            assistantids.clear()
            await userbot.start()
            if not _assistants_ready(userbot.clients, assistants):
                raise RuntimeError("One or more music assistants failed to initialize.")
            await AoiCall.start()

        async def stop_music():
            from AoiMusic.core.userbot import assistants, assistantids
            try:
                await AoiCall.stop()
            finally:
                await userbot.stop()
                assistants.clear()
                assistantids.clear()

        music_control.configure(start_music, stop_music, aoiwaifu.db["runtime_settings"])
        try:
            await music_control.initialize()
        except Exception as exc:
            LOGGER("Nyxa").error("Music could not start (%s); other bot features remain online.", type(exc).__name__)
        beat(
            {
                "telegram_bot": bool(getattr(app, "is_connected", False)),
                "assistant_session": (not music_control.enabled or _connected_assistants(userbot)),
            }
        )
        heartbeat_task = asyncio.create_task(
            _health_heartbeat(app, userbot), name="nyxa-health-heartbeat"
        )
        try:
            await _set_unified_menu(app)
        except Exception as exc:
            LOGGER("Nyxa").warning("Could not update Telegram command menus (%s).", type(exc).__name__)

        set_ready(True)
        service_ready = True
        LOGGER("Nyxa").info("Nyxa is online; music is %s.", "on" if music_control.enabled else "off")
        await send_event_logs(
            app,
            [aoiwaifu.GLOG, config.LOGGER_ID],
            "<b>🟢 Nyxa started</b>\n"
            "Group management and Waifu features are online.\n"
            f"<b>Music:</b> {'on' if music_control.enabled else 'off'}\n"
            f"<b>Time (UTC):</b> {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
            logger_name="Nyxa.Lifecycle",
        )
        shutdown_trigger = await _wait_for_shutdown_signal(LOGGER("Nyxa"))
        shutdown_health = health_snapshot()
        LOGGER("Nyxa").info(
            "Shutdown signal context: trigger=%s, health=%s, ready=%s, "
            "heartbeat_age=%.3fs, unhealthy_components=%s, self_ping_failures=%s",
            shutdown_trigger,
            shutdown_health.get("status"),
            shutdown_health.get("ready"),
            float(shutdown_health.get("heartbeat_age_seconds", 0.0)),
            shutdown_health.get("unhealthy_components"),
            (shutdown_health.get("keepalive") or {}).get("consecutive_failures", 0),
        )
    finally:
        shutdown_started_at = time.monotonic()
        set_ready(False)
        if service_ready:
            uptime = max(0, int(time.monotonic() - runtime_started_at))
            hours, remainder = divmod(uptime, 3600)
            minutes, seconds = divmod(remainder, 60)
            self_ping = shutdown_health.get("keepalive") or {}
            if self_ping.get("enabled"):
                ping_status = (
                    f"{self_ping.get('mode') or 'enabled'}; last success: "
                    f"{self_ping.get('last_success_at') or 'never'}; failures: "
                    f"{self_ping.get('consecutive_failures', 0)}; last error: "
                    f"{self_ping.get('last_error') or 'none'}"
                )
            else:
                ping_status = "disabled"
            await shutdown_step(
                "lifecycle notification",
                lambda: send_event_logs(
                    app,
                    [aoiwaifu.GLOG, config.LOGGER_ID],
                    "<b>🔴 Nyxa stopping</b>\n"
                    f"<b>Uptime:</b> {hours}h {minutes}m {seconds}s\n"
                    f"<b>Shutdown trigger:</b> {shutdown_trigger or 'runtime exit'}\n"
                    f"<b>Self-ping:</b> {ping_status}\n"
                    f"<b>Time (UTC):</b> {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
                    logger_name="Nyxa.Lifecycle",
                ),
                timeout=10,
            )
        if heartbeat_task:
            heartbeat_task.cancel()
            await shutdown_step(
                "health heartbeat",
                lambda: asyncio.gather(heartbeat_task, return_exceptions=True),
                timeout=3,
            )
        await shutdown_step(
            "health HTTP server",
            lambda: asyncio.to_thread(stop_server, health_server),
            timeout=20,
        )
        if trim_task:
            trim_task.cancel()
            await shutdown_step(
                "temporary-file cleanup task",
                lambda: asyncio.gather(trim_task, return_exceptions=True),
                timeout=3,
            )
        if plugin_manager.client is app:
            await shutdown_step(
                "built-in feature plugins", plugin_manager.unload_all, timeout=45
            )
        await shutdown_step("voice calls", AoiCall.stop, timeout=25)
        await shutdown_step("assistant sessions", userbot.stop, timeout=20)
        if client_started:
            await shutdown_step("Telegram bot client", app.stop, timeout=20)
        if ptb.running:
            await shutdown_step("collection bot application", ptb.stop, timeout=15)
        await shutdown_step("collection bot shutdown", ptb.shutdown, timeout=15)

        for client_name in ("ddw", "backup_ddw"):
            client = getattr(aoiwaifu, client_name, None)
            if client is not None:
                await shutdown_step(
                    f"collection database client {client_name}", client.close, timeout=5
                )
        try:
            from AoiMusic.core import mongo as music_mongo

            for client_name in ("_mongo_async_", "_mongo_sync_"):
                client = getattr(music_mongo, client_name, None)
                if client is not None:
                    await shutdown_step(
                        f"music database client {client_name}", client.close, timeout=5
                    )
        except Exception as exc:
            LOGGER("Nyxa").debug(
                "Music database cleanup unavailable (%s).", type(exc).__name__
            )
        shutdown_duration = max(0.0, time.monotonic() - shutdown_started_at)
        if shutdown_failures:
            LOGGER("Nyxa").warning(
                "Shutdown cleanup finished with %d failed step(s) (trigger=%s, duration=%.1fs): %s",
                len(shutdown_failures),
                shutdown_trigger or "runtime exit",
                shutdown_duration,
                ", ".join(shutdown_failures),
            )
        else:
            LOGGER("Nyxa").info(
                "Shutdown cleanup completed (trigger=%s, duration=%.1fs).",
                shutdown_trigger or "runtime exit",
                shutdown_duration,
            )


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f"Nyxa exited with an unhandled error: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise


if __name__ == "__main__":
    main()

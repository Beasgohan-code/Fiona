"""Owner-only music controls with a short-lived confirmation wizard."""
from __future__ import annotations

import logging
import re
import secrets
import time
from collections import OrderedDict

from pyrogram import filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from aoiwaifu import OWNER_ID, app
from aoiwaifu.unit.rich_ui import edit_panel, premium_button, reply_panel, rich_card
from fiona_shared.music_control import MusicStateChanged, music_control

logger = logging.getLogger(__name__)

_PANEL_TTL = 15 * 60
_MAX_PANELS = 128
_PANELS = OrderedDict()
_CALLBACK = re.compile(r"^mctl:([a-f0-9]{12}):(on|off|confirm|back|refresh)$")


def _is_owner(user) -> bool:
    try:
        return int(OWNER_ID or 0) > 0 and int(getattr(user, "id", 0)) == int(OWNER_ID)
    except (TypeError, ValueError, OverflowError):
        return False


def _new_panel(chat_id: int, message_id: int = 0, *, step: str = "panel", expected: bool | None = None) -> str:
    now = time.monotonic()
    for key, panel in list(_PANELS.items()):
        if panel["expires"] <= now:
            _PANELS.pop(key, None)
    token = secrets.token_hex(6)
    _PANELS[token] = {"chat_id": int(chat_id), "message_id": int(message_id), "step": step,
                      "expected": expected, "expires": now + _PANEL_TTL, "busy": False}
    while len(_PANELS) > _MAX_PANELS:
        _PANELS.popitem(last=False)
    return token


def _panel_text(*, step: str = "panel", notice: str = "") -> str:
    status = "🟢 On" if music_control.enabled else "⚪ Off"
    body = f"<blockquote><b>Music</b> · {status}\n<b>Controls</b> · Owner only</blockquote>\n"
    if step == "off":
        body += "\n<b>Turn music off?</b>\nActive playback ends and the assistant disconnects. Other bot features stay online."
    elif step == "on":
        body += "\n<b>Turn music on?</b>\nThe assistant will reconnect. A valid assistant session is required."
    else:
        body += ("\nChoose an action below. Changes are saved for restarts.\n"
                 "<i>Buttons expire after 15 minutes. Open /musiccontrol again anytime.</i>")
    if notice:
        body += f"\n\n{notice}"
    return rich_card("Music control", body, "🎵")


def _panel_keyboard(token: str, step: str = "panel") -> InlineKeyboardMarkup:
    def button(label, action, style, emoji):
        return premium_button(label, emoji=emoji, style=style, callback_data=f"mctl:{token}:{action}")
    if step in {"on", "off"}:
        return InlineKeyboardMarkup([[button("Confirm", "confirm", "DANGER" if step == "off" else "SUCCESS", "CHECK_CIRCLE"),
                                      button("Back", "back", "PRIMARY", "BACK")]])
    action = "off" if music_control.enabled else "on"
    return InlineKeyboardMarkup([[button("Turn off" if action == "off" else "Turn on", action,
                                         "DANGER" if action == "off" else "SUCCESS", "STOP" if action == "off" else "PLAY"),
                                  button("Refresh", "refresh", "PRIMARY", "REFRESH")]])


async def _show_panel(message: Message, notice: str = "") -> None:
    chat_id = int(message.chat.id)
    token = _new_panel(chat_id)
    try:
        sent = await reply_panel(message, _panel_text(notice=notice), reply_markup=_panel_keyboard(token))
        message_id = int(getattr(sent, "id", 0) or 0)
        if not message_id:
            _PANELS.pop(token, None)
            return
        if token in _PANELS:
            _PANELS[token]["message_id"] = message_id
    except Exception:
        _PANELS.pop(token, None)
        raise


@app.on_message(filters.command(["musiccontrol"]))
async def music_control_command(_client, message: Message):
    if not _is_owner(getattr(message, "from_user", None)):
        return await reply_panel(message, rich_card("Music control", "Only the bot owner can control music.", "🔒"))
    args = (getattr(message, "command", None) or [])[1:]
    action = args[0].lower() if len(args) == 1 else "status" if not args else "invalid"
    if action == "status":
        return await _show_panel(message)
    if action not in {"on", "off"}:
        return await reply_panel(message, rich_card("Music control", "Use <code>/musiccontrol</code> for buttons, or <code>/musiccontrol on</code>, <code>/musiccontrol off</code>, or <code>/musiccontrol status</code>.", "🎵"))
    try:
        await music_control.set_enabled(action == "on")
    except Exception:
        logger.exception("Music control command failed to turn music %s", action)
        return await _show_panel(message, "⚠️ Couldn't change music state. Check assistant sessions and service logs, then try again.")
    detail = "Music is ready." if action == "on" else "Playback stopped and assistant sessions disconnected."
    await _show_panel(message, detail)


@app.on_callback_query(filters.regex(_CALLBACK.pattern))
async def music_control_callback(_client, query: CallbackQuery):
    if not _is_owner(getattr(query, "from_user", None)):
        return await query.answer("Only the bot owner can use these controls.", show_alert=True)
    data = getattr(query, "data", None)
    match = _CALLBACK.fullmatch(data) if isinstance(data, str) else None
    message = getattr(query, "message", None)
    if not match or message is None:
        return await query.answer("This control is unavailable. Open /musiccontrol again.", show_alert=True)
    token, action = match.groups()
    panel = _PANELS.get(token)
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    if panel is None or panel["expires"] <= time.monotonic():
        _PANELS.pop(token, None)
        return await query.answer("This panel expired. Open /musiccontrol again.", show_alert=True)
    if (panel["chat_id"] != chat_id or not panel["message_id"]
            or panel["message_id"] != getattr(message, "id", None)):
        return await query.answer("This control belongs to another panel.", show_alert=True)
    if panel["busy"]:
        return await query.answer("Please wait for the current action.", show_alert=True)
    if (action == "confirm" and panel["step"] not in {"on", "off"}) or (
        action in {"on", "off"} and panel["step"] != "panel"
    ):
        return await query.answer("This action is no longer available.", show_alert=True)
    panel["busy"] = True
    try:
        await query.answer("Applying change…" if action == "confirm" else None)
        step = "panel"
        notice = ""
        if action in {"on", "off"}:
            if music_control.enabled == (action == "on"):
                notice = "The state already changed. The panel has been refreshed."
            else:
                step = action
        elif action == "confirm":
            if music_control.enabled != panel["expected"]:
                notice = "The state changed since confirmation. Please review and try again."
            else:
                try:
                    await music_control.set_enabled(panel["step"] == "on", expected=panel["expected"])
                    notice = "✅ Music is ready." if music_control.enabled else "✅ Music stopped. Other features remain online."
                except MusicStateChanged:
                    notice = "The state changed since confirmation. Please review and try again."
                except Exception:
                    logger.exception("Music control confirmation failed to turn music %s", panel["step"])
                    notice = "⚠️ Couldn't change music state. Check assistant sessions and service logs, then retry."
        new_token = _new_panel(chat_id, panel["message_id"], step=step, expected=music_control.enabled)
        try:
            edited = await edit_panel(message, _panel_text(step=step, notice=notice), reply_markup=_panel_keyboard(new_token, step))
        except Exception:
            logger.exception("Failed to update music control panel")
            edited = False
        if edited:
            _PANELS.pop(token, None)
        else:
            logger.warning("Music control panel update failed; existing buttons remain available")
            _PANELS.pop(new_token, None)
    finally:
        if token in _PANELS:
            _PANELS[token]["busy"] = False

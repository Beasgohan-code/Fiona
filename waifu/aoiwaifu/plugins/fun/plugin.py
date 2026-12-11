"""Consent-first group reactions and a lightweight couple-of-the-day game."""
from __future__ import annotations

import hashlib
import html
import re
import secrets
import time
from collections import OrderedDict
from datetime import datetime, timezone

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from aoiwaifu.unit.rich_ui import reply_panel, rich_card, user_mention


_REQUESTED_ACTIONS = {
    "hug": ("🤗", "give you a hug", "accepted the hug"),
    "kiss": ("💞", "give you a kiss", "accepted the kiss"),
    "cuddle": ("🥰", "cuddle with you", "accepted the cuddle"),
}
_DIRECT_ACTIONS = {
    "pat": ("🤗", "gave a warm pat to"),
    "highfive": ("🙌", "high-fived"),
    "slap": ("👋", "playfully slapped"),
    "bonk": ("🔨", "playfully bonked"),
}
_MAX_RECENT_MEMBERS = 200
_MAX_TRACKED_CHATS = 1500
_MEMBER_ACTIVE_SECONDS = 7 * 24 * 60 * 60
_PENDING_REQUESTS: TTLCache[str, dict] = TTLCache(maxsize=2000, ttl=15 * 60)
_COUPLE_OF_DAY: TTLCache[tuple[int, str], tuple[int, int, str, str, int]] = TTLCache(
    maxsize=5000, ttl=24 * 60 * 60
)
_RECENT_MEMBERS: OrderedDict[int, OrderedDict[int, tuple[str, float]]] = OrderedDict()
_TARGET_RE = re.compile(r"^@[A-Za-z0-9_]{5,32}$")


def _html_mention(user_id: int, name: str) -> str:
    safe_name = html.escape(str(name or "User")[:48], quote=True)
    return f'<a href="tg://user?id={int(user_id)}">{safe_name}</a>'


def _record_member(chat_id: int, user) -> None:
    if not user or getattr(user, "is_bot", False):
        return
    try:
        uid = int(user.id)
    except (AttributeError, TypeError, ValueError):
        return
    members = _RECENT_MEMBERS.setdefault(int(chat_id), OrderedDict())
    members[uid] = (str(getattr(user, "first_name", None) or "Member")[:48], time.monotonic())
    members.move_to_end(uid)
    now = time.monotonic()
    for old_uid, (_name, last_seen) in list(members.items()):
        if now - last_seen > _MEMBER_ACTIVE_SECONDS:
            members.pop(old_uid, None)
    while len(members) > _MAX_RECENT_MEMBERS:
        members.popitem(last=False)
    _RECENT_MEMBERS.move_to_end(int(chat_id))
    while len(_RECENT_MEMBERS) > _MAX_TRACKED_CHATS:
        _RECENT_MEMBERS.popitem(last=False)


def _pick_couple(chat_id: int, members: list[tuple[int, str]]) -> tuple[int, int, str, str, int] | None:
    if len(members) < 2:
        return None
    date_key = datetime.now(timezone.utc).date().isoformat()
    cache_key = (int(chat_id), date_key)
    cached = _COUPLE_OF_DAY.get(cache_key)
    member_by_id = {int(uid): str(name) for uid, name in members}
    if cached and cached[0] in member_by_id and cached[1] in member_by_id:
        return (cached[0], cached[1], member_by_id[cached[0]], member_by_id[cached[1]], cached[4])
    seed = hashlib.sha256(f"{chat_id}:{date_key}".encode("utf-8")).digest()
    ordered = sorted(member_by_id.items())
    first_index = int.from_bytes(seed[:8], "big") % len(ordered)
    first_id, first_name = ordered[first_index]
    remaining = ordered[:first_index] + ordered[first_index + 1 :]
    second_index = int.from_bytes(seed[8:16], "big") % len(remaining)
    second_id, second_name = remaining[second_index]
    # Keep the score playful rather than presenting it as a real compatibility test.
    compatibility = 50 + int.from_bytes(seed[16:18], "big") % 51
    pair = (first_id, second_id, first_name, second_name, compatibility)
    _COUPLE_OF_DAY[cache_key] = pair
    return pair


async def _resolve_target(client, message: Message, args: list[str]):
    reply = getattr(message, "reply_to_message", None)
    target = getattr(reply, "from_user", None)
    if target is not None:
        return target
    if not args:
        return None
    raw = args[0].strip()
    if not _TARGET_RE.fullmatch(raw):
        return None
    try:
        target = await client.get_users(raw)
        member = await client.get_chat_member(message.chat.id, target.id)
    except Exception:
        return None
    status = getattr(getattr(member, "status", None), "value", getattr(member, "status", None))
    if str(status).casefold() in {"left", "kicked", "banned"}:
        return None
    return target


async def _send_action_request(client, message: Message, action: str, args: list[str]) -> None:
    sender = getattr(message, "from_user", None)
    target = await _resolve_target(client, message, args)
    if sender is None or target is None:
        await reply_panel(
            message,
            rich_card(
                "Fun reactions",
                f"Reply to a group member or use <code>/{action} @username</code>.",
                "💌",
            ),
        )
        return
    if getattr(sender, "is_bot", False) or getattr(target, "is_bot", False):
        await reply_panel(message, rich_card("Fun reactions", "Choose two real group members for this action.", "⚠️"))
        return
    if int(sender.id) == int(target.id):
        await reply_panel(message, rich_card("Fun reactions", "You can't send this request to yourself.", "⚠️"))
        return

    token = secrets.token_hex(6)
    emoji, request_text, accepted_text = _REQUESTED_ACTIONS[action]
    _PENDING_REQUESTS[token] = {
        "chat_id": int(message.chat.id),
        "sender_id": int(sender.id),
        "sender_name": str(getattr(sender, "first_name", None) or "Member")[:48],
        "target_id": int(target.id),
        "target_name": str(getattr(target, "first_name", None) or "Member")[:48],
        "action": action,
        "emoji": emoji,
        "request_text": request_text,
        "accepted_text": accepted_text,
    }
    markup = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("Accept", callback_data=f"fun:{token}:accept"),
            InlineKeyboardButton("No thanks", callback_data=f"fun:{token}:decline"),
        ]]
    )
    text = (
        f"{emoji} {_html_mention(target.id, target.first_name)} — "
        f"{_html_mention(sender.id, sender.first_name)} would like to {request_text}.\n"
        "Accept only if you want to."
    )
    try:
        sent = await message.reply_text(text, parse_mode="html", reply_markup=markup)
        request = _PENDING_REQUESTS.get(token)
        if request is not None:
            request["message_id"] = int(getattr(sent, "id", 0) or 0)
            _PENDING_REQUESTS[token] = request
    except Exception:
        _PENDING_REQUESTS.pop(token, None)
        await reply_panel(message, rich_card("Fun reactions", "I couldn't send that request. Please try again.", "⚠️"))


@Client.on_message(filters.command(["hug", "kiss", "cuddle"]) & filters.group)
async def social_request_command(client, message: Message) -> None:
    """Ask a group member for a friendly, explicitly accepted interaction."""
    command = (getattr(message, "command", None) or [""])[0].lower()
    if command not in _REQUESTED_ACTIONS:
        return
    await _send_action_request(client, message, command, (message.command or [])[1:])


@Client.on_callback_query(filters.regex(r"^fun:[a-f0-9]{12}:(accept|decline)$"))
async def social_request_callback(_client, query: CallbackQuery) -> None:
    match = query.matches[0] if getattr(query, "matches", None) else None
    if match is None or not getattr(query, "message", None):
        return await query.answer("This request is no longer available.", show_alert=True)
    token = query.data.split(":", 2)[1]
    request = _PENDING_REQUESTS.get(token)
    if request is None:
        return await query.answer("This request expired. Ask again if you still want to.", show_alert=True)
    if int(query.from_user.id) != request["target_id"]:
        return await query.answer("Only the person this was sent to can respond.", show_alert=True)
    if int(query.message.chat.id) != request["chat_id"]:
        return await query.answer("This button belongs to another chat.", show_alert=True)

    _PENDING_REQUESTS.pop(token, None)
    action = match.group(2)
    sender = _html_mention(request["sender_id"], request["sender_name"])
    target = _html_mention(request["target_id"], request["target_name"])
    if action == "accept":
        text = f"{request['emoji']} {target} {html.escape(request['accepted_text'])} from {sender}!"
        answer = "Accepted 💛"
    else:
        text = f"{request['emoji']} {target} declined the request from {sender}. No worries!"
        answer = "No problem."
    try:
        await query.message.edit_text(text, parse_mode="html", reply_markup=None)
    except Exception:
        pass
    await query.answer(answer)


@Client.on_message(filters.command(["pat", "highfive", "slap", "bonk"]) & filters.group)
async def direct_reaction_command(client, message: Message) -> None:
    """Send a lighthearted non-romantic reaction to a replied-to or named member."""
    action = (getattr(message, "command", None) or [""])[0].lower()
    if action not in _DIRECT_ACTIONS:
        return
    target = await _resolve_target(client, message, (message.command or [])[1:])
    sender = getattr(message, "from_user", None)
    if sender is None or target is None:
        return await reply_panel(
            message,
            rich_card("Fun reactions", f"Reply to a group member or use <code>/{action} @username</code>.", "🎉"),
        )
    if getattr(sender, "is_bot", False) or getattr(target, "is_bot", False) or int(sender.id) == int(target.id):
        return await reply_panel(message, rich_card("Fun reactions", "Choose another human group member.", "⚠️"))
    emoji, verb = _DIRECT_ACTIONS[action]
    text = f"{emoji} {_html_mention(sender.id, sender.first_name)} {verb} {_html_mention(target.id, target.first_name)}!"
    await message.reply_text(text, parse_mode="html")


@Client.on_message(filters.command(["couple"]) & filters.group)
async def couple_command(client, message: Message) -> None:
    """Show a lightweight daily pair from members recently active in this group."""
    sender = getattr(message, "from_user", None)
    if sender is None or getattr(sender, "is_bot", False):
        return
    chat_id = int(message.chat.id)
    _record_member(chat_id, sender)
    if len((message.command or [])) > 1:
        target = await _resolve_target(client, message, (message.command or [])[1:])
        if target is None or getattr(target, "is_bot", False) or int(target.id) == int(sender.id):
            return await reply_panel(
                message,
                rich_card("Couple of the day", "Reply to another member or use <code>/couple @username</code>.", "💞"),
            )
        pair = (int(sender.id), int(target.id), str(sender.first_name or "Member"), str(target.first_name or "Member"), 50)
    else:
        members = _RECENT_MEMBERS.get(chat_id, OrderedDict())
        candidates = [(uid, name) for uid, (name, _seen) in members.items()]
        pair = _pick_couple(chat_id, candidates)
        if pair is None:
            return await reply_panel(
                message,
                rich_card(
                    "Couple of the day",
                    "I need at least two active group members. Ask a few people to say hello, then try again.",
                    "💞",
                ),
            )
    first_id, second_id, first_name, second_name, compatibility = pair
    body = (
        f"{_html_mention(first_id, first_name)} <b>×</b> {_html_mention(second_id, second_name)}\n"
        f"Compatibility: <code>{compatibility}%</code>\n"
        "Just a playful group pairing — not a real compatibility test."
    )
    await reply_panel(message, rich_card("Couple of the day", body, "💞"))


@Client.on_message(filters.group & filters.text, group=30)
async def observe_active_members(_client, message: Message) -> None:
    """Keep a bounded, short-lived list of active human members for /couple."""
    text = getattr(message, "text", None) or ""
    if text.startswith("/"):
        return
    chat = getattr(message, "chat", None)
    user = getattr(message, "from_user", None)
    if chat is not None and user is not None:
        _record_member(int(chat.id), user)


async def shutdown(_client=None) -> None:
    """Forget expiring fun requests and transient member observations on stop."""
    _PENDING_REQUESTS.clear()
    _COUPLE_OF_DAY.clear()
    _RECENT_MEMBERS.clear()

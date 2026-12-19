"""Consent-first group reactions and a lightweight couple-of-the-day game."""
from __future__ import annotations

import hashlib
import html
import re
import secrets
import time
from collections import OrderedDict
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from aoiwaifu.unit.rich_ui import (
    edit_panel,
    _native_caption,
    _plain_text,
    premium_text,
    premium_button,
    reply_panel,
    reply_media_panel,
    rich_card,
    rich_progress_bar,
    rich_showcase_panel,
)
from fiona_shared.replies import fetch_replied_message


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
    "kickk": ("🦵", "playfully kicked"),
    "poke": ("👉", "playfully poked"),
    "wave": ("👋", "waved hello to"),
}
# Public reaction image links used by Nobara; unavailable media falls back to text.
_REACTION_IMAGES = {
    "pat": ("https://telegra.ph/file/c7bdefb24ec556e62313b.jpg", "https://telegra.ph/file/115aabb36802273b61452.jpg"),
    "slap": ("https://telegra.ph/file/b36d571ffa6429dbca442.jpg", "https://telegra.ph/file/2429404d2fc99bb806916.jpg"),
}
# Nobara's SFW category commands. /kill and /waifu already belong to Fiona.
_IMAGE_CATEGORIES = {
    "waifus": "waifu", "neko": "neko", "shinobu": "shinobu", "megumin": "megumin",
    "bully": "bully", "cry": "cry", "awoo": "awoo", "lick": "lick", "smug": "smug",
    "yeet": "yeet", "blush": "blush", "smile": "smile", "handhold": "handhold",
    "nom": "nom", "bite": "bite", "glomp": "glomp", "happy": "happy",
    "wink": "wink", "dance": "dance", "cringe": "cringe",
}
_ACTION_CATEGORIES = {"hug": "hug", "kiss": "kiss", "cuddle": "cuddle", "pat": "pat",
                      "slap": "slap", "kickk": "kick", "highfive": "highfive",
                      "bonk": "bonk", "poke": "poke", "wave": "wave"}


async def _reaction_media(category: str) -> str | None:
    """Get a public SFW GIF or image without sending chat/user data to the provider."""
    if category not in set(_IMAGE_CATEGORIES.values()) | set(_ACTION_CATEGORIES.values()):
        return None
    try:
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=False) as client:
            response = await client.get(f"https://api.waifu.pics/sfw/{category}")
            response.raise_for_status()
            url = response.json().get("url")
        if not isinstance(url, str) or len(url) > 512:
            return None
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.hostname != "i.waifu.pics" or parts.port is not None
                or parts.username is not None or parts.password is not None or parts.query or parts.fragment
                or not parts.path.lower().endswith((".gif", ".jpg", ".jpeg", ".png", ".webp"))):
            return None
        return url
    except Exception:
        return None


async def _send_reaction_media(message, category: str, caption: str) -> bool:
    media = await _reaction_media(category)
    if not media:
        return False
    try:
        if media.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            # Rich photo messages can drop their captions on some Telegram clients.
            # Send native photo+caption instead of a bare Richgram image.
            native = _native_caption(premium_text(caption))
            try:
                await message.reply_photo(photo=media, caption=native, parse_mode=ParseMode.HTML)
            except Exception:
                await message.reply_photo(photo=media, caption=_plain_text(native), parse_mode=ParseMode.DISABLED)
        else:
            await reply_media_panel(message, media, caption)
        return True
    except Exception:
        return False


_MAX_RECENT_MEMBERS = 200
_MAX_TRACKED_CHATS = 1500
_MEMBER_ACTIVE_SECONDS = 7 * 24 * 60 * 60
_REQUEST_TTL_SECONDS = 15 * 60
_PENDING_REQUESTS: TTLCache[str, dict] = TTLCache(maxsize=2000, ttl=_REQUEST_TTL_SECONDS)
_COUPLE_OF_DAY: TTLCache[tuple[int, str], tuple[int, int, str, str, int]] = TTLCache(
    maxsize=5000, ttl=24 * 60 * 60
)
_PERSONAL_COUPLES: TTLCache[tuple[int, int, str], tuple[int, int, str, str, int]] = TTLCache(
    maxsize=5000, ttl=24 * 60 * 60
)
_RECENT_MEMBERS: OrderedDict[int, OrderedDict[int, tuple[str, float]]] = OrderedDict()
_TARGET_RE = re.compile(r"^@[A-Za-z0-9_]{5,32}$")
_SOCIAL_CALLBACK_RE = re.compile(r"^fun:([a-f0-9]{12}):(accept|decline|cancel)$")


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


def _compatibility_score(chat_id: int, first_id: int, second_id: int, date_key: str | None = None) -> int:
    date_key = date_key or datetime.now(timezone.utc).date().isoformat()
    low_id, high_id = sorted((int(first_id), int(second_id)))
    seed = hashlib.sha256(f"{chat_id}:{date_key}:{low_id}:{high_id}".encode("utf-8")).digest()
    return 50 + int.from_bytes(seed[:2], "big") % 51


def _pick_couple(chat_id: int, members: list[tuple[int, str]]) -> tuple[int, int, str, str, int] | None:
    date_key = datetime.now(timezone.utc).date().isoformat()
    cache_key = (int(chat_id), date_key)
    cached = _COUPLE_OF_DAY.get(cache_key)
    member_by_id = {int(uid): str(name) for uid, name in members}
    if cached:
        return cached
    if len(member_by_id) < 2:
        return None
    seed = hashlib.sha256(f"{chat_id}:{date_key}".encode("utf-8")).digest()
    ordered = sorted(member_by_id.items())
    first_index = int.from_bytes(seed[:8], "big") % len(ordered)
    first_id, first_name = ordered[first_index]
    remaining = ordered[:first_index] + ordered[first_index + 1 :]
    second_index = int.from_bytes(seed[8:16], "big") % len(remaining)
    second_id, second_name = remaining[second_index]
    # Keep the score playful rather than presenting it as a real compatibility test.
    compatibility = _compatibility_score(chat_id, first_id, second_id, date_key)
    pair = (first_id, second_id, first_name, second_name, compatibility)
    _COUPLE_OF_DAY[cache_key] = pair
    return pair


async def _resolve_target(client, message: Message, args: list[str]):
    reply = await fetch_replied_message(client, message)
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


def _request_card(request: dict) -> str:
    sender = _html_mention(request["sender_id"], request["sender_name"])
    target = _html_mention(request["target_id"], request["target_name"])
    body = (
        f"<blockquote><b>To</b> · {target}\n<b>From</b> · {sender}\n\n"
        f"{sender} would like to {html.escape(request['request_text'])}.</blockquote>\n"
        "<aside><b>Your choice, your comfort.</b> Accept only if you want to; passing is always okay.</aside>\n"
        f"<i>Only the recipient can respond · this invite expires in {_REQUEST_TTL_SECONDS // 60} minutes.</i>"
    )
    return rich_showcase_panel(f"{request['action'].title()} invitation", body, request["emoji"])


def _request_result_card(request: dict, accepted: bool) -> str:
    sender = _html_mention(request["sender_id"], request["sender_name"])
    target = _html_mention(request["target_id"], request["target_name"])
    if accepted:
        title = f"{request['action'].title()} accepted"
        detail = html.escape(request["accepted_text"])
        body = (
            f"<blockquote>{target} <b>{detail}</b> from {sender}.</blockquote>\n"
            "<aside>A clear, mutual moment — keep it kind. 💛</aside>"
        )
    else:
        title = "A gentle no"
        body = (
            f"<blockquote>{target} passed on the {html.escape(request['action'])} request from {sender}.</blockquote>\n"
            "<aside>No pressure. Thanks for being clear. 💛</aside>"
        )
    return rich_showcase_panel(title, body, request["emoji"])


def _request_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            premium_button(
                "Accept",
                emoji="CHECK_CIRCLE",
                style="SUCCESS",
                callback_data=f"fun:{token}:accept",
            ),
            premium_button(
                "Pass",
                emoji="CLOSE",
                style="DANGER",
                callback_data=f"fun:{token}:decline",
            ),
        ], [
            premium_button("Withdraw invitation", emoji="CLOSE", style="DANGER", callback_data=f"fun:{token}:cancel"),
        ]]
    )


async def _send_action_request(client, message: Message, action: str, args: list[str]) -> None:
    sender = getattr(message, "from_user", None)
    target = await _resolve_target(client, message, args)
    if sender is None or target is None:
        await reply_panel(
            message,
            rich_showcase_panel(
                "A little kindness",
                f"Reply to a group member with <code>/{action}</code>, or use <code>/{action} @username</code>.",
                "💌",
            ),
        )
        return
    if getattr(sender, "is_bot", False) or getattr(target, "is_bot", False):
        await reply_panel(
            message,
            rich_showcase_panel("Human connection only", "Choose two real group members for this action.", "⚠️"),
        )
        return
    if int(sender.id) == int(target.id):
        await reply_panel(
            message,
            rich_showcase_panel("Send kindness outward", "Choose another member for this request.", "💛"),
        )
        return

    token = secrets.token_hex(6)
    emoji, request_text, accepted_text = _REQUESTED_ACTIONS[action]
    request = {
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
    _PENDING_REQUESTS[token] = request
    try:
        sent = await reply_panel(
            message,
            _request_card(request),
            reply_markup=_request_keyboard(token),
        )
        request = _PENDING_REQUESTS.get(token)
        if request is not None:
            request["message_id"] = int(getattr(sent, "id", 0) or 0)
            _PENDING_REQUESTS[token] = request
    except Exception:
        _PENDING_REQUESTS.pop(token, None)
        await reply_panel(
            message,
            rich_showcase_panel("Fun reactions", "I couldn't send that request. Please try again.", "⚠️"),
        )


@Client.on_message(filters.command(["hug", "kiss", "cuddle"]) & filters.group)
async def social_request_command(client, message: Message) -> None:
    """Ask a group member for a friendly, explicitly accepted interaction."""
    command = (getattr(message, "command", None) or [""])[0].lower()
    if command not in _REQUESTED_ACTIONS:
        return
    await _send_action_request(client, message, command, (message.command or [])[1:])


@Client.on_callback_query(filters.regex(_SOCIAL_CALLBACK_RE.pattern))
async def social_request_callback(_client, query: CallbackQuery) -> None:
    # Parse our own payload: other filters can populate query.matches with a
    # different regex, and the original registered pattern had only one group.
    data = getattr(query, "data", None)
    if isinstance(data, bytes):
        try:
            data = data.decode("ascii")
        except UnicodeDecodeError:
            data = None
    match = _SOCIAL_CALLBACK_RE.fullmatch(data) if isinstance(data, str) else None
    if match is None or not getattr(query, "message", None):
        return await query.answer("This request is no longer available.", show_alert=True)
    token, decision = match.groups()
    request = _PENDING_REQUESTS.get(token)
    if request is None:
        return await query.answer("This request expired. Ask again if you still want to.", show_alert=True)
    user_id = getattr(getattr(query, "from_user", None), "id", None)
    if decision == "cancel":
        if user_id != request["sender_id"]:
            return await query.answer("Only the sender can withdraw this invitation.", show_alert=True)
    elif user_id != request["target_id"]:
        return await query.answer("Only the person this was sent to can respond.", show_alert=True)
    chat_id = getattr(getattr(query.message, "chat", None), "id", None)
    if chat_id != request["chat_id"]:
        return await query.answer("This button belongs to another chat.", show_alert=True)
    message_id = getattr(query.message, "id", None)
    if request.get("message_id") and message_id != request["message_id"]:
        return await query.answer("This button belongs to another invitation.", show_alert=True)

    _PENDING_REQUESTS.pop(token, None)
    accepted = decision == "accept"
    if decision == "cancel":
        result = rich_showcase_panel("Invitation withdrawn", "<aside>The sender withdrew this invitation. No response is needed.</aside>", "💌")
    else:
        result = _request_result_card(request, accepted)
    try:
        await edit_panel(query.message, result, reply_markup=None)
    except Exception:
        pass
    await query.answer("Invitation withdrawn." if decision == "cancel" else ("Accepted 💛" if accepted else "No problem."))
    if accepted:
        await _send_reaction_media(query.message, _ACTION_CATEGORIES[request["action"]], _request_result_card(request, True))


@Client.on_message(filters.command(["pat", "highfive", "slap", "bonk", "kickk", "poke", "wave"]) & filters.group)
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
    body = (
        f"<blockquote>{_html_mention(sender.id, sender.first_name)} "
        f"{html.escape(verb)} {_html_mention(target.id, target.first_name)}!</blockquote>\n"
        "<aside>A lighthearted group reaction — keep it friendly.</aside>"
    )
    card = rich_showcase_panel(f"{action.title()} moment", body, emoji)
    if await _send_reaction_media(message, _ACTION_CATEGORIES[action], card):
        return
    images = _REACTION_IMAGES.get(action)
    if images:
        try:
            photo = secrets.choice(images)
            native = _native_caption(premium_text(card))
            try:
                return await message.reply_photo(photo=photo, caption=native, parse_mode=ParseMode.HTML)
            except Exception:
                return await message.reply_photo(photo=photo, caption=_plain_text(native), parse_mode=ParseMode.DISABLED)
        except Exception:
            # An external host or Telegram can reject an image; the action still works.
            pass
    await reply_panel(message, card)


@Client.on_message(filters.command([
    "waifus", "neko", "shinobu", "megumin", "bully", "cry", "awoo", "lick", "smug",
    "yeet", "blush", "smile", "handhold", "nom", "bite", "glomp", "happy", "wink", "dance", "cringe",
]))
async def fun_image_command(_client, message: Message) -> None:
    """Nobara-style SFW image and GIF categories in private chats or groups."""
    action = (getattr(message, "command", None) or [""])[0].lower()
    category = _IMAGE_CATEGORIES.get(action)
    if not category:
        return
    card = rich_showcase_panel(f"{action.title()} moment", "<i>A little anime reaction for you.</i>", "✨")
    if not await _send_reaction_media(message, category, card):
        await reply_panel(message, rich_card("Fun reactions", "The image service is unavailable right now. Please try again later.", "⚠️"))


def _couple_card(pair: tuple[int, int, str, str, int], *, daily: bool) -> str:
    first_id, second_id, first_name, second_name, compatibility = pair
    title = "Couple of the day" if daily else "Your playful pairing"
    mode = "Today's group duo" if daily else "Your chosen duo"
    body = (
        f"<blockquote><b>{mode}</b>\n"
        f"{_html_mention(first_id, first_name)} <b>×</b> {_html_mention(second_id, second_name)}</blockquote>\n"
        f"<b>Playful match meter</b> · <code>{compatibility}%</code>\n"
        f"{rich_progress_bar(compatibility, 100, width=10)}\n"
        "<i>Just a game — this isn't a real compatibility or relationship test.</i>"
    )
    return rich_showcase_panel(title, body, "💞")


@Client.on_message(filters.command(["couple"]) & filters.group)
async def couple_command(client, message: Message) -> None:
    """Show today's playful pair, or pair the caller with a replied-to member."""
    sender = getattr(message, "from_user", None)
    if sender is None or getattr(sender, "is_bot", False):
        return
    chat_id = int(message.chat.id)
    _record_member(chat_id, sender)
    args = (message.command or [])[1:]
    reply_header = getattr(message, "reply_to", None)
    has_reply = bool(
        getattr(message, "reply_to_message", None)
        or getattr(message, "reply_to_message_id", None)
        or getattr(reply_header, "reply_to_msg_id", None)
    )

    if args or has_reply:
        target = await _resolve_target(client, message, args)
        if target is None or getattr(target, "is_bot", False) or int(target.id) == int(sender.id):
            return await reply_panel(
                message,
                rich_showcase_panel(
                    "Choose your duo",
                    "Reply to another group member, or use <code>/couple @username</code>.",
                    "💞",
                ),
            )
        _record_member(chat_id, target)
        pair = (
            int(sender.id),
            int(target.id),
            str(getattr(sender, "first_name", None) or "Member"),
            str(getattr(target, "first_name", None) or "Member"),
            _compatibility_score(chat_id, sender.id, target.id),
        )
        return await reply_panel(message, _couple_card(pair, daily=False))

    members = _RECENT_MEMBERS.get(chat_id, OrderedDict())
    candidates = [(uid, name) for uid, (name, _seen) in members.items()]
    pair = _pick_couple(chat_id, candidates)
    if pair is None:
        return await reply_panel(
            message,
            rich_showcase_panel(
                "Couple of the day",
                "I need at least two recently active members. Ask a few people to say hello, then try again.\n"
                "Or reply to one member with <code>/couple</code>.",
                "💞",
            ),
        )
    await reply_panel(message, _couple_card(pair, daily=True))


@Client.on_message(filters.command(["mycouple"]) & filters.group)
async def personal_daily_couple(client, message: Message) -> None:
    """Pick a playful daily partner from recently active members, without replacing /waifu."""
    sender = getattr(message, "from_user", None)
    if sender is None or getattr(sender, "is_bot", False):
        return
    chat_id = int(message.chat.id)
    _record_member(chat_id, sender)
    date_key = datetime.now(timezone.utc).date().isoformat()
    cache_key = (chat_id, int(sender.id), date_key)
    cached = _PERSONAL_COUPLES.get(cache_key)
    if cached:
        return await reply_panel(message, _couple_card(cached, daily=False))
    members = _RECENT_MEMBERS.get(chat_id, OrderedDict())
    candidates = sorted((uid, name) for uid, (name, _seen) in members.items() if uid != int(sender.id))
    if not candidates:
        return await reply_panel(message, rich_showcase_panel(
            "Your daily duo",
            "I need another recently active member first. Or reply to someone with <code>/couple</code>.",
            "💞",
        ))
    seed = hashlib.sha256(f"personal:{chat_id}:{sender.id}:{date_key}".encode()).digest()
    target_id, target_name = candidates[int.from_bytes(seed[:8], "big") % len(candidates)]
    pair = (int(sender.id), target_id, str(getattr(sender, "first_name", None) or "Member"),
            target_name, _compatibility_score(chat_id, sender.id, target_id, date_key))
    _PERSONAL_COUPLES[cache_key] = pair
    await reply_panel(message, _couple_card(pair, daily=False))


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
    _PERSONAL_COUPLES.clear()
    _RECENT_MEMBERS.clear()

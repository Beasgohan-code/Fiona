"""
Welcome, Goodbye, Welcome-Mute & Join Requests management module for AoiMusic.
Uses cbgram 3.1.9 + Motor MongoDB + Musiciconis premium emojis.
"""

from __future__ import annotations

import html
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import (
    CallbackQuery,
    ChatJoinRequest,
    ChatMemberUpdated,
    ChatPermissions,
    InlineKeyboardMarkup,
    Message,
)

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.manage_db import (
    get_chat_settings,
    get_welcome,
    set_chat_setting,
    update_welcome,
)
from AoiMusic.utils.manage_helpers import (
    NO_PREVIEW,
    check_admin_and_bot,
    esc,
    fetch_replied_message,
    has_admin_perm,
    mgmt_reply,
    user_mention,
)
from AoiMusic.utils.premium_emoji import pbtn, pe

__MODULE__ = "Welcome"
__HELP__ = f"""
{pe('USERS_GROUP')} <b>ᴡᴇʟᴄᴏᴍᴇ, ɢᴏᴏᴅʙʏᴇ &amp; ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛs</b>

<code>/welcome</code> — Show status and preview; add <code>on</code> or <code>off</code> to toggle
<code>/goodbye</code> — Show status and preview; add <code>on</code> or <code>off</code> to toggle
<code>/setwelcome</code> or <code>.setwelcome</code> — Set text, or reply to a message to copy its text/caption and photo/video/GIF/document
<code>/setgoodbye</code> — Same reply-or-text setup for members who leave
<code>/resetwelcome</code> / <code>/resetgoodbye</code> — Restore the default template
<code>/cleanwelcome</code> &lt;on|off&gt; / <code>/cleangoodbye</code> &lt;on|off&gt; — Delete the previous greeting of that type
<code>/cleanservice</code> &lt;on|off&gt; — Delete Telegram join/leave service messages
<code>/welcomemute</code> &lt;on|off&gt; — Mute new members until they tap Verify
<code>/joinrequest</code> &lt;on|off&gt; — Send Approve/Dismiss buttons for join requests

<b>Fillings:</b> <code>{{first}}</code> <code>{{last}}</code> <code>{{fullname}}</code> <code>{{username}}</code> <code>{{mention}}</code> <code>{{id}}</code> <code>{{chatname}}</code> <code>{{count}}</code> <code>{{chatid}}</code> <code>{{botuser}}</code>
<b>Buttons:</b> <code>[Label](buttonurl://https://link.com)</code>; append <code>:same</code> to keep buttons on one row. Optional styles: <code>:primary</code>, <code>:success</code>, <code>:danger</code>. Add <code>:CUSTOM_EMOJI_ID</code> to a URL for a button icon; use <code>buttonurl://disabled</code> for a “not available yet” button.
<b>Permissions:</b> Only admins with <code>can_change_info</code> can change welcome/goodbye settings.

Also: <code>/setrules</code>, <code>/rules</code>, <code>/botperms</code>
"""

DEFAULT_WELCOME = (
    f"<blockquote>{pe('SPARKLES_AI')} <b>ᴡᴇʟᴄᴏᴍᴇ {{mention}}!</b>\n"
    f"{pe('USERS_GROUP')} <b>ɢʀᴏᴜᴘ:</b> {{chatname}}\n"
    f"{pe('INFO')} <b>ɪᴅ:</b> <code>{{id}}</code></blockquote>"
)
DEFAULT_GOODBYE = f"<blockquote>{pe('LOGOUT_EXIT')} <b>{{first}}</b> ʟᴇғᴛ <b>{{chatname}}</b>.</blockquote>"

UNMUTE_PERMS = ChatPermissions(
    can_send_messages=True,
    can_send_media_messages=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
    can_invite_users=True,
)


_BOT_USER_LABEL: str | None = None
_WELCOME_PREFIXES = ["/", "."]


def _format_tpl(
    tpl: str,
    user,
    chat_title: str,
    *,
    chat_id: int | str | None = None,
    count: int | str | None = None,
    botuser: str | None = None,
) -> str:
    """Fill welcome variables in one pass so user text cannot trigger replacements."""
    first = getattr(user, "first_name", None) or "User"
    last = getattr(user, "last_name", None) or ""
    fullname = f"{first} {last}".strip() or "User"
    user_id = getattr(user, "id", None)
    mention = user_mention(user) if user_id else esc(fullname)
    username = getattr(user, "username", None)
    values = {
        "first": esc(first),
        "last": esc(last),
        "fullname": esc(fullname),
        "username": f"@{esc(username)}" if username else mention,
        "mention": mention,
        "id": esc(user_id if user_id is not None else ""),
        "chatname": esc(chat_title or "this group"),
        "count": esc(count if count is not None else "unknown"),
        "chatid": esc(chat_id if chat_id is not None else ""),
        "botuser": esc(botuser or "bot"),
    }
    pattern = re.compile(r"\{(first|last|fullname|username|mention|id|chatname|count|chatid|botuser)\}")
    return pattern.sub(lambda match: values[match.group(1)], str(tpl or ""))


def _parse_welcome_buttons(text: str) -> tuple[str, InlineKeyboardMarkup | None]:
    """Parse safe URL buttons and their :same/:style/custom-emoji suffixes."""
    pattern = re.compile(
        r"\[([^]\r\n]{1,160})\]\(buttonurl://([^\r\n)]{1,2048})\)"
        r"(?P<outside>(?::(?:same|primary|success|danger))*)",
        re.IGNORECASE,
    )
    rows = []
    button_count = 0

    def replace(match):
        nonlocal button_count
        raw_label = match.group(1).strip()
        target = match.group(2).strip() + match.group("outside")
        label_style = None
        label_same = False

        def strip_options(value):
            nonlocal label_style, label_same
            while True:
                suffix = re.search(r":(same|primary|success|danger)$", value, re.IGNORECASE)
                if suffix is None:
                    return value.strip()
                option = suffix.group(1).casefold()
                value = value[:suffix.start()]
                if option == "same":
                    label_same = True
                else:
                    label_style = option.upper()

        raw_label = strip_options(raw_label)
        style = label_style
        same = label_same
        emoji_id = None
        # Style and row suffixes can appear before or after the custom emoji ID.
        while True:
            target = target.strip()
            icon = re.search(r":(\d{15,22})$", target)
            if icon is not None:
                emoji_id = icon.group(1)
                target = target[:icon.start()]
                continue
            suffix = re.search(r":(same|primary|success|danger)$", target, re.IGNORECASE)
            if suffix is None:
                break
            option = suffix.group(1).casefold()
            target = target[:suffix.start()]
            if option == "same":
                same = True
            else:
                style = style or option.upper()

        label = html.unescape(re.sub(r"<[^>]*>", "", raw_label)).strip()[:64]
        if not label:
            label = "Open"
        disabled = target.casefold() == "disabled"
        valid_url = False
        if not disabled and target and len(target) <= 2048 and not any(
            char.isspace() or ord(char) < 32 or 0x7F <= ord(char) <= 0x9F
            for char in target
        ):
            try:
                parsed = urlsplit(target)
                valid_url = (
                    parsed.scheme.casefold() in {"http", "https"}
                    and bool(parsed.hostname)
                    and parsed.username is None
                    and parsed.password is None
                )
            except ValueError:
                valid_url = False
        if not disabled and not valid_url:
            return html.escape(label)
        if button_count >= 100:
            return html.escape(label)
        try:
            if disabled:
                button = pbtn(
                    label,
                    emoji=emoji_id,
                    style=style or "DANGER",
                    callback_data="mgmt:welcome:disabled",
                )
            else:
                button = pbtn(label, emoji=emoji_id, style=style, url=target)
        except Exception:
            return html.escape(label)

        if not rows or not same or len(rows[-1]) >= 8:
            rows.append([])
        rows[-1].append(button)
        button_count += 1
        return ""

    rendered = pattern.sub(replace, str(text or ""))
    rendered = re.sub(r"[ \t]+\n", "\n", rendered)
    rendered = re.sub(r"\n{3,}", "\n\n", rendered).strip()
    markup = InlineKeyboardMarkup(rows) if rows else None
    return rendered, markup


def _merge_keyboards(*keyboards) -> InlineKeyboardMarkup | None:
    rows = []
    for keyboard in keyboards:
        rows.extend(getattr(keyboard, "inline_keyboard", None) or ())
    return InlineKeyboardMarkup(rows) if rows else None


async def _template_context(client, chat_id: int, chat) -> tuple[int | str, str]:
    """Resolve group member count and this bot's display handle for fillings."""
    global _BOT_USER_LABEL
    try:
        count = int(await client.get_chat_members_count(chat_id))
    except Exception:
        count = getattr(chat, "members_count", None) or "unknown"
    if _BOT_USER_LABEL is None:
        bot = getattr(client, "me", None)
        if bot is None:
            try:
                bot = await client.get_me()
            except Exception:
                bot = None
        username = getattr(bot, "username", None) if bot else None
        _BOT_USER_LABEL = f"@{username}" if username else (getattr(bot, "first_name", None) or "bot")
    return count, _BOT_USER_LABEL


def _extract_media(msg) -> dict | None:
    """Serialize a replied message's media as {type, file_id} for the welcome."""
    if msg is None:
        return None
    for attr, media_type in (("photo", "photo"), ("video", "video"), ("animation", "animation"), ("document", "document")):
        media = getattr(msg, attr, None)
        file_id = getattr(media, "file_id", None) if media else None
        if file_id:
            return {"type": media_type, "file_id": file_id}
    return None


def _message_body(message) -> str:
    return str(getattr(message, "text", None) or getattr(message, "caption", None) or "")


def _command_payload(message) -> str:
    parts = _message_body(message).split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


async def _send_template_message(
    client,
    chat_id: int,
    user,
    chat_title: str,
    template: str,
    *,
    chat_id_value: int,
    count: int | str,
    botuser: str,
    media: dict | None = None,
    has_custom_text: bool = True,
    reply_to_message_id: int | None = None,
    extra_markup=None,
):
    """Render a greeting with safe fillings, button markup, and optional media."""
    rendered = _format_tpl(
        template,
        user,
        chat_title,
        chat_id=chat_id_value,
        count=count,
        botuser=botuser,
    )
    rendered, button_markup = _parse_welcome_buttons(rendered)
    markup = _merge_keyboards(extra_markup, button_markup)
    media = media if isinstance(media, dict) else {}
    file_id = media.get("file_id")
    sender_name = {
        "photo": "send_photo",
        "video": "send_video",
        "animation": "send_animation",
        "document": "send_document",
    }.get(media.get("type"))
    sender = getattr(client, sender_name, None) if sender_name else None
    reply_kwargs = {"reply_to_message_id": reply_to_message_id} if reply_to_message_id else {}
    if sender and file_id:
        try:
            return await sender(
                chat_id,
                file_id,
                caption=rendered if has_custom_text else None,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
                **reply_kwargs,
            )
        except Exception:
            # If the saved file_id is stale, preserve the greeting as text.
            pass
    return await client.send_message(
        chat_id,
        rendered or " ",
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
        link_preview_options=NO_PREVIEW,
        **reply_kwargs,
    )


async def _send_template_preview(client, message: Message, welcome: dict, kind: str):
    chat_id = message.chat.id
    user = message.from_user or SimpleNamespace(
        id=None, first_name="Admin", last_name="", username=None
    )
    count, botuser = await _template_context(client, chat_id, message.chat)
    prefix = "welcome" if kind == "welcome" else "goodbye"
    template = welcome.get(f"{prefix}_text") or (
        DEFAULT_WELCOME if kind == "welcome" else DEFAULT_GOODBYE
    )
    return await _send_template_message(
        client,
        chat_id,
        user,
        message.chat.title,
        template,
        chat_id_value=chat_id,
        count=count,
        botuser=botuser,
        media=welcome.get(f"{prefix}_media"),
        has_custom_text=bool(welcome.get(f"{prefix}_text")),
        reply_to_message_id=message.id,
    )


async def _toggle_welcome_flag(
    client,
    message: Message,
    key: str,
    label: str,
    *,
    preview_kind: str | None = None,
):
    chat_id = message.chat.id
    command = getattr(message, "command", None) or []
    value = command[1].casefold() if len(command) > 1 else ""
    if value not in ("on", "off"):
        welcome = await get_welcome(chat_id)
        state = "ᴏɴ" if welcome.get(key) else "ᴏғғ"
        command_name = command[0] if command else key
        if preview_kind and not value:
            await mgmt_reply(
                message,
                f"<blockquote>{pe('INFO')} <b>{label}:</b> <code>{state}</code>\n"
                "Preview for this group is below.</blockquote>",
            )
            try:
                await _send_template_preview(client, message, welcome, preview_kind)
            except Exception:
                await mgmt_reply(
                    message,
                    f"<blockquote>{pe('WARNING')} ᴛʜᴇ {preview_kind} ᴘʀᴇᴠɪᴇᴡ ᴄᴏᴜʟᴅɴ'ᴛ ʙᴇ sᴇɴᴛ.</blockquote>",
                )
            return
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>{label}:</b> <code>{state}</code>\n"
            f"<b>ᴜsᴀɢᴇ:</b> <code>/{command_name} on</code> ᴏʀ <code>off</code></blockquote>",
        )

    if not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    state = value == "on"
    await update_welcome(chat_id, {key: state})
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>{label} {'ᴇɴᴀʙʟᴇᴅ' if state else 'ᴅɪsᴀʙʟᴇᴅ'}.</b></blockquote>",
    )


@app.on_message(filters.command("welcome", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def welcome_toggle(client, message: Message):
    await _toggle_welcome_flag(
        client,
        message,
        "welcome_on",
        "ᴡᴇʟᴄᴏᴍᴇ ᴍᴇssᴀɢᴇs",
        preview_kind="welcome",
    )


@app.on_message(filters.command("goodbye", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def goodbye_toggle(client, message: Message):
    await _toggle_welcome_flag(
        client,
        message,
        "goodbye_on",
        "ɢᴏᴏᴅʙʏᴇ ᴍᴇssᴀɢᴇs",
        preview_kind="goodbye",
    )


@app.on_message(filters.command("cleanwelcome", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def cleanwelcome_toggle(client, message: Message):
    await _toggle_welcome_flag(client, message, "clean_welcome", "ᴄʟᴇᴀɴ ᴡᴇʟᴄᴏᴍᴇ")


@app.on_message(filters.command("cleangoodbye", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def cleangoodbye_toggle(client, message: Message):
    await _toggle_welcome_flag(client, message, "clean_goodbye", "ᴄʟᴇᴀɴ ɢᴏᴏᴅʙʏᴇ")


@app.on_message(filters.command("cleanservice", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def cleanservice_toggle(client, message: Message):
    await _toggle_welcome_flag(client, message, "clean_service", "ᴄʟᴇᴀɴ sᴇʀᴠɪᴄᴇ")


@app.on_message(filters.command("welcomemute", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def welcomemute_toggle(client, message: Message):
    await _toggle_welcome_flag(client, message, "welcome_mute", "ᴡᴇʟᴄᴏᴍᴇ ᴍᴜᴛᴇ ᴠᴇʀɪғʏ")


@app.on_message(filters.command("setwelcome", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def set_welcome_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    reply = await fetch_replied_message(client, message)
    text = _command_payload(message) or (
        (getattr(reply, "caption", None) or getattr(reply, "text", None) or "").strip()
        if reply
        else ""
    )
    media = _extract_media(reply)
    if not text and not media:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setwelcome Welcome {{mention}} to {{chatname}}!</code>\n"
            f"<b>ᴏʀ</b> reply to any message — its text/caption &amp; photo/video/GIF/document become the welcome\n"
            f"Template vars: <code>{{first}}</code> <code>{{mention}}</code> <code>{{chatname}}</code> <code>{{id}}</code></blockquote>",
        )
    await update_welcome(chat_id, {
        "welcome_text": text or None,
        "welcome_media": media,
        "welcome_on": True,
    })
    extra = " (with media)" if media else ""
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>ᴄᴜsᴛᴏᴍ ᴡᴇʟᴄᴏᴍᴇ sᴀᴠᴇᴅ &amp; ᴇɴᴀʙʟᴇᴅ{extra}.</b></blockquote>",
    )


@app.on_message(filters.command("setgoodbye", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def set_goodbye_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    reply = await fetch_replied_message(client, message)
    text = _command_payload(message) or (
        (getattr(reply, "caption", None) or getattr(reply, "text", None) or "").strip()
        if reply
        else ""
    )
    media = _extract_media(reply)
    if not text and not media:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setgoodbye Goodbye {{first}}!</code>\n"
            "Or reply to text/media to copy its content and supported attachment.</blockquote>",
        )
    await update_welcome(
        chat_id,
        {
            "goodbye_text": text or None,
            "goodbye_media": media,
            "goodbye_on": True,
        },
    )
    extra = " (with media)" if media else ""
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>ᴄᴜsᴛᴏᴍ ɢᴏᴏᴅʙʏᴇ sᴀᴠᴇᴅ &amp; ᴇɴᴀʙʟᴇᴅ{extra}.</b></blockquote>",
    )


@app.on_message(filters.command("resetwelcome", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def reset_welcome_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    await update_welcome(chat_id, {"welcome_text": None, "welcome_media": None})
    await mgmt_reply(message, f"<blockquote>{pe('REFRESH')} <b>ᴡᴇʟᴄᴏᴍᴇ ᴍᴇssᴀɢᴇ ʀᴇsᴇᴛ ᴛᴏ ᴅᴇғᴀᴜʟᴛ.</b></blockquote>")


@app.on_message(filters.command("resetgoodbye", prefixes=_WELCOME_PREFIXES) & filters.group & ~BANNED_USERS)
async def reset_goodbye_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    await update_welcome(chat_id, {"goodbye_text": None, "goodbye_media": None})
    await mgmt_reply(message, f"<blockquote>{pe('REFRESH')} <b>ɢᴏᴏᴅʙʏᴇ ᴍᴇssᴀɢᴇ ʀᴇsᴇᴛ ᴛᴏ ᴅᴇғᴀᴜʟᴛ.</b></blockquote>")


@app.on_message(filters.command("joinrequest") & filters.group & ~BANNED_USERS)
async def joinrequest_cmd(client, message: Message):
    chat_id = message.chat.id
    if not await check_admin_and_bot(client, message, chat_id, "can_invite_users"):
        return
    if len(message.command) < 2 or message.command[1].lower() not in ("on", "off"):
        s = await get_chat_settings(chat_id)
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛ ᴘᴀɴᴇʟ:</b> <code>{'ᴏɴ' if s.get('joinrequest') else 'ᴏғғ'}</code>\n"
            f"<b>ᴜsᴀɢᴇ:</b> <code>/joinrequest on</code> ᴏʀ <code>off</code></blockquote>",
        )
    state = message.command[1].lower() == "on"
    await set_chat_setting(chat_id, "joinrequest", state)
    await mgmt_reply(
        message,
        f"<blockquote>{pe('CHECK_CIRCLE')} <b>ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛ ᴀʟᴇʀᴛs {'ᴇɴᴀʙʟᴇᴅ' if state else 'ᴅɪsᴀʙʟᴇᴅ'}.</b></blockquote>",
    )


@app.on_message(filters.group & (filters.new_chat_members | filters.left_chat_member), group=20)
async def clean_service_watcher(client, message: Message):
    w = await get_welcome(message.chat.id)
    if w.get("clean_service"):
        try:
            await message.delete()
        except Exception:
            pass


@app.on_chat_member_updated(filters.group, group=20)
async def member_join_leave_handler(client, update: ChatMemberUpdated):
    chat = update.chat
    old = update.old_chat_member
    new = update.new_chat_member
    welcome = await get_welcome(chat.id)

    # Joined
    if new and (not old or str(old.status).endswith(("LEFT", "BANNED"))) and str(new.status).endswith("MEMBER"):
        user = new.user
        if not user or user.is_bot or not welcome.get("welcome_on"):
            return
        if welcome.get("clean_welcome") and welcome.get("last_welcome_id"):
            try:
                await client.delete_messages(chat.id, int(welcome["last_welcome_id"]))
            except Exception:
                pass

        count, botuser = await _template_context(client, chat.id, chat)
        template = welcome.get("welcome_text") or DEFAULT_WELCOME
        custom_text = bool(welcome.get("welcome_text"))
        media = welcome.get("welcome_media")
        verify_markup = None
        if welcome.get("welcome_mute"):
            try:
                await client.restrict_chat_member(chat.id, user.id, ChatPermissions())
                verify_markup = InlineKeyboardMarkup(
                    [[pbtn(
                        "ɪ ᴀᴍ ʜᴜᴍᴀɴ",
                        emoji="VERIFIED_BADGE",
                        style="SUCCESS",
                        callback_data=f"mgmt:wverify:{user.id}",
                    )]]
                )
            except Exception:
                pass
        try:
            sent = await _send_template_message(
                client,
                chat.id,
                user,
                chat.title,
                template,
                chat_id_value=chat.id,
                count=count,
                botuser=botuser,
                media=media,
                has_custom_text=custom_text,
                extra_markup=verify_markup,
            )
        except Exception:
            # Invalid custom markup should not prevent the default greeting.
            try:
                sent = await _send_template_message(
                    client,
                    chat.id,
                    user,
                    chat.title,
                    DEFAULT_WELCOME,
                    chat_id_value=chat.id,
                    count=count,
                    botuser=botuser,
                    extra_markup=verify_markup,
                )
            except Exception:
                sent = None
        if getattr(sent, "id", None):
            await update_welcome(chat.id, {"last_welcome_id": sent.id})

    # Left
    elif old and (not new or str(new.status).endswith("LEFT")):
        user = old.user
        if not user or user.is_bot or not welcome.get("goodbye_on"):
            return
        if welcome.get("clean_goodbye") and welcome.get("last_goodbye_id"):
            try:
                await client.delete_messages(chat.id, int(welcome["last_goodbye_id"]))
            except Exception:
                pass
        count, botuser = await _template_context(client, chat.id, chat)
        template = welcome.get("goodbye_text") or DEFAULT_GOODBYE
        try:
            sent = await _send_template_message(
                client,
                chat.id,
                user,
                chat.title,
                template,
                chat_id_value=chat.id,
                count=count,
                botuser=botuser,
                media=welcome.get("goodbye_media"),
                has_custom_text=bool(welcome.get("goodbye_text")),
            )
        except Exception:
            sent = None
        if getattr(sent, "id", None):
            await update_welcome(chat.id, {"last_goodbye_id": sent.id})


@app.on_callback_query(filters.regex(r"^mgmt:wverify:(\d+)$"))
async def welcome_verify_cb(client, query: CallbackQuery):
    uid = int(query.matches[0].group(1))
    if query.from_user.id != uid:
        return await query.answer("This verification button is not for you.", show_alert=True)
    try:
        await client.restrict_chat_member(query.message.chat.id, uid, UNMUTE_PERMS)
        await query.answer("Verified! You can chat now.")
        await query.message.edit_reply_markup(reply_markup=None)
    except Exception:
        await query.answer("Could not unmute automatically.", show_alert=True)


@app.on_callback_query(filters.regex(r"^mgmt:welcome:disabled$"))
async def welcome_disabled_button_cb(_, query: CallbackQuery):
    await query.answer("This button isn't available yet.")


@app.on_chat_join_request(filters.group)
async def join_request_handler(client, req: ChatJoinRequest):
    s = await get_chat_settings(req.chat.id)
    if not s.get("joinrequest"):
        return
    user = req.from_user
    kb = InlineKeyboardMarkup(
        [
            [
                pbtn("ᴀᴘᴘʀᴏᴠᴇ", emoji="CHECK_CIRCLE", style="SUCCESS", callback_data=f"mgmt:jr:ok:{user.id}"),
                pbtn("ᴅɪsᴍɪss", emoji="CLOSE", style="DANGER", callback_data=f"mgmt:jr:no:{user.id}"),
            ]
        ]
    )
    try:
        await client.send_message(
            req.chat.id,
            f"<blockquote>{pe('BELL_NOTIFY')} <b>ɴᴇᴡ ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛ</b>\n\n"
            f"{pe('USER')} <b>ᴜsᴇʀ:</b> {user_mention(user)} (<code>{user.id}</code>)</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
            link_preview_options=NO_PREVIEW,
        )
    except Exception:
        pass


@app.on_callback_query(filters.regex(r"^mgmt:jr:(ok|no):(\d+)$"))
async def join_request_cb(client, query: CallbackQuery):
    chat_id = query.message.chat.id
    if not await has_admin_perm(client, chat_id, query.from_user.id, "can_invite_users"):
        return await query.answer("Only admins with invite rights can do this.", show_alert=True)
    action, uid = query.matches[0].group(1), int(query.matches[0].group(2))
    try:
        if action == "ok":
            await client.approve_chat_join_request(chat_id, uid)
            status = f"{pe('CHECK_CIRCLE')} <b>ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛ ᴀᴘᴘʀᴏᴠᴇᴅ</b>"
        else:
            await client.decline_chat_join_request(chat_id, uid)
            status = f"{pe('CLOSE')} <b>ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛ ᴅɪsᴍɪssᴇᴅ</b>"
        await query.answer("Done!")
        await query.message.edit_text(
            f"<blockquote>{status}\n{pe('SHIELD_ADMIN')} <b>ʙʏ:</b> {user_mention(query.from_user)}</blockquote>",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        await query.answer(f"Failed: {exc}", show_alert=True)

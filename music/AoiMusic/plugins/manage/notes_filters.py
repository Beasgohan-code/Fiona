"""
Notes, Custom Keyword Filters & Group Rules module for AoiMusic.
Uses cbgram 3.1.9 + Motor MongoDB + Musiciconis premium emojis.
Note: Uses /stopfilter & /delfilter so music's /stop command stays conflict-free.
"""

from __future__ import annotations

import logging
import re
import secrets
from types import SimpleNamespace
from urllib.parse import urlsplit

from cachetools import TTLCache
from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import BANNED_USERS
from AoiMusic import app
from AoiMusic.utils.manage_db import (
    clear_all_filters,
    clear_all_notes,
    clear_rules,
    delete_filter,
    delete_note,
    get_all_filters,
    get_note,
    get_rules,
    list_notes,
    save_filter,
    save_note,
    set_rules,
)
from AoiMusic.utils.manage_helpers import (
    NO_PREVIEW,
    check_admin_and_bot,
    esc,
    fetch_replied_message,
    mgmt_reply,
    resolve_chat_id,
)
from AoiMusic.utils.premium_emoji import pe
from AoiMusic.utils.command_guard import _is_command_text

LOGGER = logging.getLogger(__name__)

# Short-lived, process-local confirmations; a restart safely invalidates buttons.
_CLEAR_REQUESTS = TTLCache(maxsize=1024, ttl=120)

__MODULE__ = "Notes & Filters"
__HELP__ = f"""
{pe('DOCUMENT_RULES')} <b>ɴᴏᴛᴇs, ғɪʟᴛᴇʀs &amp; ʀᴜʟᴇs</b>

<b>• ɴᴏᴛᴇs</b>
<code>/save</code> &lt;name&gt; — reply to text/media to save it as a note
<code>/save</code> &lt;name&gt; &lt;text&gt; — save text directly
<code>/get</code> &lt;name&gt; or <code>#name</code> — Fetch a saved note
<code>/notes</code> / <code>/saved</code> — List all group notes
<code>/clear</code> &lt;name&gt; — Delete a note
<code>/removeallnotes</code> — Clear all notes after confirmation

<b>• ғɪʟᴛᴇʀs</b>
Reply to the response you want saved with <code>/filter &lt;keyword&gt;</code>, e.g. reply with <code>/filter hello</code>.
Or send the response inline: <code>/filter hello Hi there!</code>
Replies preserve supported Telegram formatting and safe URL buttons.
<code>/filters</code> — List active filters
<code>/stopfilter</code> / <code>/delfilter</code> &lt;keyword&gt; — Remove a filter
<code>/removeallfilters</code> — Clear all filters after confirmation

<b>• ʀᴜʟᴇs</b>
<code>/rules</code> — View group rules
<code>/setrules</code> &lt;text&gt; — Set group rules
<code>/clearrules</code> — Remove group rules
"""


def _extract_media(msg: Message):
    if not msg:
        return None, None
    if msg.photo:
        return msg.photo.file_id, "photo"
    if msg.video:
        return msg.video.file_id, "video"
    if msg.document:
        return msg.document.file_id, "document"
    if msg.sticker:
        return msg.sticker.file_id, "sticker"
    if msg.animation:
        return msg.animation.file_id, "animation"
    if msg.audio:
        return msg.audio.file_id, "audio"
    if msg.voice:
        return msg.voice.file_id, "voice"
    return None, None


def _message_content(message: Message | None) -> str:
    """Return plain text or caption content without assuming the update type."""
    if message is None:
        return ""
    content = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    return content if isinstance(content, str) else ""


def _command_payload(message: Message) -> str:
    """Get inline payload from text or caption commands, preserving its spacing."""
    content = _message_content(message).lstrip()
    if content[:5].casefold() == "nyxa ":
        content = content[5:].lstrip()
    parts = content.split(None, 2)
    return parts[2] if len(parts) > 2 else ""


def _command_arguments(message: Message) -> str:
    """Get everything after a command, including a single-word argument."""
    content = _message_content(message).lstrip()
    if content[:5].casefold() == "nyxa ":
        content = content[5:].lstrip()
    parts = content.split(None, 1)
    return parts[1] if len(parts) > 1 else ""


def _saved_reply_format(reply: Message | None) -> dict:
    """Capture Telegram-generated HTML and safe URL buttons, never callbacks."""
    if not reply:
        return {}
    result = {}
    content = getattr(reply, "text", None) or getattr(reply, "caption", None)
    entities = getattr(reply, "entities", None) or getattr(reply, "caption_entities", None)
    if content and entities:
        try:
            formatted = getattr(content, "html", None)
            if isinstance(formatted, str) and formatted:
                result["text_html"] = formatted
        except Exception as exc:
            LOGGER.warning("Could not preserve saved message formatting (%s)", type(exc).__name__)
    keyboard = getattr(getattr(reply, "reply_markup", None), "inline_keyboard", None) or []
    rows = []
    for row in keyboard[:8]:
        safe = []
        for button in row[:8]:
            label, url = getattr(button, "text", None), getattr(button, "url", None)
            if not isinstance(label, str) or not label.strip() or not isinstance(url, str) or len(url) > 2048:
                continue
            if any(char.isspace() or ord(char) < 32 or 0x7f <= ord(char) <= 0x9f for char in url):
                continue
            try:
                parsed = urlsplit(url)
                if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
                    continue
            except ValueError:
                continue
            safe.append({"text": label[:64], "url": url})
        if safe:
            rows.append(safe)
    if rows:
        result["buttons"] = rows
    return result


def _saved_keyboard(item: dict):
    """Revalidate stored links before using them as a Telegram keyboard."""
    rows = item.get("buttons")
    if not isinstance(rows, list):
        return None
    source = SimpleNamespace(reply_markup=SimpleNamespace(inline_keyboard=[
        [SimpleNamespace(**button) for button in row if isinstance(button, dict) and set(button) <= {"text", "url"}]
        for row in rows[:8] if isinstance(row, list)
    ]))
    validated = _saved_reply_format(source).get("buttons") or []
    if not validated:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(button["text"], url=button["url"]) for button in row] for row in validated])


async def _send_saved_item(message: Message, item: dict):
    text = item.get("text") or ""
    formatted = item.get("text_html")
    display = formatted if isinstance(formatted, str) and formatted else text
    mode = ParseMode.HTML if isinstance(formatted, str) and bool(formatted) else ParseMode.DISABLED
    fid = item.get("file_id")
    mtype = item.get("media_type")
    markup = _saved_keyboard(item)
    kwargs = {"reply_markup": markup} if markup else {}
    try:
        methods = {"photo": "reply_photo", "video": "reply_video", "document": "reply_document",
                   "animation": "reply_animation", "audio": "reply_audio", "voice": "reply_voice"}
        if fid and mtype in methods:
            return await getattr(message, methods[mtype])(fid, caption=display or None, parse_mode=mode, **kwargs)
        if fid and mtype == "sticker":
            return await message.reply_sticker(fid, **kwargs)
        if text:
            return await message.reply_text(display, parse_mode=mode, link_preview_options=NO_PREVIEW, **kwargs)
    except Exception as exc:
        LOGGER.warning("Could not send saved note/filter (media_type=%s, has_text=%s): %s", mtype, bool(text), type(exc).__name__)
        # An unsupported entity or expired media should not hide the saved text.
        if text and (fid or formatted):
            try:
                return await message.reply_text(text, parse_mode=ParseMode.DISABLED, link_preview_options=NO_PREVIEW)
            except Exception as fallback_exc:
                LOGGER.warning("Could not send saved note/filter text fallback: %s", type(fallback_exc).__name__)


async def _request_clear(message: Message, chat_id: int, kind: str):
    user = getattr(message, "from_user", None)
    if not user or getattr(message, "sender_chat", None):
        return await mgmt_reply(message, "<blockquote>Use your personal admin account to confirm this action.</blockquote>")
    token = secrets.token_hex(8)
    request = {"chat_id": chat_id, "user_id": user.id, "kind": kind,
               "prompt_chat": message.chat.id, "prompt_id": None}
    _CLEAR_REQUESTS[token] = request
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("Delete all", callback_data=f"mgmt:clear:{token}:yes"),
        InlineKeyboardButton("Cancel", callback_data=f"mgmt:clear:{token}:no"),
    ]])
    prompt = await mgmt_reply(
        message,
        f"<blockquote><b>Delete all {kind}?</b> Group: <code>{chat_id}</code>. This removes every {kind[:-1] if kind == 'notes' else 'filter'} "
        "in the selected group, including any added before confirmation. This cannot be undone. "
        "Only you can confirm within 2 minutes.</blockquote>",
        reply_markup=keyboard,
    )
    if prompt and getattr(prompt, "id", None) is not None:
        request["prompt_id"] = prompt.id
    else:
        _CLEAR_REQUESTS.pop(token, None)


@app.on_callback_query(filters.regex(r"^mgmt:clear:[a-f0-9]{16}:(?:yes|no)$"))
async def confirm_clear_callback(client, query):
    data = getattr(query, "data", "")
    match = re.fullmatch(r"mgmt:clear:([a-f0-9]{16}):(yes|no)", data if isinstance(data, str) else "")
    request = _CLEAR_REQUESTS.get(match.group(1)) if match else None
    message = getattr(query, "message", None)
    user = getattr(query, "from_user", None)
    if not request or not message or not user or request["prompt_id"] is None:
        return await query.answer("This confirmation expired. Run the command again.", show_alert=True)
    if (user.id != request["user_id"] or getattr(message.chat, "id", None) != request["prompt_chat"]
            or getattr(message, "id", None) != request["prompt_id"]):
        return await query.answer("Only the requesting admin can use this confirmation.", show_alert=True)
    token = match.group(1)
    if match.group(2) == "no":
        _CLEAR_REQUESTS.pop(token, None)
        await query.answer("Cancelled.")
        return await message.edit_text("Cancelled. Nothing was deleted.")
    # Permissions may have changed since the prompt was created.  Do not use
    # the bot's message sender as the actor or trust an anonymous sender_chat.
    actor = SimpleNamespace(from_user=user, sender_chat=None, chat=message.chat,
                            reply_text=message.reply_text)
    if not await check_admin_and_bot(client, actor, request["chat_id"], "can_change_info"):
        return await query.answer("Could not verify the required permissions.", show_alert=True)
    # Consume after verification, before any database await, to prevent replay.
    if _CLEAR_REQUESTS.pop(token, None) is not request:
        return await query.answer("This confirmation expired or was already used.", show_alert=True)
    try:
        count = await (clear_all_notes(request["chat_id"]) if request["kind"] == "notes"
                       else clear_all_filters(request["chat_id"]))
    except Exception as exc:
        LOGGER.warning("Could not clear %s for chat %s (%s)", request["kind"], request["chat_id"], type(exc).__name__)
        await query.answer("Deletion failed. Please check the group and try again.", show_alert=True)
        return
    await query.answer("Deleted.")
    await message.edit_text(f"Deleted {count} {request['kind']} from the selected group.")


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------
@app.on_message(filters.command("rules") & ~BANNED_USERS)
async def get_rules_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id:
        return await mgmt_reply(message, f"<blockquote>{pe('WARNING')} ᴜsᴇ ᴛʜɪs ɪɴ ᴀ ɢʀᴏᴜᴘ ᴏʀ <code>/connect</code> ᴏɴᴇ ғɪʀsᴛ.</blockquote>")
    rules = await get_rules(chat_id)
    if not rules:
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} ɴᴏ ʀᴜʟᴇs ʜᴀᴠᴇ ʙᴇᴇɴ sᴇᴛ ғᴏʀ ᴛʜɪs ɢʀᴏᴜᴘ.</blockquote>")
    await mgmt_reply(
        message,
        f"<blockquote>{pe('DOCUMENT_RULES')} <b>ɢʀᴏᴜᴘ ʀᴜʟᴇs</b>\n\n{esc(rules)}</blockquote>",
    )


@app.on_message(filters.command("setrules") & ~BANNED_USERS)
async def set_rules_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    reply = await fetch_replied_message(client, message) if len(message.command) == 1 else None
    text = _command_arguments(message) if len(message.command) > 1 else _message_content(reply)
    if not text:
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/setrules &lt;rules text&gt;</code></blockquote>")
    await set_rules(chat_id, text)
    await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} <b>ɢʀᴏᴜᴘ ʀᴜʟᴇs ᴜᴘᴅᴀᴛᴇᴅ.</b></blockquote>")


@app.on_message(filters.command("clearrules") & ~BANNED_USERS)
async def clear_rules_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    await clear_rules(chat_id)
    await mgmt_reply(message, f"<blockquote>{pe('TRASH_DELETE')} <b>ɢʀᴏᴜᴘ ʀᴜʟᴇs ᴄʟᴇᴀʀᴇᴅ.</b></blockquote>")


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------
@app.on_message(filters.command("save") & ~BANNED_USERS)
async def save_note_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ɴᴏᴛᴇ ɴᴀᴍᴇ ʀᴇǫᴜɪʀᴇᴅ.</b> Reply to the content with "
            "<code>/save &lt;name&gt;</code>, or send <code>/save &lt;name&gt; &lt;text&gt;</code>.</blockquote>",
        )
    name = message.command[1].lstrip("#").lower()
    text = _command_payload(message)
    fid, mtype = None, None
    reply = await fetch_replied_message(client, message)
    if reply:
        fid, mtype = _extract_media(reply)
        if not text:
            text = _message_content(reply)
    if not text and not fid:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ɴᴏ ɴᴏᴛᴇ ᴄᴏɴᴛᴇɴᴛ ғᴏᴜɴᴅ. Reply to text/media with "
            "<code>/save &lt;name&gt;</code>, or include text after the name.</blockquote>",
        )
    formatting = _saved_reply_format(reply) if reply and not _command_payload(message) else {}
    await save_note(chat_id, name, text=text, file_id=fid, media_type=mtype, **formatting)
    await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} <b>ɴᴏᴛᴇ sᴀᴠᴇᴅ:</b> <code>#{esc(name)}</code></blockquote>")


@app.on_message(filters.command("get") & ~BANNED_USERS)
async def get_note_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or len(message.command) < 2:
        return
    name = message.command[1].lstrip("#").lower()
    note = await get_note(chat_id, name)
    if not note:
        return await mgmt_reply(message, f"<blockquote>{pe('WARNING')} ɴᴏᴛᴇ <code>#{esc(name)}</code> ɴᴏᴛ ғᴏᴜɴᴅ.</blockquote>")
    await _send_saved_item(message, note)


@app.on_message(filters.command(["notes", "saved"]) & ~BANNED_USERS)
async def list_notes_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id:
        return
    names = await list_notes(chat_id)
    if not names:
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} ɴᴏ ɴᴏᴛᴇs sᴀᴠᴇᴅ ɪɴ ᴛʜɪs ɢʀᴏᴜᴘ.</blockquote>")
    body = "\n".join(f"• <code>#{esc(n)}</code>" for n in names)
    await mgmt_reply(message, f"<blockquote>{pe('FOLDER')} <b>sᴀᴠᴇᴅ ɴᴏᴛᴇs ({len(names)})</b>\n\n{body}</blockquote>")


@app.on_message(filters.command("clear") & ~BANNED_USERS)
async def clear_note_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/clear &lt;name&gt;</code></blockquote>")
    name = message.command[1].lstrip("#").lower()
    ok = await delete_note(chat_id, name)
    if ok:
        await mgmt_reply(message, f"<blockquote>{pe('TRASH_DELETE')} ᴅᴇʟᴇᴛᴇᴅ ɴᴏᴛᴇ <code>#{esc(name)}</code>.</blockquote>")
    else:
        await mgmt_reply(message, f"<blockquote>{pe('WARNING')} ɴᴏᴛᴇ <code>#{esc(name)}</code> ɴᴏᴛ ғᴏᴜɴᴅ.</blockquote>")


@app.on_message(filters.command("removeallnotes") & ~BANNED_USERS)
async def remove_all_notes_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    await _request_clear(message, chat_id, "notes")


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------
@app.on_message(filters.command("filter") & ~BANNED_USERS)
async def save_filter_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('INFO')} <b>ᴋᴇʏᴡᴏʀᴅ ʀᴇǫᴜɪʀᴇᴅ.</b> Reply to the response you want saved with "
            "<code>/filter &lt;keyword&gt;</code> (example: <code>/filter hello</code>). "
            "Or send it inline: <code>/filter hello Hi there!</code></blockquote>",
        )
    keyword = message.command[1].lower()
    text = _command_payload(message)
    fid, mtype = None, None
    reply = await fetch_replied_message(client, message)
    if reply:
        fid, mtype = _extract_media(reply)
        if not text:
            text = _message_content(reply)
    if not text and not fid:
        return await mgmt_reply(
            message,
            f"<blockquote>{pe('WARNING')} ɴᴏ ʀᴇsᴘᴏɴsᴇ ғᴏᴜɴᴅ. Reply to the message you want the filter to send "
            "with <code>/filter &lt;keyword&gt;</code>, or use <code>/filter &lt;keyword&gt; &lt;response&gt;</code>.</blockquote>",
        )
    formatting = _saved_reply_format(reply) if reply and not _command_payload(message) else {}
    await save_filter(chat_id, keyword, text=text, file_id=fid, media_type=mtype, **formatting)
    await mgmt_reply(message, f"<blockquote>{pe('CHECK_CIRCLE')} <b>ғɪʟᴛᴇʀ ᴀᴅᴅᴇᴅ:</b> <code>{esc(keyword)}</code></blockquote>")


@app.on_message(filters.command("filters") & ~BANNED_USERS)
async def list_filters_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id:
        return
    items = await get_all_filters(chat_id)
    if not items:
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} ɴᴏ ᴀᴄᴛɪᴠᴇ ғɪʟᴛᴇʀs ɪɴ ᴛʜɪs ɢʀᴏᴜᴘ.</blockquote>")
    body = "\n".join(f"• <code>{esc(d['keyword'])}</code>" for d in sorted(items, key=lambda x: x["keyword"]))
    await mgmt_reply(message, f"<blockquote>{pe('QUEUE_LIST')} <b>ᴀᴄᴛɪᴠᴇ ғɪʟᴛᴇʀs ({len(items)})</b>\n\n{body}</blockquote>")


@app.on_message(filters.command(["stopfilter", "delfilter"]) & ~BANNED_USERS)
async def stop_filter_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    if len(message.command) < 2:
        return await mgmt_reply(message, f"<blockquote>{pe('INFO')} <b>ᴜsᴀɢᴇ:</b> <code>/stopfilter &lt;keyword&gt;</code></blockquote>")
    kw = message.command[1].lower()
    ok = await delete_filter(chat_id, kw)
    if ok:
        await mgmt_reply(message, f"<blockquote>{pe('TRASH_DELETE')} ʀᴇᴍᴏᴠᴇᴅ ғɪʟᴛᴇʀ <code>{esc(kw)}</code>.</blockquote>")
    else:
        await mgmt_reply(message, f"<blockquote>{pe('WARNING')} ғɪʟᴛᴇʀ <code>{esc(kw)}</code> ɴᴏᴛ ғᴏᴜɴᴅ.</blockquote>")


@app.on_message(filters.command("removeallfilters") & ~BANNED_USERS)
async def clear_all_filters_cmd(client, message: Message):
    chat_id = await resolve_chat_id(message)
    if not chat_id or not await check_admin_and_bot(client, message, chat_id, "can_change_info"):
        return
    await _request_clear(message, chat_id, "filters")


# ---------------------------------------------------------------------------
# Live #note & keyword filter watcher
# ---------------------------------------------------------------------------
@app.on_message(filters.group & filters.text & ~filters.service, group=21)
async def notes_and_filters_watcher(client, message: Message):
    text = (message.text or "").strip()
    if not text:
        return
    chat_id = message.chat.id

    # #notename trigger
    if text.startswith("#") and len(text) > 1:
        key = text.split()[0][1:].lower()
        note = await get_note(chat_id, key)
        if note:
            return await _send_saved_item(message, note)

    if _is_command_text(text):
        return

    items = await get_all_filters(chat_id)
    if not items:
        return
    low = text.lower()
    for item in items:
        kw = item.get("keyword", "")
        if kw and re.search(rf"(?i)(?:^|\W){re.escape(kw)}(?:$|\W)", low):
            await _send_saved_item(message, item)
            break

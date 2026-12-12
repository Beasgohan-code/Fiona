"""Interactive, dependency-free Unicode text styling for group and private chats."""
from __future__ import annotations

import html
import secrets

from cachetools import TTLCache
from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from aoiwaifu import app
from aoiwaifu.unit.font_styles import STYLE_ALIASES, STYLE_LABELS, apply_style
from aoiwaifu.unit.rich_ui import edit_rich, reply_panel, rich_card

__MODULE__ = "Font Styler"
__HELP__ = """
<code>/font &lt;text&gt;</code> — Preview Unicode font styles and choose one
<code>/style &lt;name&gt; &lt;text&gt;</code> — Apply a style directly (for example, <code>/style bold Hello</code>)
"""

MAX_TEXT_LENGTH = 100
_PREVIEW_TTL_SECONDS = 30 * 60
_PREVIEWS = TTLCache(maxsize=1_000, ttl=_PREVIEW_TTL_SECONDS)


def _extract_text(message: Message, args: list[str]) -> str:
    """Read command arguments, or text/caption from the replied-to message."""
    text = " ".join(str(part) for part in args).strip()
    if text:
        return text
    reply = getattr(message, "reply_to_message", None)
    if reply is None:
        return ""
    return str(getattr(reply, "text", None) or getattr(reply, "caption", None) or "").strip()


def _keyboard(token: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            STYLE_LABELS[style],
            callback_data=f"font:{token}:{style}",
        )
        for style in STYLE_LABELS
    ]
    rows = [buttons[index : index + 3] for index in range(0, len(buttons), 3)]
    rows.append([InlineKeyboardButton("Close", callback_data=f"font:{token}:close")])
    return InlineKeyboardMarkup(rows)


def _preview(text: str, style: str) -> str:
    styled = html.escape(apply_style(text, style))
    label = html.escape(STYLE_LABELS[style])
    return rich_card(
        "Font Styler",
        f"<b>{label}</b>\n<code>{styled}</code>\n<i>Choose a style below to update this preview.</i>",
        "🔤",
    )


def _usage() -> str:
    names = ", ".join(f"<code>{html.escape(name)}</code>" for name in STYLE_LABELS)
    return (
        "Use <code>/font &lt;text&gt;</code> (or reply to text with <code>/font</code>) "
        f"to browse styles. Available names for <code>/style</code>: {names}."
    )


@app.on_message(filters.command(["font", "fonts"]) & (filters.group | filters.private))
async def font_command(_, message: Message) -> None:
    text = _extract_text(message, list(getattr(message, "command", []) or [])[1:])
    if not text:
        await reply_panel(message, rich_card("Font Styler", _usage(), "🔤"))
        return
    if len(text) > MAX_TEXT_LENGTH:
        await reply_panel(
            message,
            rich_card("Font Styler", f"Please keep text to {MAX_TEXT_LENGTH} characters or fewer.", "⚠️"),
        )
        return
    user = getattr(message, "from_user", None)
    if user is None:
        await reply_panel(message, rich_card("Font Styler", "I couldn't identify your account for this preview.", "⚠️"))
        return
    token = secrets.token_urlsafe(6).rstrip("=")
    _PREVIEWS[token] = {"text": text, "user_id": int(user.id)}
    await reply_panel(
        message,
        _preview(text, "bold"),
        reply_markup=_keyboard(token),
    )


@app.on_message(filters.command("style") & (filters.group | filters.private))
async def style_command(_, message: Message) -> None:
    args = list(getattr(message, "command", []) or [])[1:]
    if not args:
        await reply_panel(message, rich_card("Font Styler", _usage(), "🔤"))
        return
    style = str(args[0]).strip().casefold()
    style = STYLE_ALIASES.get(style, style)
    text = _extract_text(message, args[1:])
    if not text:
        await reply_panel(message, rich_card("Font Styler", _usage(), "🔤"))
        return
    if len(text) > MAX_TEXT_LENGTH:
        await reply_panel(
            message,
            rich_card("Font Styler", f"Please keep text to {MAX_TEXT_LENGTH} characters or fewer.", "⚠️"),
        )
        return
    try:
        styled = html.escape(apply_style(text, style))
        label = html.escape(STYLE_LABELS[style])
    except (KeyError, ValueError):
        await reply_panel(message, rich_card("Font Styler", _usage(), "⚠️"))
        return
    await reply_panel(
        message,
        rich_card("Font Styler", f"<b>{label}</b>\n<code>{styled}</code>", "🔤"),
    )


@app.on_callback_query(filters.regex(r"^font:[A-Za-z0-9_-]+:[a-z_]+$"))
async def font_style_callback(_, query: CallbackQuery) -> None:
    parts = str(getattr(query, "data", "") or "").split(":")
    if len(parts) != 3:
        await query.answer("This font preview is invalid.", show_alert=True)
        return
    _, token, style = parts
    payload = _PREVIEWS.get(token)
    if not payload:
        await query.answer("This preview expired. Run /font again.", show_alert=True)
        return
    user = getattr(query, "from_user", None)
    if user is None or int(getattr(user, "id", 0) or 0) != int(payload["user_id"]):
        await query.answer("Only the person who opened this preview can change it.", show_alert=True)
        return
    if style == "close":
        try:
            await query.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup([]))
        except Exception:
            pass
        await query.answer("Preview closed.")
        return
    if style not in STYLE_LABELS:
        await query.answer("That font style is unavailable.", show_alert=True)
        return
    content = _preview(str(payload["text"]), style)
    markup = _keyboard(token)
    try:
        edited = await edit_rich(query.message.chat.id, query.message.id, content, markup)
    except Exception:
        edited = False
    if not edited:
        try:
            await query.message.edit_text(content, parse_mode=ParseMode.HTML, reply_markup=markup)
        except Exception:
            await query.answer("Couldn't update this preview. Run /font again.", show_alert=True)
            return
    await query.answer(f"{STYLE_LABELS[style]} style applied.")

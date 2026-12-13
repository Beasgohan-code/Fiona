"""Interactive, dependency-free Unicode text styling for group and private chats."""
from __future__ import annotations

import html
import secrets

from cachetools import TTLCache
from pyrogram import filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from aoiwaifu import app
from aoiwaifu.unit.font_styles import STYLE_ALIASES, STYLE_LABELS, apply_style
from aoiwaifu.unit.rich_ui import edit_panel, reply_panel, rich_card

__MODULE__ = "Font Styler"
__HELP__ = """
<code>/font &lt;text&gt;</code> — Preview Unicode font styles and choose one
<code>/style &lt;name&gt; &lt;text&gt;</code> — Apply a style directly (for example, <code>/style bold Hello</code>)
"""

MAX_TEXT_LENGTH = 100
_PAGE_SIZE = 9
_PREVIEW_TTL_SECONDS = 30 * 60
_PREVIEWS = TTLCache(maxsize=1_000, ttl=_PREVIEW_TTL_SECONDS)


def _extract_text(message: Message, args: list[str], *, skip: int = 1) -> str:
    """Keep internal whitespace in typed text, or use the replied-to message."""
    raw = getattr(message, "text", None)
    parts = str(raw).split(None, skip) if raw else []
    text = parts[skip].strip() if len(parts) > skip else " ".join(str(part) for part in args).strip()
    if text:
        return text
    reply = getattr(message, "reply_to_message", None)
    if reply is None:
        return ""
    return str(getattr(reply, "text", None) or getattr(reply, "caption", None) or "").strip()


def _keyboard(token: str, page: int = 0) -> InlineKeyboardMarkup:
    styles = list(STYLE_LABELS)
    pages = (len(styles) + _PAGE_SIZE - 1) // _PAGE_SIZE
    page = max(0, min(page, pages - 1))
    buttons = [
        InlineKeyboardButton(STYLE_LABELS[style], callback_data=f"font:{token}:{style}")
        for style in styles[page * _PAGE_SIZE : (page + 1) * _PAGE_SIZE]
    ]
    rows = [buttons[index : index + 3] for index in range(0, len(buttons), 3)]
    navigation = []
    if page:
        navigation.append(InlineKeyboardButton("‹ Previous", callback_data=f"font:{token}:previous"))
    navigation.append(InlineKeyboardButton(f"{page + 1} / {pages}", callback_data=f"font:{token}:info"))
    if page + 1 < pages:
        navigation.append(InlineKeyboardButton("Next ›", callback_data=f"font:{token}:next"))
    rows.append(navigation)
    rows.append([InlineKeyboardButton("Close", callback_data=f"font:{token}:close")])
    return InlineKeyboardMarkup(rows)


def _preview(text: str, style: str) -> str:
    styled = html.escape(apply_style(text, style))
    label = html.escape(STYLE_LABELS[style])
    return rich_card(
        "Font Styler",
        f"<b>{label}</b>\n<code>{styled}</code>\n<i>Tap a style to preview it; tap the text to copy. Buttons expire after 30 minutes.</i>",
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
    _PREVIEWS[token] = {"text": text, "user_id": int(user.id), "page": 0, "style": "bold"}
    try:
        await reply_panel(
            message,
            _preview(text, "bold"),
            reply_markup=_keyboard(token),
        )
    except Exception:
        _PREVIEWS.pop(token, None)
        raise


@app.on_message(filters.command("style") & (filters.group | filters.private))
async def style_command(_, message: Message) -> None:
    args = list(getattr(message, "command", []) or [])[1:]
    if not args:
        await reply_panel(message, rich_card("Font Styler", _usage(), "🔤"))
        return
    style = str(args[0]).strip().casefold()
    style = STYLE_ALIASES.get(style, style)
    text = _extract_text(message, args[1:], skip=2)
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
    if payload.get("busy"):
        await query.answer("Please wait for the current update.")
        return
    payload["busy"] = True
    try:
        await _handle_font_callback(query, token, style, payload)
    finally:
        payload["busy"] = False


async def _handle_font_callback(query, token: str, style: str, payload: dict) -> None:
    if style == "info":
        await query.answer("Choose a font or browse the pages.")
        return
    if style == "close":
        try:
            await query.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup([]))
        except Exception:
            await query.answer("Couldn't close this preview. Please try again.", show_alert=True)
            return
        _PREVIEWS.pop(token, None)
        await query.answer("Preview closed.")
        return
    page = payload.get("page", 0)
    if style in {"next", "previous"}:
        pages = (len(STYLE_LABELS) + _PAGE_SIZE - 1) // _PAGE_SIZE
        page = max(0, min(page + (1 if style == "next" else -1), pages - 1))
        selected = payload.get("style", "bold")
    else:
        selected = style
    if selected not in STYLE_LABELS:
        await query.answer("That font style is unavailable.", show_alert=True)
        return
    if page == payload.get("page", 0) and selected == payload.get("style", "bold"):
        await query.answer("Already showing this selection.")
        return
    content = _preview(str(payload["text"]), selected)
    markup = _keyboard(token, page)
    try:
        edited = await edit_panel(query.message, content, reply_markup=markup)
    except Exception:
        edited = False
    if not edited:
        await query.answer("Couldn't update this preview. Run /font again.", show_alert=True)
        return
    payload["page"] = page
    payload["style"] = selected
    await query.answer("Page updated." if style in {"next", "previous"} else f"{STYLE_LABELS[selected]} style applied.")

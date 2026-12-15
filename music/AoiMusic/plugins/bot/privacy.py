"""A useful privacy overview, even when no external policy is configured."""
import html
import logging
from urllib.parse import urlsplit

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message

import config
from AoiMusic import app
from AoiMusic.utils.rich_msg import (
    pemoji,
    rich_heading,
    rich_url_button,
    rich_button_row,
    send_rich,
)

logger = logging.getLogger(__name__)

# This describes repository behavior without promising an operator's retention,
# hosting, or data-deletion policy. Enabled features depend on deployment.
PRIVACY_SECTIONS = (
    ("What Nyxa receives", "Telegram sends the bot your user and chat details and the messages, commands, or media it is allowed to see. Group privacy settings and bot permissions affect what it receives."),
    ("What may be saved", "Depending on features used, the bot may store IDs and profile details, collection and game progress, balances, premium status, group settings, saved notes, moderation records, and operational logs."),
    ("External services", "Music searches or links and optional features such as AI or image reactions may be sent to their configured providers. Telegram and those providers have their own privacy practices."),
    ("Retention and requests", "Storage, backups, log retention, and who can access them depend on the bot operator and hosting setup. Contact the operator through Support to ask about access, correction, or deletion; removal from backups may take longer."),
)


def _safe_link(value):
    value = str(value or "").strip()
    if not value or any(ord(char) <= 32 or ord(char) == 127 for char in value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return value


def privacy_html():
    name = html.escape(str(getattr(app, "name", None) or "Nyxa"))
    parts = [rich_heading(f'{pemoji("🔒")} Privacy', level=4),
             f"<p><b>{name}</b> · Privacy overview</p>"]
    for title, text in PRIVACY_SECTIONS:
        parts.append(f"<p><b>{html.escape(title)}</b><br>{html.escape(text)}</p>")
    parts.append("<p><i>This is an overview, not a complete operator-specific privacy policy.</i></p>")
    return "".join(parts)


def _privacy_plain():
    name = str(getattr(app, "name", None) or "Nyxa")
    parts = [f"🔒 {name} · Privacy overview"]
    parts.extend(f"{title}\n{text}" for title, text in PRIVACY_SECTIONS)
    parts.append("This is an overview, not a complete operator-specific privacy policy.")
    for label, value in (("Privacy policy", getattr(config, "PRIVACY_LINK", "")),
                         ("Support", getattr(config, "SUPPORT_GROUP", ""))):
        url = _safe_link(value)
        if url:
            parts.append(f"{label}: {url}")
    return "\n\n".join(parts)


@app.on_message(filters.command("privacy"))
async def privacy(client, message: Message):
    buttons = []
    policy = _safe_link(getattr(config, "PRIVACY_LINK", ""))
    support = _safe_link(getattr(config, "SUPPORT_GROUP", ""))
    if policy:
        buttons.append(rich_url_button("Privacy policy", policy, style="primary", emoji="DOCUMENT_RULES"))
    if support:
        buttons.append(rich_url_button("Support", support, style="success", emoji="CHAT_BUBBLE"))
    markup = rich_button_row(*buttons) if buttons else ""
    try:
        sent = await send_rich(message.chat.id, privacy_html() + markup)
    except Exception:
        logger.warning("Privacy rich message failed; trying plain text", exc_info=True)
        sent = None
    if sent is None:
        await message.reply_text(_privacy_plain(), parse_mode=ParseMode.DISABLED, disable_web_page_preview=True)

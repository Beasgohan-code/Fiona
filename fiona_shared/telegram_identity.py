"""Read-only Telegram identity card helpers; never infer hidden account details."""
from __future__ import annotations

import html
import re

_USERNAME = re.compile(r"^(?:@|https://t\.me/)([A-Za-z][A-Za-z0-9_]{3,31})/?$", re.I)


def parse_identity_target(text: str):
    """Accept only a numeric ID, username, or the keywords self/chat/reply."""
    value = str(text or "").strip()
    if value.casefold() in {"self", "me", "chat", "reply"}:
        return value.casefold()
    match = _USERNAME.fullmatch(value)
    if match:
        return "@" + match.group(1)
    if re.fullmatch(r"-?[0-9]{1,19}", value):
        number = int(value)
        if number != 0 and -(2**63) < number < 2**63:
            return number
    return None


def _text(value, limit=400):
    if value is None or value == "":
        return "Not available"
    value = str(value).encode("utf-8", "replace").decode("utf-8")
    value = value[:limit] + ("…" if len(value) > limit else "")
    return html.escape(value, quote=True)


def _known_flag(obj, attribute, user=None):
    # cbgram 3 nests verification flags under verification_status; premium
    # is on User rather than Chat. None means the value was not supplied.
    for source in (obj, getattr(obj, "verification_status", None),
                   user, getattr(user, "verification_status", None)):
        value = getattr(source, attribute, None)
        if isinstance(value, bool):
            return "Yes" if value else "No"
    return "Unknown"


def identity_card(chat, rich_card, rich_table, *, user=None, photo_count=None):
    """Render fields returned by Telegram; omitted booleans remain unknown."""
    raw_type = getattr(getattr(chat, "type", None), "value", getattr(chat, "type", None))
    category = str(raw_type or "").rsplit(".", 1)[-1].casefold()
    if category in {"bot", "bot_private"} or getattr(chat, "is_bot", None) is True:
        kind = "Bot"
    elif category == "private":
        kind = "User account"
    elif category == "channel":
        kind = "Channel"
    elif category in {"group", "supergroup"}:
        kind = "Supergroup" if category == "supergroup" else "Group"
    else:
        kind = "Unknown"
    name = getattr(chat, "title", None) or " ".join(
        str(part) for part in (getattr(chat, "first_name", None), getattr(chat, "last_name", None)) if part
    ) or "Not available"
    username = getattr(chat, "username", None)
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", username):
        username = None
    identifier = getattr(chat, "id", None)
    if not isinstance(identifier, int) or isinstance(identifier, bool):
        identifier = "Not available"
    rows = [
        ("👤 ɪᴅ", f"<code>{_text(identifier)}</code>"),
        ("👤 ɴᴀᴍᴇ", _text(name, 160)),
        ("🔗 ᴜsᴇʀɴᴀᴍᴇ", _text("@" + username if username else None)),
        ("📝 ᴛʏᴘᴇ", _text(kind)),
        ("🖼 ᴘʀᴏғɪʟᴇ ᴘʜᴏᴛᴏ", "Available" if (getattr(chat, "photo", None) or getattr(user, "photo", None) or getattr(chat, "public_photo", None)) else "Not available"),
    ]
    if isinstance(photo_count, int) and not isinstance(photo_count, bool) and photo_count >= 0:
        rows.append(("🖼 ᴠɪsɪʙʟᴇ ᴘʜᴏᴛᴏs", _text(photo_count)))
    members = getattr(chat, "members_count", None)
    if kind in {"Group", "Supergroup", "Channel"} and isinstance(members, int) and not isinstance(members, bool) and members >= 0:
        rows.append(("👥 ᴍᴇᴍʙᴇʀs", _text(members)))
    dc = getattr(chat, "dc_id", None)
    dc_text = f"<code>{dc}</code>" if isinstance(dc, int) and not isinstance(dc, bool) and 1 <= dc <= 100 else "Not available"
    rows.append(("🌐 ᴅᴀᴛᴀᴄᴇɴᴛᴇʀ", dc_text))
    status = [("✅ ᴠᴇʀɪғɪᴇᴅ", _known_flag(chat, "is_verified", user)),
              ("⚠️ sᴄᴀᴍ", _known_flag(chat, "is_scam", user)),
              ("⚠️ ғᴀᴋᴇ", _known_flag(chat, "is_fake", user)),
              ("⚡ ʀᴇsᴛʀɪᴄᴛᴇᴅ", _known_flag(chat, "is_restricted", user))]
    if kind in {"Bot", "User account"}:
        status.append(("✨ ᴘʀᴇᴍɪᴜᴍ", _known_flag(chat, "is_premium", user)))
    bio = (getattr(chat, "bio", None) or getattr(chat, "description", None)
           or getattr(getattr(chat, "raw", None), "about", None))
    body = ("<b>ᴘʀᴏғɪʟᴇ</b>\n" + rich_table(("ғɪᴇʟᴅ", "ᴅᴇᴛᴀɪʟ"), rows)
            + "\n<b>sᴛᴀᴛᴜs</b>\n" + rich_table(("ғɪᴇʟᴅ", "sᴛᴀᴛᴜs"), status)
            + "\n<b>📝 ʙɪᴏ / ᴅᴇsᴄʀɪᴘᴛɪᴏɴ</b>\n" + _text(bio, 600)
            + "\n<i>Only information available to this bot is shown. Unknown is not a clean bill of health.</i>")
    return rich_card("ɪᴅᴇɴᴛɪᴛʏ", body, "👤")

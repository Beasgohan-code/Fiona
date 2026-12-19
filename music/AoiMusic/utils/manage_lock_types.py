"""Pure message classification for AoiMusic's group content locks.

This module deliberately has no Telegram-client dependency so the lock rules
can be tested with lightweight message doubles and safely tolerate optional
fields added by newer Bot API / cbgram releases.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

LOCK_TYPES = frozenset(
    {
        "all",
        "album",
        "anonchannel",
        "audio",
        "bot",
        "botlink",
        "button",
        "command",
        "contact",
        "document",
        "email",
        "emoji",
        "emojicustom",
        "forward",
        "forwardbot",
        "forwardchannel",
        "forwarduser",
        "game",
        "gif",
        "inline",
        "invitelink",
        "location",
        "media",
        "phone",
        "photo",
        "poll",
        "rich",
        "rtl",
        "spoiler",
        "sticker",
        "text",
        "url",
        "video",
        "videonote",
        "voice",
    }
)

LOCK_TYPE_DESCRIPTIONS = {
    "all": "All messages with content (individual types can be exempted).",
    "album": "Photo or video albums sent as a media group.",
    "anonchannel": "Messages sent as a channel or anonymously.",
    "audio": "Audio files.",
    "bot": "Messages sent by bot accounts.",
    "botlink": "Links to Telegram bots.",
    "button": "Messages with inline buttons.",
    "command": "Commands starting with /.",
    "contact": "Shared contacts.",
    "document": "Documents and files.",
    "email": "Email addresses.",
    "emoji": "Messages containing emoji.",
    "emojicustom": "Messages containing premium custom emoji.",
    "forward": "Any forwarded message.",
    "forwardbot": "Messages forwarded from bots.",
    "forwardchannel": "Messages forwarded from channels or chats.",
    "forwarduser": "Messages forwarded from users or hidden users.",
    "game": "Games.",
    "gif": "GIFs and animations.",
    "inline": "Messages sent via an inline bot.",
    "invitelink": "Telegram group or channel links and invite links.",
    "location": "Locations and venues.",
    "media": "Any supported photo, video, audio, voice, or file attachment (legacy umbrella).",
    "phone": "Phone numbers.",
    "photo": "Photos.",
    "poll": "Polls.",
    "rich": "Rich messages when the installed cbgram version exposes them.",
    "rtl": "Right-to-left text, including Arabic, Persian, Urdu, and Hebrew.",
    "spoiler": "Messages containing spoiler entities or media.",
    "sticker": "Stickers.",
    "text": "Plain text messages (not media captions).",
    "url": "URLs and web links.",
    "video": "Videos (the legacy video lock also blocks video notes).",
    "videonote": "Round video notes.",
    "voice": "Voice messages.",
}

_URL_RE = re.compile(r"(?:https?://|www\.|(?:t|telegram)\.(?:me|dog)/)\S+", re.IGNORECASE)
_TELEGRAM_LINK_RE = re.compile(
    r"(?:(?:https?://)?(?:www\.)?(?:t|telegram)\.(?:me|dog)/)([^\s?#]+)",
    re.IGNORECASE,
)
_BOT_MENTION_RE = re.compile(r"(?<![\w])@([A-Za-z0-9_]{5,})", re.IGNORECASE)
_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+(?![\w.-])",
    re.IGNORECASE,
)
_PHONE_RE = re.compile(r"(?<!\w)\+?\d(?:[\s().-]*\d){5,14}(?!\w)")
_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"
    "\U0001F300-\U0001F5FF"
    "\U0001F680-\U0001F6FF"
    "\U0001F1E0-\U0001F1FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA70-\U0001FAFF"
    "\U0001F004\U0001F0CF\U0001F170-\U0001F251"
    "\U00002600-\U000026FF"
    "\U00002700-\U000027BF"
    "\U00002B00-\U00002BFF"
    "\U0000231A-\U000023FF"
    "\U00002190-\U000021FF"
    "\U000025A0-\U000025FF"
    "\U00003030\U0000303D\U00003297\U00003299"
    "\U0000203C\U00002049\U00002122\U00002139"
    "]+",
    re.UNICODE,
)
_RTL_BIDI = frozenset({"R", "AL", "RLE", "RLO", "RLI"})
_MEDIA_FIELDS = (
    "photo",
    "video",
    "audio",
    "voice",
    "document",
    "animation",
    "sticker",
    "video_note",
    "paid_media",
)
_RICH_FIELDS = ("rich_message", "rich_text", "rich_content", "rich_blocks")


def _entity_type(entity: Any) -> str:
    value = getattr(entity, "type", "")
    name = getattr(value, "name", None)
    return str(name or value).lower().rsplit(".", 1)[-1]


def _entity_text(message: Any, entity: Any, *, caption: bool) -> str:
    """Extract text with Telegram's UTF-16 entity offsets."""
    text = getattr(message, "caption" if caption else "text", "") or ""
    try:
        start = max(0, int(entity.offset)) * 2
        end = start + max(0, int(entity.length)) * 2
        return text.encode("utf-16-le")[start:end].decode("utf-16-le", errors="ignore")
    except (AttributeError, TypeError, ValueError, UnicodeError):
        return ""


def _classify_telegram_link(candidate: str, *, chat_username: str | None) -> str | None:
    match = _TELEGRAM_LINK_RE.search(candidate or "")
    if not match:
        return None

    handle = match.group(1).split("/", 1)[0].strip(".,;:!?)]}").lower()
    own_username = str(chat_username or "").lstrip("@").lower()
    if handle in {"joinchat", "addlist", "c"} or handle.startswith("+"):
        return "invitelink"
    if own_username and handle == own_username:
        return None
    if handle.endswith("bot"):
        return "botlink"
    return "invitelink"


def _has_media(message: Any) -> bool:
    return any(bool(getattr(message, name, None)) for name in _MEDIA_FIELDS)


def _has_rich_content(message: Any) -> bool:
    return any(bool(getattr(message, name, None)) for name in _RICH_FIELDS)


def message_has_content(message: Any) -> bool:
    """True for a message carrying content even if it has a future/unknown type."""
    if getattr(message, "text", None) or getattr(message, "caption", None):
        return True
    if _has_media(message) or _has_rich_content(message):
        return True
    return any(
        bool(getattr(message, name, None))
        for name in (
            "media",
            "poll",
            "contact",
            "location",
            "venue",
            "dice",
            "game",
            "web_app_data",
            "giveaway",
            "story",
        )
    )


def message_lock_types(
    message: Any,
    *,
    chat_id: int | None = None,
    chat_username: str | None = None,
) -> set[str]:
    """Return every supported lock category that describes ``message``."""
    types: set[str] = set()
    text = getattr(message, "text", "") or ""
    caption = getattr(message, "caption", "") or ""
    has_media = _has_media(message)

    if text and not has_media:
        types.add("text")
    if getattr(message, "photo", None):
        types.add("photo")
    if getattr(message, "video", None):
        types.add("video")
    if getattr(message, "audio", None):
        types.add("audio")
    if getattr(message, "voice", None):
        types.add("voice")
    if getattr(message, "video_note", None):
        types.add("videonote")
    if getattr(message, "document", None) and not getattr(message, "animation", None):
        types.add("document")
    if getattr(message, "animation", None):
        types.add("gif")
    if getattr(message, "sticker", None):
        types.add("sticker")
    if getattr(message, "poll", None):
        types.add("poll")
    if getattr(message, "contact", None):
        types.add("contact")
    if getattr(message, "location", None) or getattr(message, "venue", None):
        types.add("location")
    if getattr(message, "game", None):
        types.add("game")
    if getattr(message, "media_group_id", None):
        types.add("album")
    if getattr(message, "reply_markup", None):
        types.add("button")
    if getattr(message, "via_bot", None):
        types.add("inline")
    if has_media:
        types.add("media")

    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        sender_chat_id = getattr(sender_chat, "id", None)
        if sender_chat_id != chat_id and not getattr(sender_chat, "is_forum", False):
            types.add("anonchannel")

    sender = getattr(message, "from_user", None)
    if sender and getattr(sender, "is_bot", False) and not sender_chat:
        types.add("bot")

    origin = getattr(message, "forward_origin", None)
    is_forward = bool(
        origin
        or getattr(message, "forward_date", None)
        or getattr(message, "forward_from", None)
        or getattr(message, "forward_from_chat", None)
        or getattr(message, "forward_sender_name", None)
    )
    if is_forward:
        types.add("forward")
        origin_type = str(getattr(origin, "type", "") or "").lower().rsplit(".", 1)[-1]
        if origin_type in {"channel", "chat"} or getattr(message, "forward_from_chat", None):
            types.add("forwardchannel")
        elif origin_type == "user":
            origin_user = getattr(origin, "sender_user", None)
            types.add("forwardbot" if getattr(origin_user, "is_bot", False) else "forwarduser")
        elif origin_type == "hidden_user" or getattr(message, "forward_sender_name", None):
            types.add("forwarduser")
        elif getattr(message, "forward_from", None):
            forwarded_user = message.forward_from
            types.add("forwardbot" if getattr(forwarded_user, "is_bot", False) else "forwarduser")
        else:
            types.add("forwarduser")

    if _has_rich_content(message):
        types.add("rich")

    combined_text = f"{text}\n{caption}"
    if _EMOJI_RE.search(combined_text):
        types.add("emoji")
    if any(
        ord(char) > 127 and unicodedata.bidirectional(char) in _RTL_BIDI
        for char in combined_text
    ):
        types.add("rtl")
    if _EMAIL_RE.search(combined_text):
        types.add("email")
    if _PHONE_RE.search(combined_text):
        types.add("phone")
    if _URL_RE.search(combined_text):
        types.add("url")
    if text.startswith("/"):
        types.add("command")
    if _BOT_MENTION_RE.search(combined_text):
        if any(match.group(1).lower().endswith("bot") for match in _BOT_MENTION_RE.finditer(combined_text)):
            types.add("botlink")

    entities = [
        (entity, False)
        for entity in (getattr(message, "entities", None) or [])
    ] + [
        (entity, True)
        for entity in (getattr(message, "caption_entities", None) or [])
    ]
    for entity, is_caption in entities:
        entity_type = _entity_type(entity)
        candidate = str(getattr(entity, "url", None) or _entity_text(message, entity, caption=is_caption))
        if entity_type in {"url", "text_link", "text_url"}:
            types.add("url")
            link_type = _classify_telegram_link(
                str(getattr(entity, "url", None) or candidate),
                chat_username=chat_username,
            )
            if link_type:
                types.add(link_type)
        elif entity_type in {"email", "email_address"}:
            types.add("email")
        elif entity_type in {"phone", "phone_number"}:
            types.add("phone")
        elif entity_type == "spoiler":
            types.add("spoiler")
        elif entity_type in {"custom_emoji", "customemoji"}:
            types.update(("emoji", "emojicustom"))

    if getattr(message, "has_media_spoiler", False):
        types.add("spoiler")
    for media_name in ("photo", "video", "animation", "document"):
        media = getattr(message, media_name, None)
        if getattr(media, "has_spoiler", False):
            types.add("spoiler")

    for candidate in (text, caption):
        link_type = _classify_telegram_link(
            candidate,
            chat_username=chat_username,
        )
        if link_type:
            types.add(link_type)

    return types


def matches_lock(
    message: Any,
    locks: dict[str, bool],
    exceptions: set[str] | frozenset[str] | None = None,
    *,
    chat_id: int | None = None,
    chat_username: str | None = None,
) -> bool:
    """Return whether the message matches a direct lock or the all-lock policy."""
    active = {name for name, enabled in locks.items() if enabled}
    if not active:
        return False

    message_types = message_lock_types(
        message,
        chat_id=chat_id,
        chat_username=chat_username,
    )
    unlocked = set(exceptions or ()) - {"all"}
    if "all" in active:
        if "media" in unlocked and "media" in message_types:
            return False
        # "media" is Fiona's legacy umbrella lock, not a Master-style
        # content category; it must not defeat an exception for photo/video/etc.
        message_types.discard("media")
        if not message_types:
            return message_has_content(message)
        return any(message_type not in unlocked for message_type in message_types)
    if "video" in active and "videonote" in message_types:
        return True
    return any(lock_type in active for lock_type in message_types)

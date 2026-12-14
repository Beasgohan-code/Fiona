"""Best-effort reply resolution shared by Fiona's Telegram clients."""
from __future__ import annotations

import logging
import time
from typing import Any

from fiona_shared.plain_commands import is_plain_command

logger = logging.getLogger(__name__)


def same_chat_reply_id(message: Any) -> int | None:
    """Resolve a reply ID without mistaking cross-chat replies for local ones."""
    header = (getattr(message, "_fiona_reply_header", None) or getattr(message, "reply_to", None)
              or getattr(getattr(message, "raw", None), "reply_to", None))
    if getattr(header, "reply_to_ephemeral", False) or getattr(header, "reply_to_peer_id", None) is not None:
        return None
    replied = getattr(message, "reply_to_message", None)
    value = (getattr(replied, "id", None) or getattr(message, "reply_to_message_id", None)
             or getattr(header, "reply_to_msg_id", None))
    try:
        value = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if value > 0 else None


def is_wizard_reply(message: Any, sessions: dict, steps: set[str], ttl: float) -> bool:
    """Match only the owner's active ForceReply prompt, never a bot command."""
    raw_text = getattr(message, "text", None) or getattr(message, "caption", None)
    if raw_text is None:
        return False
    text = str(raw_text).strip()
    if text.startswith(("/", ".", "!", "?", ",", ";", "-", "+", "*")) or text.casefold().startswith("nyxa ") or is_plain_command(text):
        return False
    reply_id = same_chat_reply_id(message)
    user_id = getattr(getattr(message, "from_user", None), "id", None)
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    if reply_id is None or user_id is None or chat_id is None:
        return False
    now = time.monotonic()
    for session in tuple(sessions.values()):
        try:
            if (session.get("step") in steps and session.get("prompt_id") == reply_id
                    and session.get("user_id") == user_id and session.get("chat_id") == chat_id
                    and 0 <= now - float(session["created"]) <= ttl):
                return True
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            continue
    return False


async def fetch_replied_message(client: Any, message: Any) -> Any | None:
    """Return a parsed reply, or fetch it by ID when cbgram omitted its object.

    Telegram frameworks expose the replied-to message as an optional object.
    When only the reply ID arrived, fetch the target directly rather than making
    every command handler guess whether its reply was lost.
    """
    reply_header = (getattr(message, "_fiona_reply_header", None) or getattr(message, "reply_to", None)
                    or getattr(getattr(message, "raw", None), "reply_to", None))
    if getattr(reply_header, "reply_to_ephemeral", False):
        return None
    # A cross-chat reply needs a different peer; never look up its ID here.
    if getattr(reply_header, "reply_to_peer_id", None) is not None:
        return None

    replied = getattr(message, "reply_to_message", None)
    if replied is not None and not getattr(replied, "empty", False):
        return replied

    reply_id = getattr(message, "reply_to_message_id", None)
    if reply_id is None:
        reply_id = getattr(reply_header, "reply_to_msg_id", None)
    try:
        reply_id = int(reply_id)
    except (TypeError, ValueError, OverflowError):
        return None
    if reply_id <= 0:
        return None

    chat_id = getattr(getattr(message, "chat", None), "id", None)
    get_messages = getattr(client, "get_messages", None)
    if chat_id is None or not callable(get_messages):
        return None

    try:
        # Fetch the target directly; replies=0 avoids resolving its reply chain.
        replied = await get_messages(chat_id, reply_id, replies=0)
    except Exception as exc:
        logger.warning(
            "Could not fetch replied message in chat %s by id %s (%s)",
            chat_id,
            reply_id,
            type(exc).__name__,
        )
        return None

    if replied is None or getattr(replied, "empty", False):
        return None
    return replied

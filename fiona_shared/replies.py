"""Best-effort reply resolution shared by Fiona's Telegram clients."""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def fetch_replied_message(client: Any, message: Any) -> Any | None:
    """Return a parsed reply, or fetch it by ID when cbgram omitted its object.

    Telegram frameworks expose the replied-to message as an optional object.
    When only the reply ID arrived, fetch the target directly rather than making
    every command handler guess whether its reply was lost.
    """
    replied = getattr(message, "reply_to_message", None)
    if replied is not None and not getattr(replied, "empty", False):
        return replied

    reply_header = getattr(message, "reply_to", None) or getattr(getattr(message, "raw", None), "reply_to", None)
    if getattr(reply_header, "reply_to_ephemeral", False):
        return None
    # A cross-chat reply needs a different peer; never look up its ID here.
    if getattr(reply_header, "reply_to_peer_id", None) is not None:
        return None

    reply_id = getattr(message, "reply_to_message_id", None)
    if reply_id is None:
        reply_id = getattr(reply_header, "reply_to_msg_id", None)
    try:
        reply_id = int(reply_id)
    except (TypeError, ValueError):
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

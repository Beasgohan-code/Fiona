"""Best-effort recovery for cbgram reply parsing on the shared bot client."""
from __future__ import annotations

import asyncio
import logging

from fiona_shared.plain_commands import is_plain_command
from fiona_shared.replies import fetch_replied_message

logger = logging.getLogger(__name__)
_REPLY_PARSE_TIMEOUT = 8
_REPLY_FETCH_TIMEOUT = 4


def install_reply_dispatch_recovery(client, message_type, message_handler, edited_handler):
    """Keep a failed reply lookup from dropping an otherwise valid incoming update.

    cbgram resolves replies while parsing, before filters or handlers run. An
    unexpected error there drops the whole update. Retry without nested replies,
    then try to hydrate the target for existing reply-based command handlers.
    """
    dispatcher = client.dispatcher
    if getattr(dispatcher, "_nyxa_reply_recovery", False):
        return

    def wrap(parser, handler_type):
        async def guarded(update, users, chats):
            raw_message = getattr(update, "message", None)
            raw_reply = getattr(raw_message, "reply_to", None)
            if raw_reply is None:
                return await parser(update, users, chats)
            try:
                parsed, kind = await asyncio.wait_for(parser(update, users, chats), _REPLY_PARSE_TIMEOUT)
            except Exception as exc:
                logger.warning("Reply update parsing failed (%s); retrying without nested reply", type(exc).__name__)
                parsed = await message_type._parse(
                    client, raw_message, users, chats, replies=0,
                    is_scheduled=type(update).__name__ == "UpdateNewScheduledMessage",
                    business_connection_id=getattr(update, "connection_id", None),
                    guest_query_id=getattr(update, "query_id", None),
                    raw_reply_to_message=getattr(update, "reply_to_message", None),
                )
                kind = handler_type

            # Keep the original header available when cbgram omits reply IDs or
            # peer metadata from the high-level message (including replies=0).
            try:
                parsed._fiona_reply_header = raw_reply
            except (AttributeError, TypeError):
                pass

            # Only hydrate missing same-chat command targets. Avoid fetching an
            # unrelated local message for cross-chat or ephemeral reply headers.
            text = str(getattr(parsed, "text", None) or getattr(parsed, "caption", None) or "").lstrip()
            is_command = text.startswith(("/", ".", "!", "?", ",", ";", "-", "+", "*")) or text.casefold().startswith("nyxa ") or is_plain_command(text)
            parsed_reply = getattr(parsed, "reply_to_message", None)
            if (is_command and (parsed_reply is None or getattr(parsed_reply, "empty", False))
                    and getattr(raw_reply, "reply_to_peer_id", None) is None
                    and not getattr(raw_reply, "reply_to_ephemeral", False)):
                try:
                    replied = await asyncio.wait_for(fetch_replied_message(client, parsed), _REPLY_FETCH_TIMEOUT)
                    if replied is not None:
                        parsed.reply_to_message = replied
                except asyncio.TimeoutError:
                    logger.warning("Reply target lookup timed out; dispatching command without target")
                except Exception as exc:
                    logger.warning("Reply target recovery failed (%s); dispatching command without target", type(exc).__name__)
            return parsed, kind
        return guarded

    for updates, handler_type in (
        (dispatcher.NEW_MESSAGE_UPDATES, message_handler),
        (dispatcher.EDIT_MESSAGE_UPDATES, edited_handler),
    ):
        for update_type in updates:
            parser = dispatcher.update_parsers.get(update_type)
            if parser is not None:
                dispatcher.update_parsers[update_type] = wrap(parser, handler_type)
    dispatcher._nyxa_reply_recovery = True

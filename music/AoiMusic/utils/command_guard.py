"""Drop command-looking updates that carry no sender.

Telegram delivers channel posts as ``UPDATENEWCHANNELMESSAGE`` with
``from_user=None`` — but pyrogram still dispatches them to ``filters.command``
handlers. Every handler that opens with ``message.from_user.id`` then dies
with ``AttributeError: 'NoneType' object has no attribute 'id'`` in front of
the whole group. Anonymous-admin sends hit the same crash.

A group=-200 gate that raises StopPropagation for exactly those messages
closes the whole crash class at once, without touching individual handlers.
Normal messages and non-command channel posts flow through untouched.

Registered explicitly by both bots at startup:
- Music: AoiMusic.core.bot (next to the reply-anchor hook)
- Waifu: aoiwaifu.__main__.main (after modules are imported)
"""

import logging

try:
    from pyrogram import ContinuePropagation, StopPropagation
except ImportError:  # pragma: no cover - older pyrogram layouts
    try:
        from pyrogram.dispatcher import ContinuePropagation, StopPropagation
    except ImportError:
        class ContinuePropagation(Exception):
            pass

        class StopPropagation(Exception):
            pass

from pyrogram.handlers import MessageHandler

LOGGER = logging.getLogger(__name__)

# Prefixes that open a command, union of "/" and Nyxa's multi-prefix set
# (see AoiMusic.errors_compat.EXTRA_COMMAND_PREFIXES). Word prefixes are
# matched case-insensitively.
_COMMAND_PREFIXES = ("/", ".", "!", "?", ",", ";", "-", "+", "*", "nyxa ")


def _is_command_text(text: str) -> bool:
    lowered = text.lstrip().lower()
    return any(lowered.startswith(prefix) for prefix in _COMMAND_PREFIXES)


async def _sender_less_command_guard(client, message):
    # Receipt proof for DM debugging: ANY update from a private chat logs one
    # line before any other processing — if the bot is truly not hearing a
    # DM, this line simply never appears; if it appears but nothing else
    # follows, the failure is downstream (filters/handlers), not delivery.
    try:
        chat = getattr(getattr(message, "chat", None), "id", "?")
        chat_type = str(getattr(getattr(message, "chat", None), "type", "") or "").lower()
        if "private" in chat_type:
            user = getattr(getattr(message, "from_user", None), "id", None)
            text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
            LOGGER.info(
                "update: private message from user=%s in chat=%s: %.60r",
                user,
                chat,
                text if isinstance(text, str) else type(text).__name__,
            )
    except Exception:
        pass
    if getattr(message, "from_user", None) is not None:
        raise ContinuePropagation
    text = getattr(message, "text", None) or getattr(message, "caption", None) or ""
    if not isinstance(text, str):
        raise ContinuePropagation
    if _is_command_text(text):
        chat = getattr(getattr(message, "chat", None), "id", "?")
        LOGGER.info("dropped sender-less command message in chat %s", chat)
        raise StopPropagation
    raise ContinuePropagation


def register_command_guard(app) -> None:
    """Register the guard at group=-200 so it runs before every command handler."""
    app.add_handler(MessageHandler(_sender_less_command_guard), group=-200)
    LOGGER.info("sender-less command guard registered at group=-200")

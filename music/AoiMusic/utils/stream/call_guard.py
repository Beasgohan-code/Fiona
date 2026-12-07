"""Shared detection for 'the assistant is not in this group call'.

pytgcalls raises ``NotInCallError`` when its binding has no connection to a
chat, and ntgcalls raises ``ConnectionNotFound`` underneath it. Both mean the
voice chat ran without us noticing (assistant kicked, call ended, missed
LEFT_CALL update) while the in-memory/Mongo "active" flags were still stale,
which is exactly how the "USERBOT_IS_NOT_IN_CALL" callback crash reached the
error reporter.

This module deliberately does not import pytgcalls/ntgcalls: the check is
name-based and walks the exception chain, so it is version-tolerant and safe
to import anywhere (tests included).
"""


class StreamNotInCall(RuntimeError):
    """The assistant has no live connection for this chat."""


_NOT_IN_CALL_NAMES = frozenset({"NotInCallError", "ConnectionNotFound"})


def is_not_in_call_error(exc: BaseException | None) -> bool:
    """True when *exc* (or anything in its cause/context chain) means 'not in call'."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if type(current).__name__ in _NOT_IN_CALL_NAMES:
            return True
        context = current.__context__
        cause = current.__cause__
        current = cause if cause is not None else context
    return False

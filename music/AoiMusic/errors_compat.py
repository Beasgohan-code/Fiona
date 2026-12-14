"""cbgram compatibility shim for py-tgcalls.

cbgram (Pyrogram 3.x lineage) dropped the legacy ``GROUPCALL_*`` RPC error
classes that py-tgcalls imports at module import time. Kurigram 2.2.28
provided them, so a straight fork swap crashes the voice stack with::

    ImportError: cannot import name 'GroupcallForbidden' from 'pyrogram.errors'

This module re-creates those classes with the exact same semantics as
kurigram (same RPC error ids, bases and messages) and registers them both on
the ``pyrogram.errors`` module — so ``from pyrogram.errors import GroupcallForbidden``
always works — and in the ``exceptions`` lookup table, so a ``GROUPCALL_*``
RPC failure raises the precise class instead of the generic ``BadRequest`` /
``Forbidden`` fallback. It is intentionally idempotent and degrades to a
no-op if cbgram ever ships these classes natively.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def install_groupcall_errors() -> None:
    try:
        import pyrogram.errors as pyro_errors
        from pyrogram.errors import BadRequest, Forbidden
        from pyrogram.errors.exceptions import all as _all
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("group-call error compat not installed: %s", exc)
        return

    exceptions = getattr(_all, "exceptions", None)

    def _ensure(name: str, factory):
        cls = getattr(pyro_errors, name, None)
        if cls is None:
            cls = type(name, (*factory["bases"],), {
                "__doc__": factory["doc"],
                "ID": factory["id"],
                "MESSAGE": factory["doc"],
            })
            setattr(pyro_errors, name, cls)
        # RPC error-table registration (error_code -> id -> class name).
        if isinstance(exceptions, dict):
            bucket = exceptions.get(factory["code"])
            if isinstance(bucket, dict):
                bucket.setdefault(factory["id"], name)
        return cls

    _ensure("GroupcallAlreadyDiscarded", {
        "bases": (BadRequest,), "code": 400, "id": "GROUPCALL_ALREADY_DISCARDED",
        "doc": "The group call was already discarded.",
    })
    forbidden = _ensure("GroupcallForbidden", {
        "bases": (BadRequest,), "code": 400, "id": "GROUPCALL_FORBIDDEN",
        "doc": "The group call has already ended.",
    })
    _ensure("GroupcallInvalid", {
        "bases": (BadRequest,), "code": 400, "id": "GROUPCALL_INVALID",
        "doc": "The specified group call is invalid.",
    })
    _ensure("GroupcallJoinMissing", {
        "bases": (BadRequest,), "code": 400, "id": "GROUPCALL_JOIN_MISSING",
        "doc": "You haven't joined this group call.",
    })
    _ensure("GroupcallNotModified", {
        "bases": (BadRequest,), "code": 400, "id": "GROUPCALL_NOT_MODIFIED",
        "doc": "Group call settings weren't modified.",
    })
    _ensure("GroupcallAlreadyStarted", {
        "bases": (Forbidden,), "code": 403, "id": "GROUPCALL_ALREADY_STARTED",
        "doc": "The groupcall has already started, you can join directly using "
               "[phone.joinGroupCall](https://core.telegram.org/method/phone.joinGroupCall).",
    })
    _ensure("GroupcallChangeForbidden", {
        "bases": (Forbidden,), "code": 403, "id": "GROUPCALL_CHANGE_FORBIDDEN",
        "doc": "You cannot change this group call setting.",
    })
    _ensure("GroupcallForbidden403", {
        "bases": (forbidden, Forbidden), "code": 403, "id": "GROUPCALL_FORBIDDEN",
        "doc": "The group call has already ended.",
    })
    logger.debug("group-call error compat installed for cbgram")


install_groupcall_errors()


# Extra prefixes accepted by every bot command, in addition to "/".
# The word prefix lets users address the bot by name, e.g. "nyxa play believer".
EXTRA_COMMAND_PREFIXES = (
    ".", "!", "?", ",", ";", "-", "+", "*",
    "nyxa ", "Nyxa ", "NYXA ",
)

_PREFIX_PATCHED = False


def install_command_prefix_patch() -> None:
    """Make ``pyrogram.filters.command`` also accept EXTRA_COMMAND_PREFIXES.

    Callers passing their own prefix list keep it — the extras are unioned in,
    so e.g. the play command answers to "nyxa play" as well as "/play". A caller
    passing None/"" keeps cbgram's no-prefix semantics untouched. Idempotent.
    """
    global _PREFIX_PATCHED
    if _PREFIX_PATCHED:
        return
    _PREFIX_PATCHED = True
    try:
        import pyrogram.filters as _filters
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("command prefix patch not installed: %s", exc)
        return
    _original_command = _filters.command

    def _command(commands, prefixes="/", case_sensitive=False):
        from fiona_shared.plain_commands import register_commands
        register_commands(commands)
        if prefixes == "" or prefixes is None:
            # preserve cbgram's "no prefix required" semantics exactly
            return _original_command(commands, prefixes=prefixes, case_sensitive=case_sensitive)
        if isinstance(prefixes, str):
            base = {prefixes}
        else:
            try:
                base = set(prefixes)
            except TypeError:
                base = {"/"}
        base |= set(EXTRA_COMMAND_PREFIXES)
        base.add("")  # Also accept a bare command word and arguments.
        return _original_command(commands, prefixes=sorted(base), case_sensitive=case_sensitive)

    _filters.command = _command
    logger.debug("command prefix patch installed (%s)", ", ".join(EXTRA_COMMAND_PREFIXES).strip())


install_command_prefix_patch()

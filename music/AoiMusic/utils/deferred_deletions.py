"""Restart-recoverable delayed Telegram message deletion tasks.

Pending deadlines are stored in the management database, so optional media,
message, and anti-edit deletion rules survive a process restart. Per-message
locks serialize local scheduling and restoration, while persistence keeps the
earliest deadline across workers. Failed Telegram deletions are retried with a
bounded backoff and retain their durable record if retries are exhausted.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import time
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

_MAX_RECORD_AGE = 48 * 60 * 60
_DELETE_RETRY_DELAYS = (1.0, 5.0, 30.0, 120.0, 300.0)
_PENDING_TASKS: dict[tuple[int, int], tuple[float, asyncio.Task]] = {}
_SCHEDULE_LOCKS: dict[tuple[int, int], _ScheduleLock] = {}


class _ScheduleLock:
    """A short-lived per-message lock to serialize schedule and restore work."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.users = 0


def _claim_schedule_lock(key: tuple[int, int]) -> _ScheduleLock:
    entry = _SCHEDULE_LOCKS.get(key)
    if entry is None:
        entry = _ScheduleLock()
        _SCHEDULE_LOCKS[key] = entry
    entry.users += 1
    return entry


def _release_schedule_lock(key: tuple[int, int], entry: _ScheduleLock) -> None:
    entry.users -= 1
    if entry.users == 0 and _SCHEDULE_LOCKS.get(key) is entry:
        _SCHEDULE_LOCKS.pop(key, None)


def _is_already_deleted_error(exc: Exception) -> bool:
    """Identify Telegram errors that mean the message is already absent."""
    names = {cls.__name__.casefold() for cls in type(exc).__mro__}
    if names & {"messageidinvalid", "messagenotfound", "messagedeleted"}:
        return True

    message = str(exc).casefold()
    return any(
        phrase in message
        for phrase in (
            "message to delete not found",
            "message not found",
            "message id is invalid",
            "message was deleted",
        )
    )


async def _remove_record_if_current(remove_record, chat_id, message_id, deadline):
    """Use conditional cleanup when supported, retaining compatibility with 2-arg callbacks."""
    try:
        signature = inspect.signature(remove_record)
    except (TypeError, ValueError):
        supports_deadline = True
    else:
        try:
            signature.bind(chat_id, message_id, deadline)
        except TypeError:
            supports_deadline = False
        else:
            supports_deadline = True

    if supports_deadline:
        return await remove_record(chat_id, message_id, deadline)
    return await remove_record(chat_id, message_id)


async def _delete_at(
    client: Any,
    chat_id: int,
    message_id: int,
    delete_at: float,
    remove_record: Callable[..., Awaitable[None]],
    *,
    retry_delays: tuple[float, ...] = _DELETE_RETRY_DELAYS,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> None:
    """Delete at a deadline; retain the durable row if transient retries fail."""
    await sleep(max(0.0, delete_at - time.time()))

    for attempt in range(len(retry_delays) + 1):
        try:
            await client.delete_messages(chat_id, message_id)
        except asyncio.CancelledError:
            # Keep the database row so the deletion can be resumed after shutdown.
            raise
        except Exception as exc:
            if _is_already_deleted_error(exc):
                logger.debug(
                    "Delayed-delete target is already absent for chat=%s message=%s",
                    chat_id,
                    message_id,
                )
                break
            if attempt == len(retry_delays):
                logger.warning(
                    "Delayed deletion exhausted retries for chat=%s message=%s (%s); "
                    "keeping its recovery record",
                    chat_id,
                    message_id,
                    type(exc).__name__,
                )
                return
            delay = max(0.0, float(retry_delays[attempt]))
            logger.debug(
                "Delayed deletion retry %d/%d for chat=%s message=%s in %.1fs (%s)",
                attempt + 1,
                len(retry_delays),
                chat_id,
                message_id,
                delay,
                type(exc).__name__,
            )
            await sleep(delay)
        else:
            break

    try:
        # Conditional cleanup prevents an old task from removing a newer row.
        await _remove_record_if_current(remove_record, chat_id, message_id, delete_at)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # A stale row is safe: deletion is idempotent and recovery will retry it.
        logger.warning(
            "Could not clear delayed-delete record for chat=%s message=%s (%s)",
            chat_id,
            message_id,
            type(exc).__name__,
        )


def _callbacks(add_record=None, remove_record=None, list_records=None, *, include_list=False):
    if add_record is None or remove_record is None:
        from AoiMusic.utils.manage_db import schedule_deletion_add, schedule_deletion_remove

        add_record = add_record or schedule_deletion_add
        remove_record = remove_record or schedule_deletion_remove
    if include_list and list_records is None:
        from AoiMusic.utils.manage_db import schedule_deletion_list_pending

        list_records = schedule_deletion_list_pending
    return add_record, remove_record, list_records


async def _persist_earliest_deadline(add_record, chat_id: int, message_id: int, deadline: float) -> float:
    """Persist a deadline and use an earlier deadline returned by the store."""
    try:
        persisted = await add_record(chat_id, message_id, deadline)
    except Exception as exc:
        # Local deletion remains useful if MongoDB is temporarily unavailable.
        logger.warning(
            "Could not persist delayed deletion for chat=%s message=%s (%s)",
            chat_id,
            message_id,
            type(exc).__name__,
        )
        return deadline

    if isinstance(persisted, bool) or not isinstance(persisted, (int, float)):
        return deadline
    persisted = float(persisted)
    return min(deadline, persisted) if math.isfinite(persisted) else deadline


def _track_task(key, deadline, coroutine, task_factory):
    task = task_factory(coroutine)
    _PENDING_TASKS[key] = (deadline, task)

    def discard(done_task):
        current = _PENDING_TASKS.get(key)
        if current is not None and current[1] is done_task:
            _PENDING_TASKS.pop(key, None)

    task.add_done_callback(discard)
    return task


async def schedule_message_deletion(
    client: Any,
    chat_id: int,
    message_id: int,
    delay: float,
    *,
    add_record=None,
    remove_record=None,
    task_factory=None,
) -> bool:
    """Schedule deletion, preserving the earliest active or persisted deadline."""
    add_record, remove_record, _ = _callbacks(add_record, remove_record)
    if task_factory is None:
        from AoiMusic.utils.background import spawn

        task_factory = spawn

    chat_id, message_id = int(chat_id), int(message_id)
    delay = float(delay)
    if not math.isfinite(delay):
        raise ValueError("deletion delay must be finite")
    deadline = time.time() + max(0.0, delay)
    key = (chat_id, message_id)
    schedule_lock = _claim_schedule_lock(key)
    try:
        async with schedule_lock.lock:
            existing = _PENDING_TASKS.get(key)
            if existing and not existing[1].done():
                deadline = min(deadline, existing[0])

            # Mongo's atomic $min protects the earliest deadline across workers
            # and repairs the durable row when the local task is older.
            deadline = await _persist_earliest_deadline(
                add_record, chat_id, message_id, deadline
            )

            existing = _PENDING_TASKS.get(key)
            if existing and not existing[1].done():
                if existing[0] <= deadline:
                    return False
                existing[1].cancel()

            _track_task(
                key,
                deadline,
                _delete_at(client, chat_id, message_id, deadline, remove_record),
                task_factory,
            )
            return True
    finally:
        _release_schedule_lock(key, schedule_lock)


async def restore_pending_deletions(
    client: Any,
    *,
    add_record=None,
    remove_record=None,
    list_records=None,
    task_factory=None,
    now: float | None = None,
) -> int:
    """Resume live deletions after restart and discard rows older than 48 hours."""
    add_record, remove_record, list_records = _callbacks(
        add_record, remove_record, list_records, include_list=True
    )
    if task_factory is None:
        from AoiMusic.utils.background import spawn

        task_factory = spawn

    pending = await list_records()
    current_time = time.time() if now is None else float(now)
    restored = 0
    for row in pending or []:
        try:
            chat_id = int(row["chat_id"])
            message_id = int(row["message_id"])
            deadline = float(row["delete_at"])
        except (KeyError, TypeError, ValueError):
            continue

        key = (chat_id, message_id)
        schedule_lock = _claim_schedule_lock(key)
        try:
            async with schedule_lock.lock:
                existing = _PENDING_TASKS.get(key)
                if existing and not existing[1].done():
                    # A concurrent schedule already owns this message. The lock
                    # prevents stale startup data from overwriting that task.
                    if current_time - deadline > _MAX_RECORD_AGE:
                        continue
                    deadline = min(deadline, existing[0])

                if current_time - deadline > _MAX_RECORD_AGE:
                    if not (existing and not existing[1].done()):
                        try:
                            await _remove_record_if_current(
                                remove_record, chat_id, message_id, deadline
                            )
                        except Exception as exc:
                            logger.warning(
                                "Could not discard expired delayed-delete record for "
                                "chat=%s message=%s (%s)",
                                chat_id,
                                message_id,
                                type(exc).__name__,
                            )
                    continue

                deadline = await _persist_earliest_deadline(
                    add_record, chat_id, message_id, deadline
                )
                existing = _PENDING_TASKS.get(key)
                if existing and not existing[1].done():
                    if existing[0] <= deadline:
                        continue
                    existing[1].cancel()

                _track_task(
                    key,
                    deadline,
                    _delete_at(client, chat_id, message_id, deadline, remove_record),
                    task_factory,
                )
                restored += 1
        finally:
            _release_schedule_lock(key, schedule_lock)
    return restored


def pending_deletion_count() -> int:
    """Return the number of locally tracked pending deletions (for tests/diagnostics)."""
    return sum(not task.done() for _, task in _PENDING_TASKS.values())

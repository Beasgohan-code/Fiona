"""Tracked fire-and-forget background tasks.

asyncio only weakly references Tasks; without a strong reference a task may
be garbage-collected before it finishes. ``spawn`` keeps a strong reference
until completion — safe to drop the return value.
"""

import asyncio

_BACKGROUND_TASKS: set[asyncio.Task] = set()


def spawn(coro, *, name: str | None = None) -> asyncio.Task:
    """Create a background task that cannot be GC'd mid-execution."""
    task = asyncio.create_task(coro, name=name)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task

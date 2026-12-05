"""Lucky Hour — one deterministic hour per UTC day where spin and jackpot
payouts are doubled.

The hour is derived from the date (SHA-256), so every user shares the same
lucky hour each day without any scheduler or stored state.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

LUCKY_MULTIPLIER = 2


def lucky_hour_for(now: datetime | None = None) -> int:
    """The lucky hour (0-23 UTC) for the day containing ``now``."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = now.astimezone(timezone.utc).strftime("%Y-%m-%d")
    return int(hashlib.sha256(day.encode()).hexdigest(), 16) % 24


def lucky_hour_label(now: datetime | None = None) -> str:
    hour = lucky_hour_for(now)
    return f"{hour:02d}:00–{(hour + 1) % 24:02d}:00 UTC"


def is_lucky_hour(now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).hour == lucky_hour_for(now)


def lucky_multiplier(now: datetime | None = None) -> int:
    return LUCKY_MULTIPLIER if is_lucky_hour(now) else 1

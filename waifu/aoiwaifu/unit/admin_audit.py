"""Small in-memory audit trail shared by owner and staff controls."""
from __future__ import annotations

from datetime import datetime

AUDIT_EVENTS: list[str] = []
_MAX_EVENTS = 40


def record_admin_action(line: str) -> str:
    """Record one already-authorized admin action and return its display row."""
    stamp = datetime.now().strftime("%H:%M:%S")
    entry = f"{stamp} · {str(line)}"
    AUDIT_EVENTS.append(entry)
    del AUDIT_EVENTS[:-_MAX_EVENTS]
    return entry

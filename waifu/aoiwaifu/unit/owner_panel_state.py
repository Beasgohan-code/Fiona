"""Small in-memory state stores used by the interactive owner panel."""

from __future__ import annotations

import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class PendingConfirmation:
    """One short-lived, one-use confirmation for a high-impact action."""

    action: str
    token: str
    expires_at: float


class OwnerPanelConfirmations:
    """Issue single-use confirmation tokens scoped to an owner and action."""

    def __init__(
        self,
        ttl_seconds: int = 90,
        *,
        clock: Callable[[], float] | None = None,
        token_factory: Callable[[], str] | None = None,
    ) -> None:
        if int(ttl_seconds) <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = int(ttl_seconds)
        self._clock = clock or time.monotonic
        self._token_factory = token_factory or (lambda: secrets.token_urlsafe(8))
        self._pending: dict[int, PendingConfirmation] = {}

    def issue(self, owner_id: int, action: str) -> PendingConfirmation:
        """Replace any earlier prompt for this owner and return a fresh token."""
        uid = int(owner_id)
        action_name = str(action or "").strip()
        if uid <= 0:
            raise ValueError("owner_id must be positive")
        if not action_name or ":" in action_name:
            raise ValueError("action must be a non-empty callback-safe name")
        pending = PendingConfirmation(
            action=action_name,
            token=str(self._token_factory()),
            expires_at=self._clock() + self.ttl_seconds,
        )
        self._pending[uid] = pending
        return pending

    def consume(self, owner_id: int, action: str, token: str) -> str:
        """Validate and consume a prompt once; return accepted/expired/stale/missing."""
        uid = int(owner_id)
        pending = self._pending.get(uid)
        if pending is None:
            return "missing"
        if self._clock() >= pending.expires_at:
            self._pending.pop(uid, None)
            return "expired"
        if pending.action != str(action or "") or not hmac.compare_digest(
            pending.token, str(token or "")
        ):
            return "stale"
        self._pending.pop(uid, None)
        return "accepted"

    def clear(self, owner_id: int) -> None:
        """Invalidate any prompt for an owner, for example on session reset."""
        self._pending.pop(int(owner_id), None)


class ExpiringOwnerFlows:
    """Owner-scoped multi-step flow state with a sliding idle timeout."""

    def __init__(
        self,
        ttl_seconds: int = 600,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if int(ttl_seconds) <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = int(ttl_seconds)
        self._clock = clock or time.monotonic
        self._states: dict[int, dict] = {}

    def set(self, owner_id: int, state: dict) -> dict:
        """Start or replace a flow, returning its stored mutable state."""
        uid = int(owner_id)
        if uid <= 0:
            raise ValueError("owner_id must be positive")
        stored = dict(state)
        stored["_expires_at"] = self._clock() + self.ttl_seconds
        self._states[uid] = stored
        return stored

    def get(self, owner_id: int, default=None):
        """Return a live flow and refresh its idle deadline, or expire it."""
        uid = int(owner_id)
        state = self._states.get(uid)
        if state is None:
            return default
        now = self._clock()
        try:
            expires_at = float(state.get("_expires_at", 0))
        except (TypeError, ValueError):
            expires_at = 0
        if now >= expires_at:
            self._states.pop(uid, None)
            return default
        state["_expires_at"] = now + self.ttl_seconds
        return state

    def pop(self, owner_id: int, default=None):
        """Remove a flow, returning its state if present."""
        return self._states.pop(int(owner_id), default)

    def clear(self) -> None:
        self._states.clear()


__all__ = ["ExpiringOwnerFlows", "OwnerPanelConfirmations", "PendingConfirmation"]

"""Serialize the owner-controlled music lifecycle and playback starts."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager


logger = logging.getLogger(__name__)


class MusicStateChanged(RuntimeError):
    """A pending confirmation no longer reflects the current music state."""


class MusicController:
    def __init__(self):
        self.enabled = False
        self.desired = False
        self._lock = asyncio.Lock()
        self._playback_condition = asyncio.Condition()
        self._active_starts = 0
        self._start = None
        self._stop = None
        self._store = None

    def configure(self, start, stop, store):
        self._start, self._stop, self._store = start, stop, store

    async def initialize(self):
        try:
            doc = await self._store.find_one({"_id": "music"})
            desired = bool(doc.get("enabled", True)) if doc else True
        except Exception:
            # Keep the bot usable but never silently start music when its saved state is unknown.
            logger.warning("Could not read saved music state; keeping music off.", exc_info=True)
            desired = False
        self.desired = desired
        if desired:
            async with self._lock:
                try:
                    await self._start()
                    self.enabled = True
                except Exception:
                    await self._stop()
                    self.enabled = False
                    raise

    @asynccontextmanager
    async def playback(self):
        """Allow concurrent groups while preventing new starts during shutdown."""
        async with self._playback_condition:
            allowed = self.enabled
            if allowed:
                self._active_starts += 1
        try:
            yield allowed
        finally:
            if allowed:
                async with self._playback_condition:
                    self._active_starts -= 1
                    self._playback_condition.notify_all()

    async def set_enabled(self, enabled, *, expected=None):
        async with self._lock:
            if expected is not None and self.enabled != expected:
                raise MusicStateChanged("Music state changed since confirmation.")
            if self._store is None or self._start is None or self._stop is None:
                raise RuntimeError("Music control is not ready yet.")
            if enabled:
                if self.enabled:
                    return
                try:
                    await self._start()
                    await self._store.update_one({"_id": "music"}, {"$set": {"enabled": True}}, upsert=True)
                except Exception:
                    await self._stop()
                    raise
                self.desired = True
                async with self._playback_condition:
                    self.enabled = True
            else:
                # Persist first so a restart during shutdown cannot resume playback.
                await self._store.update_one({"_id": "music"}, {"$set": {"enabled": False}}, upsert=True)
                self.desired = False
                async with self._playback_condition:
                    self.enabled = False
                    await self._playback_condition.wait_for(lambda: self._active_starts == 0)
                await self._stop()


music_control = MusicController()

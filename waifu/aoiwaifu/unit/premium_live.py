"""Bounded, best-effort live refresh for recently opened premium panels."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict

logger = logging.getLogger(__name__)


class PremiumPanelTracker:
    def __init__(self, get_state, render, *, interval=10, ttl=1800, limit=256):
        self.get_state = get_state
        self.render = render
        self.interval = interval
        self.ttl = ttl
        self.limit = limit
        self.panels = OrderedDict()
        self.task = None

    def register(self, message, user_id, mode, lang, state):
        chat = getattr(message, "chat", None)
        chat_id, message_id = getattr(chat, "id", None), getattr(message, "id", None)
        if chat_id is None or message_id is None:
            return
        key = (chat_id, message_id)
        self.panels[key] = {"message": message, "user_id": int(user_id), "mode": mode,
                            "lang": lang, "state": state, "expires": time.monotonic() + self.ttl,
                            "lock": asyncio.Lock()}
        self.panels.move_to_end(key)
        while len(self.panels) > self.limit:
            self.panels.popitem(last=False)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run(), name="premium-panel-refresh")

    async def refresh_once(self):
        semaphore = asyncio.Semaphore(8)

        async def refresh(key, entry):
            async with semaphore:
                if self.panels.get(key) is not entry:
                    return
                if entry["expires"] <= time.monotonic():
                    self.panels.pop(key, None)
                    return
                try:
                    async with entry["lock"]:
                        if self.panels.get(key) is not entry:
                            return
                        state = await asyncio.wait_for(self.get_state(entry["user_id"]), timeout=8)
                        if state == entry["state"]:
                            return
                        if await asyncio.wait_for(self.render(entry, state), timeout=8):
                            entry["state"] = state
                except Exception:
                    logger.warning("Premium panel refresh failed; will retry", exc_info=True)

        await asyncio.gather(*(refresh(key, entry) for key, entry in list(self.panels.items())))

    async def _run(self):
        try:
            while self.panels:
                await asyncio.sleep(self.interval)
                await self.refresh_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Premium panel refresh worker stopped")

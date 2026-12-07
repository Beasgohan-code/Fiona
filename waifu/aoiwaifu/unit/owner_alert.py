"""Best-effort owner DMs for payment and settlement paths that need a human.

Rollback-failure branches across the wallet, market, gift and auction modules
are logged today — which nobody reads at 3 AM. This module DMs the bot owner a
compact card instead.

Design rules:
- Never raises. A Telegram failure here must not break the money path.
- Cooldown-deduped per ``key`` so a persistent bug cannot spam the owner.
- ``OWNER_ID`` of 0 (unconfigured) silently disables alerts.

Mirrors ``AoiMusic.utils.notify`` (the Music-side notifier) with the Waifu
side's own config: an integer ``OWNER_ID`` and Richgram panels.
"""

from __future__ import annotations

import logging
import time

from pyrogram import enums

from aoiwaifu import OWNER_ID, app
from aoiwaifu.unit.rich_ui import premium_text, rich_card, rich_quote, send_panel

LOGGER = logging.getLogger(__name__)

_COOLDOWN_SECONDS = 300
_cooldowns: dict[str, float] = {}


def _gc_cooldowns(now: float) -> None:
    if len(_cooldowns) <= 256:
        return
    stale = [key for key, seen in _cooldowns.items() if now - seen > _COOLDOWN_SECONDS * 2]
    for key in stale:
        _cooldowns.pop(key, None)


async def notify_owner_alert(key: str, title: str, detail: str = "") -> bool:
    """DM the owner a short alert card. Returns True when a message was sent.

    ``key`` is the cooldown bucket — alerts with a fresh ``key`` always go out;
    repeats of the same ``key`` inside the cooldown window are dropped.
    """
    try:
        owner = int(OWNER_ID or 0)
    except (TypeError, ValueError):
        owner = 0
    if owner <= 0:
        return False
    now = time.monotonic()
    last = _cooldowns.get(key)
    if last is not None and now - last < _COOLDOWN_SECONDS:
        return False
    _cooldowns[key] = now
    _gc_cooldowns(now)

    lines = [str(title or "Alert").strip()]
    if detail:
        lines.append(str(detail).strip())
    lines.append(time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()))
    text = premium_text(rich_card("Nyxa alert", rich_quote("\n".join(lines)), "🚨"))
    try:
        await send_panel(app, owner, text, parse_mode=enums.ParseMode.HTML)
        return True
    except Exception as exc:
        LOGGER.warning("owner alert %r failed: %s", key, exc)
        return False

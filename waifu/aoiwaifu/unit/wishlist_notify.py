"""DM collectors on someone's wishlist when a character they saved hits auction.

The wishlist (``/wishlist``) exists so players can track characters they want —
until now nothing ever used it, so a wishlisted character could be up for
auction and nobody who cared would know. This module closes that loop: when an
auction goes live, every collector whose wishlist holds the character gets a
best-effort DM pointing at the listing.

Design rules:
- Never raises. A broken notification must not break the auction flow.
- Skip the seller (they already know) and fail closed for blocklisted users —
  a user we cannot clear is never DM'd.
- Capped at ``_MAX_NOTIFY`` DMs per auction so a huge watcher list cannot turn
  one listing into a broadcast storm.
"""

from __future__ import annotations

import logging
import time

from pyrogram import enums

from aoiwaifu import user_collection
from aoiwaifu.unit.rich_ui import premium_text, rich_card, rich_quote, send_panel

LOGGER = logging.getLogger(__name__)

_MAX_NOTIFY = 200


def _id_candidates(value) -> list:
    """Match legacy storage: raw string, zero-padded string and bare int."""
    raw = str(value or "").strip()
    candidates = [raw]
    if raw.isdigit():
        candidates.extend((raw.zfill(2), int(raw)))
    return list(dict.fromkeys(candidates))


def _field(character: dict, key: str) -> str:
    return str((character or {}).get(key) or "").strip()


async def notify_wishlisters(client, *, character_id, character, auction_id, start_price, ends_at, seller_id=None) -> int:
    """Best-effort DM to every collector whose wishlist holds this character.

    Returns the number of DMs sent. Never raises.
    """
    try:
        candidates = _id_candidates(character_id)
        if not candidates or candidates == [""]:
            return 0
        try:
            from aoiwaifu.admin.blocklist import is_user_blocklisted
        except Exception as exc:
            LOGGER.warning("wishlist notify: blocklist unavailable, skipping: %s", exc)
            return 0

        name = _field(character, "name") or "Unknown character"
        anime = _field(character, "anime") or "Unknown series"
        code = str(auction_id or "")[:12]
        try:
            minutes = max(1, int((float(ends_at or 0) - time.time()) / 60))
        except (TypeError, ValueError, OverflowError):
            minutes = None
        body_lines = [
            f"{name} · {anime}",
            f"Auction #{code} is live",
            f"Starting bid: {int(start_price or 0):,} coins",
        ]
        if minutes is not None:
            body_lines.append(f"Ends in ~{minutes} minutes")
        body_lines.append(f"Bid with /bid {code} <amount> — or browse /auctions")
        text = premium_text(rich_card("Wishlist alert", rich_quote("\n".join(body_lines)), "💖"))

        cursor = user_collection.find({"wishlist": {"$in": candidates}}, {"id": 1}).limit(_MAX_NOTIFY)
        notified = 0
        async for doc in cursor:
            try:
                uid = int((doc or {}).get("id"))
            except (TypeError, ValueError):
                continue
            if seller_id is not None and uid == int(seller_id):
                continue
            try:
                if await is_user_blocklisted(uid):
                    continue
            except Exception:
                # Fail closed — a user we cannot clear is never DM'd.
                continue
            try:
                await send_panel(client, uid, text, parse_mode=enums.ParseMode.HTML)
                notified += 1
            except Exception as exc:
                LOGGER.warning("wishlist notify to user %s failed: %s", uid, exc)
        if notified:
            LOGGER.info("auction %s: wishlist alert sent to %d collector(s)", code, notified)
        return notified
    except Exception as exc:
        LOGGER.warning("wishlist notify failed for auction %s: %s", auction_id, exc)
        return 0

#!/usr/bin/env python3
"""One-off backfill: retroactively pay the 20,000-coin /bio bonus.

Background: the bio bonus originally paid only 8 ⭐ Stars. From the
Stars+coins release onwards it pays 8 ⭐ + 20,000 💰 in one write. Everyone
who claimed BEFORE that release got the Stars but never the coins — and
cannot re-claim (the ``bio_bonus_claimed`` flag was already set).

This script pays exactly the missing 20,000 coins once per legacy claimant,
guarded by a new ``bio_bonus_coins_paid`` flag so it is safe to re-run.

Claims made on/after your release's actual deploy timestamp already include
the coins and MUST be excluded — pass ``--before`` with the deploy time
(e.g. the Stars+coins release date, 2026-11-26, or your real deploy time):

    python backfill_bio_bonus.py                        # dry run — report only
    python backfill_bio_bonus.py --before 2026-11-27    # dry run with cutoff
    python backfill_bio_bonus.py --before 2026-11-27 --apply

Notes:
  * ``--before`` is required with --apply.
  * The cutoff is inclusive of older claims (``bio_bonus_at < before``).
  * bio_bonus_at missing/invalid → row is reported and skipped, not paid.
  * No user balance is touched unless --apply is passed; every write is
    idempotent via the bio_bonus_coins_paid flag.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for package_path in (str(ROOT / "music"), str(ROOT / "waifu")):
    if package_path not in sys.path:
        sys.path.insert(0, package_path)
import os
os.environ.setdefault("SET_CMDS", "False")
os.environ.setdefault("EXTRA_PLUGINS", "False")

from aoiwaifu import user_collection  # noqa: E402

RETRO_COINS = 20_000


async def main() -> int:
    args = sys.argv[1:]
    apply = "--apply" in args
    before = None
    for i, arg in enumerate(args):
        if arg == "--before" and i + 1 < len(args):
            before = args[i + 1].strip()
    if apply and not before:
        print("refusing: --apply requires --before YYYY-MM-DD (the Stars+coins deploy date)")
        return 2

    cutoff = None
    if before:
        try:
            cutoff = datetime.strptime(before, "%Y-%m-%d")
        except ValueError:
            print(f"bad --before date: {before!r} (want YYYY-MM-DD)")
            return 2

    query = {"bio_bonus_claimed": True, "bio_bonus_coins_paid": {"$ne": True}}
    candidates = []
    skipped_no_date = 0
    async for doc in user_collection.find(query, {"id": 1, "bio_bonus_at": 1, "balance": 1}):
        claimed_at = doc.get("bio_bonus_at")
        if not isinstance(claimed_at, datetime):
            skipped_no_date += 1
            continue
        if cutoff is not None and not claimed_at < cutoff:
            continue
        candidates.append((doc["id"], claimed_at))

    print(f"legacy bio-bonus claimants missing the 20,000-coin payout: {len(candidates)}")
    if skipped_no_date:
        print(f"skipped (bio_bonus_at missing/not a datetime): {skipped_no_date}")
    if not candidates:
        return 0
    oldest = min(c[1] for c in candidates)
    newest = max(c[1] for c in candidates)
    print(f"claim window: {oldest.isoformat()} .. {newest.isoformat()}")
    total = len(candidates) * RETRO_COINS
    print(f"total to pay out: {total:,} coins")

    if not apply:
        print("dry run — re-run with --before YYYY-MM-DD --apply to pay")
        return 0

    paid = 0
    for user_id, _ in candidates:
        res = await user_collection.update_one(
            {"id": int(user_id), "bio_bonus_claimed": True, "bio_bonus_coins_paid": {"$ne": True}},
            {"$inc": {"balance": RETRO_COINS}, "$set": {"bio_bonus_coins_paid": True, "bio_bonus_coins_paid_at": datetime.utcnow()}},
        )
        if getattr(res, "modified_count", 0):
            paid += 1
    print(f"paid {paid} user(s) × {RETRO_COINS:,} coins = {paid * RETRO_COINS:,} coins")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

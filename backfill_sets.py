#!/usr/bin/env python3
"""One-off backfill: grant anime-set completion rewards to legacy users.

Users who completed a set after catching every character of an anime before
the sets feature shipped never received the badge or the 2,500-coin payout.
This script finds them and applies the same atomic award the live code path
uses. It is DRY-RUN BY DEFAULT and safe to re-run (``$ne`` guard — no user can
be paid twice for the same set).

Usage (on the deployed host, with the usual environment variables set):

    python backfill_sets.py              # report only, writes nothing
    python backfill_sets.py --limit 25   # dry-run over the first 25 users
    python backfill_sets.py --apply      # actually pay out + add badges
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for package_path in (str(ROOT / "music"), str(ROOT / "waifu")):
    if package_path not in sys.path:
        sys.path.insert(0, package_path)
os.environ.setdefault("SET_CMDS", "False")
os.environ.setdefault("EXTRA_PLUGINS", "False")

from aoiwaifu import collection, user_collection  # noqa: E402
from aoiwaifu.unit.anime_sets import SET_COMPLETE_REWARD, pending_set_awards  # noqa: E402


async def main() -> int:
    args = sys.argv[1:]
    apply = "--apply" in args
    limit = None
    for i, arg in enumerate(args):
        if arg == "--limit" and i + 1 < len(args):
            limit = int(args[i + 1])

    # Catalog totals in one pass — no count_documents per anime per user.
    pipeline = [{"$group": {"_id": "$anime", "count": {"$sum": 1}}}]
    docs = await collection.aggregate(pipeline).to_list(length=None)
    catalog_counts = {d["_id"]: int(d["count"]) for d in docs if d.get("_id")}
    print(f"catalog: {len(catalog_counts)} anime titles")

    cursor = user_collection.find(
        {"characters.0": {"$exists": True}},
        {"id": 1, "characters": 1, "anime_sets_completed": 1},
    )
    scanned = awarded = users_with_pending = 0
    async for user in cursor:
        scanned += 1
        if limit is not None and scanned > limit:
            break
        pending = pending_set_awards(
            user.get("characters") or [],
            catalog_counts,
            user.get("anime_sets_completed") or [],
        )
        if not pending:
            continue
        users_with_pending += 1
        for anime in pending:
            if apply:
                res = await user_collection.find_one_and_update(
                    {"id": int(user["id"]), "anime_sets_completed": {"$ne": anime}},
                    {
                        "$addToSet": {"anime_sets_completed": anime},
                        "$inc": {"balance": SET_COMPLETE_REWARD},
                    },
                )
                if res is None:
                    continue  # concurrently awarded elsewhere — never double-pay
            awarded += 1
        print(
            f"user {user.get('id')}: {'awarded' if apply else 'would award'} "
            f"{len(pending)} set(s): {', '.join(pending)}"
        )
    print(
        f"scanned={scanned} users_with_pending={users_with_pending} "
        f"{'awarded' if apply else 'pending'}={awarded} (+{SET_COMPLETE_REWARD:,} coins each)"
    )
    if not apply:
        print("dry run — re-run with --apply to pay out")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

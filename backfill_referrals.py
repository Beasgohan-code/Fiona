#!/usr/bin/env python3
"""One-off backfill: normalize legacy referral rows so the unique index holds.

Background: the referrals collection historically stored ``referred_id``
and ``referrer_id`` with mixed types — integers, numeric strings, doubles.
The live claim path upserts on ``{'referred_id': <int>}``, so a legacy
string-typed row does NOT match and a duplicate claim is inserted, paying
the referrer twice. The startup index is partial (``$type: number``) and
does not stop string-typed duplicates either.

This script (DRY-RUN BY DEFAULT), from the deployed host with the usual
environment variables set:

    python backfill_referrals.py                  # report only, no writes
    python backfill_referrals.py --apply          # normalize string→int rows
    python backfill_referrals.py --apply --void-duplicates
    python backfill_referrals.py --build-index    # unique index (after dedupe)

What each step does:
  * normalize — every convertible string/double referred_id/referrer_id
    becomes an int64 (the same type the live code writes).
  * dedupe report — rows sharing one normalized referred_id are listed;
    the earliest-created row is canonical, the rest earned a double payout.
    With --void-duplicates the extras are stamped ``void: true`` (data
    integrity marker ONLY — user balances are NEVER adjusted; a referrer's
    historical overpayment may have been spent, so rebalancing is a manual
    decision).
  * --build-index — drops the old partial index and creates a full unique
    index on referred_id. Requires zero remaining duplicates among
    normalized rows (run --apply --void-duplicates first).

The script never edits user documents except the optional void marker on
duplicate referral rows themselves.
"""
from __future__ import annotations

import asyncio
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for package_path in (str(ROOT / "music"), str(ROOT / "waifu")):
    if package_path not in sys.path:
        sys.path.insert(0, package_path)
import os
os.environ.setdefault("SET_CMDS", "False")
os.environ.setdefault("EXTRA_PLUGINS", "False")

from aoiwaifu import db  # noqa: E402

referrals_collection = db["referrals"]


def _to_int(value):
    """Normalize int-like values (int/float/numeric string) to int, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        s = value.strip()
        return int(s) if s.isdigit() else None
    return None


async def main() -> int:
    args = sys.argv[1:]
    apply = "--apply" in args
    void_duplicates = "--void-duplicates" in args
    build_index = "--build-index" in args

    rows = []
    async for doc in referrals_collection.find({}, {"_id": 1, "referred_id": 1, "referrer_id": 1, "created_at": 1, "void": 1}):
        rows.append(doc)

    print(f"referral rows scanned: {len(rows)}")

    # ---- Step 1: classify + normalize ----
    normalize_ops = 0
    invalid = []
    normalized = {}
    for doc in rows:
        rid = _to_int(doc.get("referred_id"))
        xid = _to_int(doc.get("referrer_id"))
        if rid is None:
            invalid.append((doc.get("_id"), doc.get("referred_id")))
            continue
        normalized[doc["_id"]] = (rid, xid)
        orig_rid, orig_xid = doc.get("referred_id"), doc.get("referrer_id")
        needs = (rid != orig_rid) or (doc.get("referrer_id") is not None and xid != orig_xid)
        if needs:
            normalize_ops += 1
            if apply:
                set_doc = {"referred_id": rid}
                if xid is not None:
                    set_doc["referrer_id"] = xid
                await referrals_collection.update_one({"_id": doc["_id"]}, {"$set": set_doc})
    print(f"rows needing normalization (string/double → int): {normalize_ops}")
    if invalid:
        print(f"WARNING: {len(invalid)} row(s) have a non-numeric referred_id (list: {invalid[:10]}); left untouched")

    # ---- Step 2: duplicate detection on normalized values ----
    by_rid = defaultdict(list)
    for doc in rows:
        rid, _ = normalized.get(doc["_id"], (None, None))
        if rid is None:
            continue
        by_rid[rid].append(doc)

    duplicates = [(rid, docs) for rid, docs in by_rid.items() if len(docs) > 1]
    if duplicates:
        print(f"WARNING: {len(duplicates)} referred_id(s) have duplicate rows (double-paid referrers):")
        extras_to_void = []
        for rid, docs in sorted(duplicates):
            docs.sort(key=lambda d: (d.get("created_at") or 0, str(d.get("_id"))))
            canonical, extras = docs[0], docs[1:]
            for extra in extras:
                print(f"  rid={rid}: canonical _id={canonical.get('_id')} — duplicate _id={extra.get('_id')} (referrer {extra.get('referrer_id')})")
                extras_to_void.append(extra)
        if void_duplicates:
            if not apply:
                print("re-run with --apply --void-duplicates to stamp duplicates as void")
            else:
                for extra in extras_to_void:
                    await referrals_collection.update_one({"_id": extra["_id"]}, {"$set": {"void": True}})
                print(f"stamped {len(extras_to_void)} duplicate row(s) as void:true (balances NOT adjusted)")
        remaining = len(duplicates) if not (void_duplicates and apply) else 0
    else:
        print("no duplicate referred_id values — index can be built")
        remaining = 0

    # ---- Step 3: full unique index ----
    if build_index:
        if remaining:
            print(f"REFUSING to build the index: {remaining} duplicate group(s) still present — run --apply --void-duplicates first")
            return 1
        try:
            await referrals_collection.drop_index("referred_id_1")
        except Exception as exc:
            print(f"(drop index skipped: {exc})")
        await referrals_collection.create_index("referred_id", unique=True)
        print("created unique index on referred_id (all rows are normalized ints)")

    if not apply and not build_index:
        print("dry run — re-run with --apply (normalize/void) and/or --build-index")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

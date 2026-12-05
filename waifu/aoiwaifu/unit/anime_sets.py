"""Per-anime collection sets with one-time completion rewards.

Every anime in the catalog defines a "set". Completing every distinct
character of an anime grants a one-time coin payout and a permanent
badge stored on the user document under ``anime_sets_completed``.
"""

import html
import logging
from collections import defaultdict

from aoiwaifu import collection, user_collection

logger = logging.getLogger(__name__)

SET_COMPLETE_REWARD = 2_500


def owned_anime_ids(characters):
    """Return {anime_title: {distinct str(id)}} for every valid owned entry."""
    owned = defaultdict(set)
    for char in characters or []:
        if not isinstance(char, dict):
            continue
        anime = str(char.get("anime") or "").strip()
        cid = char.get("id")
        if not anime or cid is None:
            continue
        owned[anime].add(str(cid))
    return owned


def set_progress(characters, catalog_counts):
    """Join owned ids against catalog totals.

    Anime with no catalog entry (deleted catalog rows, typos in legacy
    data) are skipped — otherwise their users could never see or finish
    the set. Duplicate copies never overfill a set.
    """
    owned = owned_anime_ids(characters)
    rows = []
    for anime, ids in owned.items():
        total = int((catalog_counts or {}).get(anime) or 0)
        if total <= 0:
            continue
        have = min(len(ids), total)
        rows.append(
            {
                "anime": anime,
                "owned": have,
                "total": total,
                "percent": int(have * 100 / total),
                "complete": have >= total,
            }
        )
    rows.sort(key=lambda r: (-r["percent"], -r["owned"], r["anime"].lower()))
    return rows


def closest_incomplete(rows, limit: int = 5):
    """The incomplete sets closest to completion, most progressed first."""
    return [r for r in rows if not r["complete"]][: max(0, int(limit))]


def completed_titles(rows):
    return [r["anime"] for r in rows if r["complete"]]


def pending_set_awards(characters, catalog_counts, already_completed):
    """Pure: which complete sets still lack a badge for this user?

    ``characters`` — the user's stored list; ``catalog_counts`` —
    {anime_title: catalog_total}; ``already_completed`` — titles already in
    the user's ``anime_sets_completed`` list. Used by the legacy backfill
    (and unit-tested directly).
    """
    rows = set_progress(characters, catalog_counts)
    done = {str(t).strip() for t in (already_completed or [])}
    return [r["anime"] for r in rows if r["complete"] and r["anime"] not in done]


async def fetch_catalog_counts(anime_titles):
    """Count catalog characters per anime title (exact match, like /harem)."""
    titles = list(dict.fromkeys(anime_titles))
    if not titles:
        return {}
    cursor = collection.aggregate(
        [
            {"$match": {"anime": {"$in": titles}}},
            {"$group": {"_id": "$anime", "count": {"$sum": 1}}},
        ]
    )
    docs = await cursor.to_list(length=None)
    return {d["_id"]: int(d.get("count", 0)) for d in docs if d.get("_id")}


async def apply_set_completion(user_id, characters_after_catch, anime):
    """Award the one-time set payout for ``anime``; return a caption line or None.

    Atomic: ``$addToSet`` under a ``{anime_sets_completed: {$ne: anime}}``
    filter means two concurrent catches of the same anime can never
    double-award. Call with the post-catch character list (the update that
    stored the catch must already be committed).
    """
    anime = str(anime or "").strip()
    if not anime:
        return None
    owned = owned_anime_ids(characters_after_catch).get(anime) or set()
    if not owned:
        return None
    total = await collection.count_documents({"anime": anime})
    if total <= 0 or len(owned) < total:
        return None
    try:
        res = await user_collection.find_one_and_update(
            {"id": int(user_id), "anime_sets_completed": {"$ne": anime}},
            {
                "$addToSet": {"anime_sets_completed": anime},
                "$inc": {"balance": SET_COMPLETE_REWARD},
            },
        )
    except Exception as exc:
        logger.warning("set completion award failed for user=%s anime=%r: %s", user_id, anime, exc)
        return None
    if res is None:
        return None  # badge already issued
    logger.info("set complete: user=%s anime=%r (+%s coins)", user_id, anime, SET_COMPLETE_REWARD)
    return (
        f"🏅 <b>SET COMPLETE</b> · <b>{html.escape(anime)}</b> — "
        f"<code>+{SET_COMPLETE_REWARD:,}</code> coins &amp; badge"
    )

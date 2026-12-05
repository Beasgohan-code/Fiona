"""/reftop — the top referrers board, aggregated from the referrals log."""
from __future__ import annotations

import html

from pyrogram import Client, enums, filters
from pyrogram.types import Message

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import get_blocklisted_id_variants
from aoiwaifu.modules.referral import referrals_collection
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr_panel
from aoiwaifu.unit.rich_ui import (
    premium_text,
    reply_panel,
    rich_card,
    rich_table,
)

TOP_N = 10


@app.on_message(filters.command(["reftop"]))
async def reftop_command(client: Client, message: Message):
    lang = await get_effective_lang(message)
    blocked = {int(uid) for uid in await get_blocklisted_id_variants()}
    # Normalize older string IDs and count each referral once, using the
    # earliest non-void record (the same rule used by the referral backfill).
    rows = await referrals_collection.aggregate([
        {"$match": {"void": {"$ne": True}}},
        {"$project": {
            "created_at": 1,
            **{key: {"$convert": {"input": f"${key}", "to": "long", "onError": None, "onNull": None}}
               for key in ("referrer_id", "referred_id")},
        }},
        {"$match": {"referrer_id": {"$gt": 0}, "referred_id": {"$gt": 0}}},
        {"$sort": {"created_at": 1, "_id": 1}},
        {"$group": {"_id": "$referred_id", "referrer_id": {"$first": "$referrer_id"}}},
        {"$match": {"referrer_id": {"$nin": sorted(blocked)}}},
        {"$group": {"_id": "$referrer_id", "count": {"$sum": 1}}},
        {"$sort": {"count": -1, "_id": 1}},
        {"$limit": TOP_N},
    ]).to_list(length=TOP_N)
    if not rows:
        card = rich_card("TOP REFERRERS", "No referrals yet — be the first! Share your link with <code>/refer</code>.", "👑")
        return await reply_panel(message, premium_text(tr_panel(card, lang)), parse_mode=enums.ParseMode.HTML)

    ids = [int(r["_id"]) for r in rows if r.get("_id")]
    users = {}
    if ids:
        async for doc in user_collection.find({"id": {"$in": ids}}, {"id": 1, "first_name": 1}):
            users[int(doc["id"])] = html.escape(str(doc.get("first_name") or f"User {doc['id']}")[:18])
    table_rows = []
    for rank, row in enumerate(rows, 1):
        uid = int(row["_id"])
        name = users.get(uid, f"User {uid}")
        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"{rank}.")
        table_rows.append([medal, f'<a href="tg://user?id={uid}">{name}</a>', f"<code>{int(row['count']):,}</code>"])
    body = rich_table(("RANK", "REFERRER", "REFERRALS"), table_rows)
    card = rich_card("TOP REFERRERS", body, "👑")
    await reply_panel(message, premium_text(tr_panel(card, lang)), parse_mode=enums.ParseMode.HTML)

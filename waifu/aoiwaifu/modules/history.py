"""/history — a private view of your most recent completed trades."""
from __future__ import annotations

import html
import logging
from datetime import datetime

from pyrogram import Client, enums, filters
from pyrogram.types import Message

from aoiwaifu import app, db
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.rich_ui import premium_text, reply_notice, reply_panel, rich_card

HISTORY_LIMIT = 10
logger = logging.getLogger(__name__)
_indexes_ready = False


async def _ensure_indexes():
    global _indexes_ready
    if _indexes_ready:
        return
    try:
        for field in ("sender_id", "receiver_id"):
            await db["trade_log"].create_index([(field, 1), ("ts", -1)])
    except Exception as exc:
        logger.warning("Could not create trade history indexes: %s", exc)
    else:
        _indexes_ready = True


def _trade_entry(doc: dict, uid: int) -> str:
    given, received = ("sender", "receiver") if doc.get("sender_id") == uid else ("receiver", "sender")

    def character(side):
        name = html.escape(str(doc.get(f"{side}_char_name") or "Unknown")[:80])
        char_id = html.escape(str(doc.get(f"{side}_char_id") or "?")[:20])
        return f"<b>{name}</b> <code>#{char_id}</code>"

    when = doc.get("ts")
    date_line = f"\n<i>{when:%Y-%m-%d} UTC</i>" if isinstance(when, datetime) else ""
    return f"📤 Gave {character(given)}\n📥 Received {character(received)}{date_line}"


@app.on_message(filters.command("history"))
async def history_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    if message.chat.type != enums.ChatType.PRIVATE:
        return await reply_notice(message, tr("Open /history in a private chat with Nyxa to see your trades.", lang))
    uid = int(message.from_user.id)
    await _ensure_indexes()
    docs = await db["trade_log"].find(
        {"$or": [{"sender_id": uid}, {"receiver_id": uid}]}
    ).sort("ts", -1).limit(HISTORY_LIMIT).to_list(length=HISTORY_LIMIT)
    body = "\n\n".join(_trade_entry(doc, uid) for doc in docs)
    if not docs:
        body = "No completed trades recorded yet. Use <code>/trade</code> to make an offer."
    card = rich_card("Trade history", body, "🔁")
    await reply_panel(message, premium_text(tr_panel(card, lang)), parse_mode=enums.ParseMode.HTML)

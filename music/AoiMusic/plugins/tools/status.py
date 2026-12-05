"""Owner-only, privacy-safe operational health summary for the merged bot."""

from __future__ import annotations

import asyncio
import html
import time

from pyrogram import filters
from pyrogram.types import Message

import config
from AoiMusic import app, userbot
from AoiMusic.core import mongo as music_mongo
from AoiMusic.core.call import AoiCall
from AoiMusic.misc import _boot_
from AoiMusic.utils.rich_msg import send_rich
from aoiwaifu.unit.rich_ui import rich_card, rich_quote


async def _probe_mongo(client) -> str:
    if client is None:
        return "not configured"
    try:
        await asyncio.wait_for(client.admin.command("ping"), timeout=3.5)
        return "online"
    except Exception:
        return "unavailable"


def _owner_ids() -> set[int]:
    values = getattr(config, "OWNER_ID", None) or ()
    if isinstance(values, (int, str)):
        values = (values,)
    try:
        ids = {int(value) for value in values}
    except (TypeError, ValueError):
        ids = set()
    try:
        from aoiwaifu import OWNER_ID as collector_owners

        if isinstance(collector_owners, (int, str)):
            collector_owners = (collector_owners,)
        ids.update(int(value) for value in (collector_owners or ()))
    except Exception:
        pass
    return ids


@app.on_message(filters.command("status") & filters.private)
async def owner_status(client, message: Message):
    user = getattr(message, "from_user", None)
    if user is None or int(user.id) not in _owner_ids():
        return await send_rich(
            message.chat.id,
            "<blockquote>🔒 This operational status command is owner-only.</blockquote>",
            reply_to=getattr(message, "id", None),
        )

    collection_client = None
    try:
        import aoiwaifu

        collection_client = getattr(aoiwaifu, "ddw", None)
    except Exception:
        pass

    music_db, collection_db = await asyncio.gather(
        _probe_mongo(getattr(music_mongo, "_mongo_async_", None)),
        _probe_mongo(collection_client),
    )
    assistants = list(getattr(userbot, "clients", ()) or ())
    connected_assistants = sum(bool(getattr(item, "is_connected", False)) for item in assistants)
    bot_state = "connected" if bool(getattr(app, "is_connected", False)) else "disconnected"
    elapsed = max(0, int(time.time() - _boot_))
    hours, remainder = divmod(elapsed, 3600)
    minutes, seconds = divmod(remainder, 60)
    voice_state = "ready" if getattr(AoiCall, "calls", None) else "not started"
    text = (
        f"<b>Telegram bot:</b> <code>{bot_state}</code>\n"
        f"<b>Assistant sessions:</b> <code>{connected_assistants}/{len(assistants)} connected</code>\n"
        f"<b>Voice engine:</b> <code>{voice_state}</code>\n"
        f"<b>Music database:</b> <code>{html.escape(music_db)}</code>\n"
        f"<b>Collection database:</b> <code>{html.escape(collection_db)}</code>\n"
        f"<b>Process uptime:</b> <code>{hours}h {minutes}m {seconds}s</code>\n\n"
        "<i>No user records, credentials, or database addresses are shown.</i>"
    )
    await send_rich(
        message.chat.id,
        rich_card("Nyxa service status", rich_quote(text), "🛡️"),
        reply_to=getattr(message, "id", None),
    )

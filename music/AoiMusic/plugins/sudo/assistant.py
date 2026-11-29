#
# Owner/sudo assistant-session management.
#
# /assistant            — status of every configured voice-chat assistant
# /assistant status     — same as above
# /assistant join <target>  — an assistant joins a chat (or invite link / @username)
# /assistant leave <target> — an assistant leaves a chat
# /assistant restart    — reconnect every assistant session (voice streams drop!)
#

import asyncio
import html as _html
import time

from pyrogram import filters
from pyrogram.errors import UserAlreadyParticipant
from pyrogram.types import Message

from AoiMusic import app, userbot
from AoiMusic.misc import SUDOERS
from AoiMusic.core.userbot import assistants, assistantids
from AoiMusic.core.mongo import mongodb
from AoiMusic.utils.rich_msg import reply_note, send_rich

_USAGE = (
    "<b>/assistant</b> — assistant session manager\n"
    "• <code>/assistant status</code> — list every configured assistant\n"
    "• <code>/assistant join &lt;chat id | @username | invite link&gt;</code>\n"
    "• <code>/assistant leave &lt;chat id | @username&gt;</code>\n"
    "• <code>/assistant restart</code> — reconnect all assistant sessions\n"
    "<i>Note: restart drops every active voice stream. Use /reboot for a full restart.</i>"
)


def _first_ready_client():
    if not assistants:
        return None, None
    index = assistants[0]
    return index, userbot.clients[index - 1]


async def _assigned_counts() -> dict[int, int]:
    counts: dict[int, int] = {}
    try:
        async for doc in mongodb.assistants.find({}):
            num = doc.get("assistant")
            if isinstance(num, int) or (isinstance(num, str) and num.isdigit()):
                counts[int(num)] = counts.get(int(num), 0) + 1
    except Exception:
        pass
    return counts


async def _probe(client):
    t0 = time.monotonic()
    try:
        me = await asyncio.wait_for(client.get_me(), timeout=15)
        return True, f"{(time.monotonic() - t0) * 1000:.0f} ms", me
    except Exception:
        return False, "n/a", None


async def _status(client_message: Message):
    counts = await _assigned_counts()
    clients = userbot.clients
    if not clients:
        return await reply_note(client_message, "No assistant sessions configured (STRING_SESSIONS is empty).")

    lines = ["<h4>🤖 <b>ASSISTANT SESSIONS</b></h4>", "<blockquote>"]
    for i, client in enumerate(clients, start=1):
        started = i in assistants
        name = _html.escape(str(getattr(client, "name", "") or f"Assistant #{i}"))
        username = _html.escape(str(getattr(client, "username", "") or "—"))
        uid = getattr(client, "id", 0) or 0
        ping = "n/a"
        online = False
        if started:
            online, ping, _ = await _probe(client)
        chats = counts.get(i, 0)
        state = "<b>online</b>" if online else ("<b>offline</b>" if started else "<b>failed to start</b>")
        lines.append(
            f"#{i} <b>{name}</b>"
            f"<br>👤 @{username} · <code>{uid}</code>"
            f"<br>📡 {state} · 🏓 {ping} · 💬 assigned chats: <b>{chats}</b><br><br>"
        )
    lines.append("</blockquote>")
    healthy = sum(1 for i in assistants if 1 <= i <= len(clients))
    lines.append(f"<i>{healthy}/{len(clients)} sessions healthy · {len(assistantids)} ids cached</i>")
    await send_rich(client_message.chat.id, "".join(lines))


def _parse_target(raw: str):
    raw = raw.strip()
    if raw.lstrip("-").isdigit():
        return int(raw)
    if raw.startswith("https://t.me/") or raw.startswith("t.me/"):
        return raw
    if raw.startswith("@"):
        return raw
    return "@" + raw


async def _assigned_client(chat_id: int):
    """The assistant assigned to this chat, or None — read-only.

    Never calls set_assistant (that writes a fresh assignment to Mongo), so
    using this for a read-only action cannot reroute voice chats.
    """
    try:
        saved = await mongodb.assistants.find_one({"chat_id": int(chat_id)})
    except Exception:
        return None
    num = saved.get("assistant") if saved else None
    if isinstance(num, str) and num.isdigit():
        num = int(num)
    if isinstance(num, int) and 1 <= num <= len(userbot.clients):
        return num, userbot.clients[num - 1]
    return None


async def _pick_client(target):
    """Target -> (assistant_index, client). Numeric chat ids use the chat's
    assigned assistant; anything else (or no assignment) uses the first
    healthy assistant."""
    if isinstance(target, int):
        assigned = await _assigned_client(target)
        if assigned is not None:
            return assigned
    return _first_ready_client()


async def _join(message: Message, raw_target: str):
    if not assistants:
        return await reply_note(message, "No assistant sessions are running.")
    target = _parse_target(raw_target)
    index, client = await _pick_client(target)
    if client is None:
        return await reply_note(message, "No assistant available.")
    try:
        result = await asyncio.wait_for(client.join_chat(target), timeout=30)
        title = _html.escape(str(getattr(result, "title", "") or target))
        await reply_note(message, f"✅ Assistant #{index} joined {title}.")
    except UserAlreadyParticipant:
        await reply_note(message, f"Assistant #{index} is already a member of {_html.escape(str(target))}.")
    except Exception as e:  # noqa: BLE001 — report, never crash the command
        err = str(e)
        hint = ""
        if isinstance(target, int):
            hint = " (joining by bare id needs the assistant to know the chat; pass an invite link or @username instead)"
        await reply_note(message, f"Failed to join: <code>{_html.escape(type(e).__name__)}: {_html.escape(err[:300])}</code>{hint}")


async def _leave(message: Message, raw_target: str):
    if not assistants:
        return await reply_note(message, "No assistant sessions are running.")
    target = _parse_target(raw_target)
    index, client = await _pick_client(target)
    if client is None:
        return await reply_note(message, "No assistant available.")
    try:
        if isinstance(target, int):
            await asyncio.wait_for(client.leave_chat(target), timeout=30)
        elif target.startswith("https://") or target.startswith("t.me/"):
            chat = await asyncio.wait_for(client.get_chat(target), timeout=20)
            await asyncio.wait_for(client.leave_chat(chat.id), timeout=30)
        else:
            await asyncio.wait_for(client.leave_chat(target), timeout=30)
        await reply_note(message, f"✅ Assistant #{index} left {target}.")
    except Exception as e:
        await reply_note(message, f"Failed to leave: <code>{_html.escape(type(e).__name__)}: {_html.escape(str(e)[:300])}</code>")


async def _restart(message: Message):
    if not userbot.clients:
        return await reply_note(message, "No assistant sessions configured (STRING_SESSIONS is empty).")

    await reply_note(message, "♻️ Restarting assistant sessions… active voice streams will drop.")

    failed: list[str] = []
    # Stop every client; a wedged stop must not block the rest.
    for i, client in enumerate(userbot.clients, start=1):
        try:
            if getattr(client, "is_connected", False):
                await asyncio.wait_for(client.stop(), timeout=15)
        except Exception as e:  # noqa: BLE001
            failed.append(f"#{i} stop: {type(e).__name__}")

    # _start() appends to these; clear in place so importing modules see it.
    assistants.clear()
    assistantids.clear()

    restarted: list[int] = []
    for i in range(1, len(userbot.clients) + 1):
        try:
            await asyncio.wait_for(userbot._start(userbot.clients[i - 1], i), timeout=90)
            if i in assistants:
                restarted.append(i)
            else:
                failed.append(f"#{i} start: check logs")
        except Exception as e:  # noqa: BLE001
            failed.append(f"#{i} start: {type(e).__name__}")

    ok = len(restarted)
    summary = f"✅ {ok}/{len(userbot.clients)} assistant sessions restarted."
    if failed:
        summary += "\nFailed: <code>" + _html.escape(", ".join(failed)) + "</code>"
    summary += "\nUse /assistant status to probe sessions. If assistants stay wedged, run /reboot."
    await reply_note(message, summary)


@app.on_message(
    filters.command(["assistant", "assistants"])
    & SUDOERS
    & ~filters.forwarded
    & ~filters.via_bot
)
async def assistant_manager(client, message: Message):
    args = message.command[1:] if len(message.command) > 1 else []
    sub = args[0].lower() if args else "status"

    if sub in ("status", "list", "info"):
        return await _status(message)
    if sub == "join":
        if len(args) < 2:
            return await reply_note(message, "Usage: <code>/assistant join &lt;chat id | @username | invite link&gt;</code>")
        return await _join(message, args[1])
    if sub == "leave":
        if len(args) < 2:
            return await reply_note(message, "Usage: <code>/assistant leave &lt;chat id | @username&gt;</code>")
        return await _leave(message, args[1])
    if sub == "restart":
        return await _restart(message)
    return await reply_note(message, _USAGE)

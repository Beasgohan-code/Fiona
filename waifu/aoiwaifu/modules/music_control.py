"""Owner-only control over the bot's voice music subsystem."""
from pyrogram import filters
from pyrogram.types import Message

from aoiwaifu import OWNER_ID, app
from aoiwaifu.unit.rich_ui import reply_panel, rich_card
from fiona_shared.music_control import music_control


@app.on_message(filters.command(["musiccontrol"]))
async def music_control_command(_client, message: Message):
    user = getattr(message, "from_user", None)
    try:
        is_owner = int(OWNER_ID or 0) > 0 and int(getattr(user, "id", 0)) == int(OWNER_ID)
    except (TypeError, ValueError):
        is_owner = False
    if not is_owner:
        return await reply_panel(message, rich_card("Music control", "Only the bot owner can control music.", "🔒"))
    args = (getattr(message, "command", None) or [])[1:]
    action = args[0].lower() if len(args) == 1 else "status" if not args else "invalid"
    if action == "status":
        status = "on" if music_control.enabled else "off"
        return await reply_panel(message, rich_card("Music control", f"Music is <b>{status}</b>. Use <code>/musiccontrol on</code> or <code>/musiccontrol off</code>.", "🎵"))
    if action not in {"on", "off"}:
        return await reply_panel(message, rich_card("Music control", "Use <code>/musiccontrol on</code>, <code>/musiccontrol off</code>, or <code>/musiccontrol status</code>.", "🎵"))
    try:
        await music_control.set_enabled(action == "on")
    except Exception:
        return await reply_panel(message, rich_card("Music control", "Couldn't change music state. Check assistant sessions and service logs, then try again.", "⚠️"))
    detail = "Music is ready." if action == "on" else "Playback stopped and assistant sessions disconnected. Other bot features stay online."
    await reply_panel(message, rich_card("Music control", detail, "🎵"))

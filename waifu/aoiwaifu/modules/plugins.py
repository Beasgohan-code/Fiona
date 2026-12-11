"""Owner-only controls for built-in, hot-toggleable Waifu plugins."""
from __future__ import annotations

import html

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message

from aoiwaifu import OWNER_ID, app
from aoiwaifu.unit.plugin_manager import PluginManagerError, plugin_manager
from aoiwaifu.unit.rich_ui import reply_panel


async def _reply(message: Message, text: str, **kwargs):
    kwargs.setdefault("parse_mode", ParseMode.HTML)
    kwargs.setdefault("disable_web_page_preview", True)
    return await reply_panel(message, text, **kwargs)


def _plugin_list_text() -> str:
    rows = []
    for item in plugin_manager.summary():
        if item["error"]:
            state = "⚠️ load error"
        elif item["loaded"] and item["enabled"]:
            state = "🟢 running"
        elif item["enabled"]:
            state = "🟡 enabled · not loaded"
        else:
            state = "🔴 stopped"
        commands = ", ".join(f"/{html.escape(command)}" for command in item["commands"])
        row = f"{state} <b>{html.escape(item['name'])}</b> · <code>{html.escape(item['version'])}</code>"
        if item["description"]:
            row += f"\n   {html.escape(item['description'])}"
        if commands:
            row += f"\n   <i>{commands}</i>"
        if item["error"]:
            row += f"\n   <code>{html.escape(item['error'][:180])}</code>"
        rows.append(row)
    body = "\n\n".join(rows) or "No built-in plugins found."
    return (
        "<b>Nyxa · Plugins</b>\n\n"
        f"{body}\n\n"
        "<b>Controls</b>\n"
        "<code>/plugins start &lt;name&gt;</code> · <code>/plugins stop &lt;name&gt;</code>\n"
        "<code>/plugins reload &lt;name&gt;</code> · <code>/plugins info &lt;name&gt;</code>"
    )


@app.on_message(filters.command(["plugins", "plugin"]) & (filters.private | filters.group))
async def plugin_manager_command(_client, message: Message) -> None:
    """List, start, stop, inspect, or reload a built-in feature plugin."""
    user = getattr(message, "from_user", None)
    if user is None or not OWNER_ID or int(user.id) != int(OWNER_ID):
        return await _reply(message, "Only the configured bot owner can manage plugins.")

    args = (getattr(message, "command", None) or [])[1:]
    if not args or args[0].lower() in {"list", "status"}:
        return await _reply(message, _plugin_list_text(), parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    action = args[0].lower()
    if action not in {"start", "enable", "on", "stop", "disable", "off", "reload", "info"} or len(args) < 2:
        return await _reply(message,
            "Use <code>/plugins</code>, <code>/plugins start &lt;name&gt;</code>, "
            "<code>/plugins stop &lt;name&gt;</code>, <code>/plugins reload &lt;name&gt;</code>, "
            "or <code>/plugins info &lt;name&gt;</code>.",
            parse_mode=ParseMode.HTML,
        )

    name = args[1].lower()
    if action == "info":
        row = next((item for item in plugin_manager.summary() if item["name"] == name), None)
        if row is None:
            return await _reply(message, f"Unknown plugin: <code>{html.escape(name)}</code>", parse_mode=ParseMode.HTML)
        commands = ", ".join(f"<code>/{html.escape(command)}</code>" for command in row["commands"]) or "none"
        state = "running" if row["loaded"] else "stopped"
        body = (
            f"<b>{html.escape(row['name'])}</b> · <code>{html.escape(row['version'])}</code>\n"
            f"{html.escape(row['description'])}\n\nCommands: {commands}\n"
            f"Enabled: <code>{'yes' if row['enabled'] else 'no'}</code> · "
            f"Lifecycle: <code>{state}</code>"
        )
        return await _reply(message, body, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    try:
        if action in {"start", "enable", "on"}:
            changed = await plugin_manager.enable(name)
            state = "started" if changed else "already running"
        elif action in {"stop", "disable", "off"}:
            changed = await plugin_manager.disable(name)
            state = "stopped" if changed else "already stopped"
        else:
            await plugin_manager.reload_plugin(name)
            state = "reloaded"
    except KeyError:
        return await _reply(message, f"Unknown plugin: <code>{html.escape(name)}</code>", parse_mode=ParseMode.HTML)
    except PluginManagerError as exc:
        detail = html.escape(str(exc))[:240]
        return await _reply(message, f"Could not {html.escape(action)} <code>{html.escape(name)}</code>: {detail}", parse_mode=ParseMode.HTML)
    except Exception as exc:
        return await _reply(message,
            f"Plugin change failed (<code>{type(exc).__name__}</code>). Existing state was kept where possible.",
            parse_mode=ParseMode.HTML,
        )

    return await _reply(message,
        f"✅ <b>{html.escape(name)}</b> {html.escape(state)}.\n\n{_plugin_list_text()}",
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )

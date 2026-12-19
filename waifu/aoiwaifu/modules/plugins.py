"""Owner-only interactive controls for bundled Waifu feature plugins."""
from __future__ import annotations

import html

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from aoiwaifu import OWNER_ID, app
from aoiwaifu.unit.plugin_manager import PluginManagerError, plugin_manager
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    reply_panel,
    rich_card,
    rich_table,
)

_PAGE_SIZE = 12
_CALLBACK_PREFIX = "pluginmgr"


async def _reply(message: Message, text: str, **kwargs):
    kwargs.setdefault("parse_mode", ParseMode.HTML)
    kwargs.setdefault("disable_web_page_preview", True)
    return await reply_panel(message, text, **kwargs)


def _is_owner(user) -> bool:
    try:
        owner_id = int(OWNER_ID or 0)
        user_id = int(getattr(user, "id", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        return False
    return owner_id > 0 and user_id == owner_id


def _plugin_state(item: dict) -> str:
    if item.get("error"):
        return "⚠️ Load error"
    if item.get("enabled") and item.get("loaded"):
        return "🟢 Running"
    if item.get("enabled"):
        return "🟡 Enabled · not loaded"
    return "🔴 Stopped"


def _page_count(items) -> int:
    return max(1, (len(items) + _PAGE_SIZE - 1) // _PAGE_SIZE)


def _clamp_page(page, total_pages: int) -> int:
    try:
        value = int(page)
    except (TypeError, ValueError, OverflowError):
        value = 0
    return min(max(value, 0), max(0, total_pages - 1))


def _plugin_list_text(
    page: int = 0,
    items: list[dict] | None = None,
    notice: str | None = None,
) -> str:
    """Render the Videl-style manifest overview and health diagnostics."""
    items = list(plugin_manager.summary() if items is None else items)
    total_pages = _page_count(items)
    page = _clamp_page(page, total_pages)
    current = items[page * _PAGE_SIZE : (page + 1) * _PAGE_SIZE]
    active = sum(
        bool(item.get("enabled") and item.get("loaded") and not item.get("error"))
        for item in items
    )

    rows = []
    alerts = []
    for item in current:
        raw_name = str(item.get("name") or "Unknown")
        name = html.escape(raw_name)
        version = html.escape(str(item.get("version") or "—"))
        commands = [
            f"<code>/{html.escape(str(command))}</code>"
            for command in (item.get("commands") or ())[:3]
        ]
        if len(item.get("commands") or ()) > 3:
            commands.append("…")
        rows.append(
            (
                f"<b>{name}</b>",
                f"<code>v{version}</code>",
                _plugin_state(item),
                ", ".join(commands) or "—",
            )
        )
        if item.get("error"):
            alerts.append(
                (
                    f"<code>{name}</code>",
                    f"<code>{html.escape(str(item['error'])[:120])}</code>",
                )
            )

    table = (
        rich_table(("Plugin", "Ver", "State", "Commands"), rows)
        if rows
        else "No bundled plugins were found."
    )
    notice_text = f"{html.escape(notice)}\n\n" if notice else ""
    body = (
        f"{notice_text}<b>{active}/{len(items)} healthy</b> · "
        f"built-in YAML manifests · page <code>{page + 1}/{total_pages}</code>\n\n"
        f"{table}"
    )
    if alerts:
        body += "\n\n" + rich_table(("Plugin", "Failure diagnostic"), alerts)
    body += (
        "\n\n<b>⚡ Owner CLI shortcuts</b>\n"
        "<code>/plugins start|stop|reload &lt;name&gt;</code> · "
        "<code>/plugins info &lt;name&gt;</code>"
    )
    return rich_card("Plugin Manager", body, "🧩")


def _plugin_list_markup(page: int = 0, items: list[dict] | None = None) -> InlineKeyboardMarkup:
    items = list(plugin_manager.summary() if items is None else items)
    total_pages = _page_count(items)
    page = _clamp_page(page, total_pages)
    current = items[page * _PAGE_SIZE : (page + 1) * _PAGE_SIZE]
    rows = []

    for item in current:
        name = str(item.get("name") or "")
        enabled = bool(item.get("enabled"))
        toggle_label = f"{name} · Running" if enabled else f"{name} · Stopped"
        rows.append(
            [
                premium_button(
                    toggle_label,
                    emoji="STOP" if enabled else "PLAY",
                    style="SUCCESS" if enabled else "DANGER",
                    callback_data=f"{_CALLBACK_PREFIX}:toggle:{name}:{page}:list",
                ),
                premium_button(
                    "Info",
                    emoji="INFO",
                    style="PRIMARY",
                    callback_data=f"{_CALLBACK_PREFIX}:info:{name}:{page}",
                ),
            ]
        )

    if total_pages > 1:
        rows.append(
            [
                premium_button(
                    "‹ Previous",
                    style="PRIMARY",
                    callback_data=f"{_CALLBACK_PREFIX}:list:{max(0, page - 1)}",
                ),
                premium_button(
                    f"{page + 1}/{total_pages}",
                    style="PRIMARY",
                    callback_data=f"{_CALLBACK_PREFIX}:list:{page}",
                ),
                premium_button(
                    "Next ›",
                    style="PRIMARY",
                    callback_data=f"{_CALLBACK_PREFIX}:list:{min(total_pages - 1, page + 1)}",
                ),
            ]
        )
    rows.append(
        [
            premium_button(
                "Refresh",
                emoji="REFRESH",
                style="PRIMARY",
                callback_data=f"{_CALLBACK_PREFIX}:list:{page}",
            ),
            premium_button(
                "Close",
                emoji="CLOSE",
                style="DANGER",
                callback_data=f"{_CALLBACK_PREFIX}:close",
            ),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _find_plugin(name: str) -> dict | None:
    return next(
        (item for item in plugin_manager.summary() if item.get("name") == name),
        None,
    )


def _plugin_info_text(name: str, notice: str | None = None) -> str:
    item = _find_plugin(name)
    if item is None:
        return rich_card(
            "Plugin not found",
            f"No bundled plugin named <code>{html.escape(name)}</code> exists.",
            "⚠️",
        )

    commands = " · ".join(
        f"<code>/{html.escape(str(command))}</code>"
        for command in (item.get("commands") or ())
    ) or "None"
    optional_env = ", ".join(
        f"<code>{html.escape(str(value))}</code>"
        for value in (item.get("optional_env") or ())
    ) or "None"
    diagnostic = str(item.get("error") or "")
    tags = ", ".join(
        f"<code>{html.escape(str(tag))}</code>"
        for tag in (item.get("tags") or ())
    ) or "None"
    rows = [
        ("Status", _plugin_state(item)),
        ("Lifecycle", "<code>loaded</code>" if item.get("loaded") else "<code>not loaded</code>"),
        ("Version", f"<code>{html.escape(str(item.get('version') or '—'))}</code>"),
        ("Entry", f"<code>{html.escape(str(item.get('entry') or 'plugin.py'))}</code>"),
        (
            "Manifest default",
            "<code>enabled</code>" if item.get("enabled_by_default") else "<code>disabled</code>",
        ),
        ("Commands", commands),
        ("Optional settings", optional_env),
        ("Tags", tags),
    ]
    if diagnostic:
        rows.append(("Diagnostic", f"<code>{html.escape(diagnostic[:200])}</code>"))
    description = html.escape(str(item.get("description") or "No description provided."))
    table = rich_table(("Property", "Details"), rows)
    notice_text = f"{html.escape(notice)}\n\n" if notice else ""
    body = f"{notice_text}{table}\n\n{description}"
    return rich_card(f"Plugin · {html.escape(name)}", body, "🧩")


def _plugin_info_markup(name: str, page: int = 0) -> InlineKeyboardMarkup:
    items = list(plugin_manager.summary())
    page = _clamp_page(page, _page_count(items))
    item = next((candidate for candidate in items if candidate.get("name") == name), None)
    if item is None:
        return InlineKeyboardMarkup(
            [[
                premium_button(
                    "All plugins",
                    emoji="BACK_ARROW",
                    style="PRIMARY",
                    callback_data=f"{_CALLBACK_PREFIX}:list:{page}",
                ),
                premium_button("Close", emoji="CLOSE", style="DANGER", callback_data=f"{_CALLBACK_PREFIX}:close"),
            ]]
        )

    enabled = bool(item.get("enabled"))
    controls = [
        premium_button(
            "Disable" if enabled else "Enable",
            emoji="STOP" if enabled else "PLAY",
            style="DANGER" if enabled else "SUCCESS",
            callback_data=f"{_CALLBACK_PREFIX}:toggle:{name}:{page}:info",
        ),
        premium_button(
            "Reload",
            emoji="REFRESH",
            style="PRIMARY",
            callback_data=f"{_CALLBACK_PREFIX}:reload:{name}:{page}:info",
        ),
    ]
    return InlineKeyboardMarkup(
        [
            controls,
            [
                premium_button(
                    "All plugins",
                    emoji="BACK_ARROW",
                    style="PRIMARY",
                    callback_data=f"{_CALLBACK_PREFIX}:list:{page}",
                ),
                premium_button("Close", emoji="CLOSE", style="DANGER", callback_data=f"{_CALLBACK_PREFIX}:close"),
            ],
        ]
    )


def _parse_callback(data: str):
    parts = str(data or "").split(":")
    if len(parts) < 2 or parts[0] != _CALLBACK_PREFIX:
        return None
    action = parts[1]
    if action == "close" and len(parts) == 2:
        return action, None, 0, "list"
    if action == "list" and len(parts) == 3:
        try:
            return action, None, max(0, int(parts[2])), "list"
        except (TypeError, ValueError, OverflowError):
            return None
    if action == "info" and len(parts) == 4:
        try:
            return action, parts[2], max(0, int(parts[3])), "info"
        except (TypeError, ValueError, OverflowError):
            return None
    if action in {"toggle", "reload"} and len(parts) in {4, 5}:
        try:
            page = max(0, int(parts[3]))
        except (TypeError, ValueError, OverflowError):
            return None
        view = parts[4] if len(parts) == 5 else "list"
        if view not in {"list", "info"}:
            return None
        return action, parts[2], page, view
    return None


async def _reply_plugin_view(
    message,
    view: str,
    name: str | None = None,
    page: int = 0,
    notice: str | None = None,
):
    if view == "info" and name:
        text = _plugin_info_text(name, notice=notice)
        markup = _plugin_info_markup(name, page)
    else:
        items = list(plugin_manager.summary())
        page = _clamp_page(page, _page_count(items))
        text = _plugin_list_text(page, items, notice=notice)
        markup = _plugin_list_markup(page, items)
    return await edit_panel(message, text, reply_markup=markup)


@app.on_message(filters.command(["plugins", "plugin"]) & (filters.private | filters.group))
async def plugin_manager_command(_client, message: Message) -> None:
    """List, start, stop, inspect, or reload a bundled feature plugin."""
    user = getattr(message, "from_user", None)
    if not _is_owner(user):
        return await _reply(message, "Only the configured bot owner can manage plugins.")

    args = (getattr(message, "command", None) or [])[1:]
    if not args or args[0].lower() in {"list", "status"}:
        page = args[1] if len(args) > 1 else 0
        items = list(plugin_manager.summary())
        page = _clamp_page(page, _page_count(items))
        return await _reply(
            message,
            _plugin_list_text(page, items),
            reply_markup=_plugin_list_markup(page, items),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )

    action = args[0].lower()
    if action not in {"start", "enable", "on", "stop", "disable", "off", "reload", "info"} or len(args) < 2:
        return await _reply(
            message,
            "Use <code>/plugins</code>, <code>/plugins start &lt;name&gt;</code>, "
            "<code>/plugins stop &lt;name&gt;</code>, <code>/plugins reload &lt;name&gt;</code>, "
            "or <code>/plugins info &lt;name&gt;</code>.",
            parse_mode=ParseMode.HTML,
        )

    name = args[1].lower()
    if action == "info":
        return await _reply(
            message,
            _plugin_info_text(name),
            reply_markup=_plugin_info_markup(name),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )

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
        return await _reply(
            message,
            f"Could not {html.escape(action)} <code>{html.escape(name)}</code>: {detail}",
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        return await _reply(
            message,
            f"Plugin change failed (<code>{type(exc).__name__}</code>). Existing state was kept where possible.",
            parse_mode=ParseMode.HTML,
        )

    items = list(plugin_manager.summary())
    return await _reply(
        message,
        rich_card(
            "Plugin updated",
            f"✅ <b>{html.escape(name)}</b> {html.escape(state)}.\n\n{_plugin_list_text(0, items)}",
            "✅",
        ),
        reply_markup=_plugin_list_markup(0, items),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


@app.on_callback_query(filters.regex(r"^pluginmgr:"))
async def plugin_manager_callback(_client, query: CallbackQuery) -> None:
    """Handle owner-only dashboard controls and validate every callback payload."""
    if not _is_owner(getattr(query, "from_user", None)):
        return await query.answer("Only the configured bot owner can manage plugins.", show_alert=True)

    parsed = _parse_callback(getattr(query, "data", ""))
    if parsed is None:
        return await query.answer("This plugin control is invalid or expired.", show_alert=True)
    action, name, page, view = parsed
    message = getattr(query, "message", None)
    if message is None:
        return await query.answer("This plugin panel is no longer available.", show_alert=True)

    if action == "close":
        await query.answer("Plugin panel closed.")
        try:
            await message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    notice = None
    if action in {"toggle", "reload"}:
        await query.answer("Updating plugin…")
        try:
            item = _find_plugin(name or "")
            if item is None:
                raise KeyError(name)
            if action == "toggle":
                if item.get("enabled"):
                    changed = await plugin_manager.disable(name)
                    state = "stopped" if changed else "already stopped"
                else:
                    changed = await plugin_manager.enable(name)
                    state = "started" if changed else "already running"
            else:
                await plugin_manager.reload_plugin(name)
                state = "reloaded"
            notice = f"✅ {name or ''} {state}."
        except KeyError:
            notice = f"⚠️ {name or ''} is no longer available."
            view = "list"
            name = None
        except Exception as exc:
            detail = str(exc) or type(exc).__name__
            notice = f"⚠️ Plugin action failed: {detail[:220]}"

    if action not in {"toggle", "reload"}:
        await query.answer()

    await _reply_plugin_view(message, view, name, page, notice=notice)

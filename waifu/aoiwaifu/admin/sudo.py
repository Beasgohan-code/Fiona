"""Confirmed, actor-bound management for collector sudo users.

The collector power map is granular, while Music sudo is a separate all-staff
role. New grants/removals therefore use an explicit confirmation and mirror
both systems; individual power edits remain collector-only by design.
"""

from __future__ import annotations

import html
import logging
import time
import uuid

from pyrogram import filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup

from aoiwaifu import OWNER_ID, SUDO, app, db, require_power
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.aoi_sudo import EXTRA_ADMIN_ID
from aoiwaifu.unit.admin_audit import record_admin_action
from aoiwaifu.unit.aoi_parse_fix import SudoUsersHybrid
from aoiwaifu.unit.rich_ui import edit_panel, premium_button, reply_notice, reply_panel, rich_card
from aoiwaifu.unit.sudo_mirror import mirror_to_music, unmirror_from_music

logger = logging.getLogger(__name__)

sudo_users = SudoUsersHybrid(db["sudo_users"], SUDO, OWNER_ID)
ALL_POWERS = [
    "add_character",
    "delete_character",
    "update_character",
    "approve_request",
    "approve_inventory_request",
    "VIP",
]

_SUDO_SESSIONS: dict[str, dict] = {}
_SUDO_SESSION_TTL = 10 * 60
_SUDO_LIST_PAGE_SIZE = 8


def _prune_sudo_sessions() -> None:
    now = time.monotonic()
    for token, session in list(_SUDO_SESSIONS.items()):
        if now - session["created"] > _SUDO_SESSION_TTL:
            _SUDO_SESSIONS.pop(token, None)
    if len(_SUDO_SESSIONS) > 4096:
        oldest = sorted(
            _SUDO_SESSIONS,
            key=lambda token: _SUDO_SESSIONS[token].get("updated", _SUDO_SESSIONS[token]["created"]),
        )
        for token in oldest[: len(_SUDO_SESSIONS) - 4096]:
            _SUDO_SESSIONS.pop(token, None)


def _new_session(message, kind: str, **values) -> tuple[str, dict]:
    _prune_sudo_sessions()
    token = uuid.uuid4().hex[:10]
    now = time.monotonic()
    session = {
        "created": now,
        "updated": now,
        "kind": kind,
        "actor_id": int(message.from_user.id),
        "chat_id": int(message.chat.id),
        **values,
    }
    _SUDO_SESSIONS[token] = session
    return token, session


def _session_is_owned(session: dict, user_id: int, chat_id: int, *, now: float | None = None) -> bool:
    """Bind each staff control to the initiating admin and the originating chat."""
    if not session:
        return False
    now = time.monotonic() if now is None else now
    created = session.get("created")
    if created is None or now - created > _SUDO_SESSION_TTL:
        return False
    return session.get("actor_id") == user_id and session.get("chat_id") == chat_id


def _target_from_message(message):
    """Resolve a reply or explicit numeric ID, returning (id, display name)."""
    replied = getattr(message, "reply_to_message", None)
    replied_user = getattr(replied, "from_user", None) if replied else None
    if replied_user is not None:
        return int(replied_user.id), str(replied_user.first_name or f"User {replied_user.id}")

    parts = (getattr(message, "text", "") or "").split(maxsplit=1)
    raw = parts[1].strip() if len(parts) == 2 else ""
    if not raw.isdigit():
        return None, None
    user_id = int(raw)
    if user_id <= 0 or user_id > 2**63 - 1:
        return None, None
    return user_id, f"User {user_id}"


def _is_protected_admin(user_id: int) -> bool:
    protected = {int(value) for value in (OWNER_ID, EXTRA_ADMIN_ID) if value}
    return int(user_id) in protected


def _confirm_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("Confirm", emoji="CHECK_CIRCLE", style="DANGER", callback_data=f"sudo:confirm:{token}"),
        premium_button("Cancel", emoji="CLOSE", style="PRIMARY", callback_data=f"sudo:cancel:{token}"),
    ]])


def _powers_keyboard(user_id: int, powers: dict, token: str, *, return_page: int | None = None) -> InlineKeyboardMarkup:
    rows = []
    for power in ALL_POWERS:
        enabled = bool((powers or {}).get(power, False))
        rows.append([
            premium_button(power, emoji="KEY_ACCESS", style="PRIMARY", callback_data=f"sudo:noop:{token}"),
            premium_button(
                "Enabled" if enabled else "Disabled",
                emoji="CHECK_CIRCLE" if enabled else "CROSS_BADGE",
                style="SUCCESS" if enabled else "DANGER",
                callback_data=f"sudo:toggle:{token}:{power}",
            ),
        ])
    rows.append([premium_button("Close", emoji="CLOSE", style="DANGER", callback_data=f"sudo:close:{token}")])
    if return_page is not None:
        rows.append([
            premium_button(
                "← Back to roster",
                emoji="BACK_ARROW",
                style="PRIMARY",
                callback_data=f"sudo:back:{token}:{return_page}",
            )
        ])
    return InlineKeyboardMarkup(rows)


def _sudo_list_keyboard(token: str, page: int, total_pages: int, users: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for user in users:
        user_id = user.get("_id")
        try:
            user_id = int(user_id)
        except (TypeError, ValueError):
            continue
        rows.append([
            premium_button(
                f"Edit #{user_id}",
                emoji="KEY_ACCESS",
                style="PRIMARY",
                callback_data=f"sudo:edit:{token}:{user_id}",
            )
        ])
    if total_pages > 1:
        rows.append([
            premium_button(
                "← Previous",
                emoji="BACK_ARROW",
                style="PRIMARY",
                callback_data=f"sudo:list:{token}:{max(1, page - 1)}",
            ),
            premium_button(
                "Next →",
                emoji="FORWARD_ARROW",
                style="PRIMARY",
                callback_data=f"sudo:list:{token}:{min(total_pages, page + 1)}",
            ),
        ])
    rows.append([
        premium_button("Refresh", emoji="REFRESH", style="SUCCESS", callback_data=f"sudo:list:{token}:{page}"),
        premium_button("Close", emoji="CLOSE", style="DANGER", callback_data=f"sudo:close:{token}"),
    ])
    return InlineKeyboardMarkup(rows)


def _sort_user_id(user: dict):
    try:
        return (0, int(user.get("_id")))
    except (TypeError, ValueError):
        return (1, str(user.get("_id", "")))


async def _render_sudo_list(session: dict, requested_page: int):
    users = await sudo_users.find().to_list(length=None)
    users.sort(key=_sort_user_id)
    total = len(users)
    total_pages = max(1, (total + _SUDO_LIST_PAGE_SIZE - 1) // _SUDO_LIST_PAGE_SIZE)
    page = min(max(1, int(requested_page)), total_pages)
    start = (page - 1) * _SUDO_LIST_PAGE_SIZE
    page_users = users[start : start + _SUDO_LIST_PAGE_SIZE]

    lines = []
    for user in page_users:
        user_id = user.get("_id")
        try:
            numeric_id = int(user_id)
        except (TypeError, ValueError):
            numeric_id = None
        link = (
            f'<a href="tg://user?id={numeric_id}">User {numeric_id}</a>'
            if numeric_id is not None
            else f"User {html.escape(str(user_id))}"
        )
        powers = user.get("powers") or {}
        enabled = [power for power in ALL_POWERS if powers.get(power)]
        summary = ", ".join(html.escape(power) for power in enabled) or "no powers enabled"
        lines.append(f"👤 {link} · <code>{html.escape(str(user_id))}</code>\n   🔑 {summary}")
    body = "\n\n".join(lines) if lines else "<i>No stored collector sudo roles.</i>"
    body = f"<b>Stored roles:</b> <code>{total:,}</code> · <b>Page:</b> <code>{page}/{total_pages}</code>\n\n{body}"
    if total:
        body += "\n\n<i>New grants receive all collector powers. Edit buttons change collector powers only; Music membership changes with /saddsudo and /sremovesudo.</i>"
    session["page"] = page
    return rich_card("Collector sudo roster", body, "🛡️"), _sudo_list_keyboard(token=session["token"], page=page, total_pages=total_pages, users=page_users)


async def _ask_sudo_change(message, action: str, user_id: int, user_name: str, existing: dict | None) -> None:
    token, session = _new_session(
        message,
        "confirm",
        action=action,
        target_id=user_id,
        target_name=user_name,
        had_collector_record=bool(existing),
    )
    if action == "grant":
        local_effect = (
            "This account already has a collector sudo record; its current power flags will be preserved."
            if existing
            else "This grants every collector power, including VIP, character add/update/delete and approval."
        )
        detail = (
            f"Grant full staff access to <b>{html.escape(user_name)}</b> "
            f"(<code>{user_id}</code>)?\n\n{local_effect}\n"
            "Music sudo will also be added when its database is available."
        )
        title = "Confirm staff grant"
    else:
        detail = (
            f"Revoke staff access for <b>{html.escape(user_name)}</b> "
            f"(<code>{user_id}</code>)?\n\n"
            "This removes their collector power record and Music sudo membership if present."
        )
        title = "Confirm staff revoke"
    try:
        sent = await reply_panel(
            message,
            rich_card(title, detail + "\n\n<i>This confirmation belongs to you and expires in 10 minutes.</i>", "⚠️"),
            reply_markup=_confirm_keyboard(token),
        )
    except Exception:
        _SUDO_SESSIONS.pop(token, None)
        raise
    if not sent:
        _SUDO_SESSIONS.pop(token, None)


@app.on_message(filters.command("saddsudo"))
@require_power("VIP")
async def add_sudo(client, message):
    lang = await get_effective_lang(message)
    user_id, user_name = _target_from_message(message)
    if user_id is None:
        await reply_notice(message, tr("Reply to a user or use <code>/saddsudo &lt;user_id&gt;</code>.", lang))
        return
    if _is_protected_admin(user_id):
        await reply_notice(message, tr("The configured owner/extra admin is already privileged and cannot be managed as a sudo.", lang))
        return
    try:
        existing_user = await sudo_users.find_one({"_id": user_id})
        await _ask_sudo_change(message, "grant", user_id, user_name, existing_user)
    except Exception as exc:
        logger.exception("saddsudo: could not prepare grant confirmation")
        await reply_notice(message, tr(f"Could not prepare the staff grant: {html.escape(str(exc))}", lang))


@app.on_message(filters.command("sremovesudo"))
@require_power("VIP")
async def remove_sudo(client, message):
    lang = await get_effective_lang(message)
    user_id, user_name = _target_from_message(message)
    if user_id is None:
        await reply_notice(message, tr("Reply to a user or use <code>/sremovesudo &lt;user_id&gt;</code>.", lang))
        return
    if _is_protected_admin(user_id):
        await reply_notice(message, tr("The configured owner/extra admin cannot be removed from staff access.", lang))
        return
    try:
        existing_user = await sudo_users.find_one({"_id": user_id})
        await _ask_sudo_change(message, "revoke", user_id, user_name, existing_user)
    except Exception as exc:
        logger.exception("sremovesudo: could not prepare revoke confirmation")
        await reply_notice(message, tr(f"Could not prepare the staff revoke: {html.escape(str(exc))}", lang))


async def _show_power_editor(message, user_id: int, user_data: dict, *, token: str, return_page: int | None = None):
    powers = user_data.get("powers") or {}
    enabled = sum(bool(powers.get(power)) for power in ALL_POWERS)
    body = (
        f"<b>Target:</b> <code>{user_id}</code>\n"
        f"<b>Enabled:</b> <code>{enabled}/{len(ALL_POWERS)}</code>\n\n"
        "Tap a status to toggle one collector permission. Music sudo is unchanged."
    )
    return await edit_panel(
        message,
        rich_card("Edit collector powers", body, "🛡️"),
        reply_markup=_powers_keyboard(user_id, powers, token, return_page=return_page),
    )


@app.on_message(filters.command("seditsudo"))
@require_power("VIP")
async def edit_sudo(client, message):
    lang = await get_effective_lang(message)
    user_id, user_name = _target_from_message(message)
    if user_id is None:
        await reply_notice(message, tr("Reply to a user or use <code>/seditsudo &lt;user_id&gt;</code>.", lang))
        return
    try:
        user_data = await sudo_users.find_one({"_id": user_id})
    except Exception as exc:
        logger.exception("seditsudo: database read failed")
        await reply_notice(message, tr(f"Could not load this sudo account: {html.escape(str(exc))}", lang))
        return
    if not user_data:
        await reply_notice(message, tr(f"User <code>{user_id}</code> is not a collector sudo.", lang))
        return

    token, session = _new_session(message, "edit", target_id=user_id, target_name=user_name)
    try:
        sent = await reply_panel(
            message,
            rich_card("Edit collector powers", f"<b>Target:</b> <code>{user_id}</code>\n\nTap a status to toggle one collector permission. Music sudo is unchanged.", "🛡️"),
            reply_markup=_powers_keyboard(user_id, user_data.get("powers") or {}, token),
        )
    except Exception:
        _SUDO_SESSIONS.pop(token, None)
        raise
    if not sent:
        _SUDO_SESSIONS.pop(token, None)


@app.on_message(filters.command("waifusudolist"))
async def sudo_list(client, message):
    lang = await get_effective_lang(message)
    if not message.from_user or not OWNER_ID or int(message.from_user.id) != int(OWNER_ID):
        await reply_notice(message, tr("You do not have permission to use this command.", lang))
        return
    parts = (message.text or "").split()
    if len(parts) > 2 or (len(parts) == 2 and not parts[1].isdigit()):
        await reply_notice(message, tr("Usage: <code>/waifusudolist [page]</code>.", lang))
        return
    page = int(parts[1]) if len(parts) == 2 else 1
    if page < 1:
        await reply_notice(message, tr("Page number must be positive.", lang))
        return

    token, session = _new_session(message, "list", page=page)
    session["token"] = token
    try:
        text, markup = await _render_sudo_list(session, page)
        sent = await reply_panel(message, text, reply_markup=markup)
        if not sent:
            _SUDO_SESSIONS.pop(token, None)
    except Exception as exc:
        _SUDO_SESSIONS.pop(token, None)
        logger.exception("waifusudolist: database read failed")
        await reply_notice(message, tr(f"Could not load the sudo list right now — the database is unreachable: {html.escape(str(exc))}", lang))


@app.on_callback_query(filters.regex(r"^sudo:(toggle|close|confirm|cancel|list|edit|back|noop):([a-f0-9]{10})(?::([A-Za-z0-9_]+))?$"))
@require_power("VIP")
async def sudo_control_callback(client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    action, token, argument = callback_query.matches[0].group(1, 2, 3)
    session = _SUDO_SESSIONS.get(token)
    if not session or time.monotonic() - session.get("created", 0) > _SUDO_SESSION_TTL:
        _SUDO_SESSIONS.pop(token, None)
        await callback_query.answer("This sudo session expired. Run the command again.", show_alert=True)
        return
    chat_id = getattr(getattr(callback_query.message, "chat", None), "id", None)
    if not _session_is_owned(session, callback_query.from_user.id, chat_id):
        await callback_query.answer("Only the admin who opened this control in this chat can use it.", show_alert=True)
        return
    session["updated"] = time.monotonic()

    if action == "noop":
        await callback_query.answer()
        return

    if action in {"confirm", "cancel"}:
        if session.get("kind") != "confirm":
            await callback_query.answer("This confirmation is no longer active.", show_alert=True)
            return
        _SUDO_SESSIONS.pop(token, None)
        if action == "cancel":
            await callback_query.answer("Cancelled")
            await edit_panel(callback_query.message, rich_card("Staff change cancelled", "No sudo records were changed.", "ℹ️"), reply_markup=InlineKeyboardMarkup([]))
            return

        await callback_query.answer("Applying staff change…")
        user_id = int(session["target_id"])
        actor_id = int(session["actor_id"])
        try:
            if session["action"] == "grant":
                existing = await sudo_users.find_one({"_id": user_id})
                if existing:
                    collector_note = "existing collector powers preserved"
                else:
                    await sudo_users.update_one(
                        {"_id": user_id},
                        {"$set": {"powers": {power: True for power in ALL_POWERS}}},
                        upsert=True,
                    )
                    collector_note = "all collector powers enabled"
                music_ok = await mirror_to_music(user_id)
                music_note = "Music sudo mirrored" if music_ok else "Music mirror unavailable; collector access applied only"
                record_admin_action(f"sudo grant by {actor_id} for {user_id}: {collector_note}; {music_note}")
                result = f"✅ {collector_note}. {music_note}."
                title = "Staff grant complete"
            else:
                existing = await sudo_users.find_one({"_id": user_id})
                if existing:
                    await sudo_users.delete_one({"_id": user_id})
                    collector_note = "collector sudo revoked"
                else:
                    collector_note = "no collector sudo record existed"
                music_ok = await unmirror_from_music(user_id)
                music_note = "Music sudo revoked" if music_ok else "Music mirror unavailable; verify Music staff manually"
                record_admin_action(f"sudo revoke by {actor_id} for {user_id}: {collector_note}; {music_note}")
                result = f"✅ {collector_note}. {music_note}."
                title = "Staff revoke complete"
            await edit_panel(callback_query.message, rich_card(title, f"<code>{html.escape(result)}</code>", "✅"), reply_markup=InlineKeyboardMarkup([]))
        except Exception as exc:
            logger.exception("sudo %s failed for %s", session.get("action"), user_id)
            await edit_panel(
                callback_query.message,
                rich_card("Staff change failed", f"No success was reported: <code>{html.escape(str(exc))}</code>", "❌"),
                reply_markup=InlineKeyboardMarkup([]),
            )
        return

    if action == "list":
        if session.get("kind") not in {"list", "edit"}:
            await callback_query.answer("The roster session is no longer active.", show_alert=True)
            return
        try:
            page = int(argument or session.get("page", 1))
            session["kind"] = "list"
            session.pop("target_id", None)
            session.pop("target_name", None)
            text, markup = await _render_sudo_list(session, page)
            await callback_query.answer()
            await edit_panel(callback_query.message, text, reply_markup=markup)
        except Exception as exc:
            logger.exception("sudo roster refresh failed")
            await callback_query.answer("Could not refresh the roster. Try /waifusudolist again.", show_alert=True)
        return

    if action == "edit":
        if session.get("kind") != "list":
            await callback_query.answer("Open the roster again before editing a user.", show_alert=True)
            return
        try:
            user_id = int(argument or "")
        except (TypeError, ValueError):
            await callback_query.answer("Invalid user ID.", show_alert=True)
            return
        user_data = await sudo_users.find_one({"_id": user_id})
        if not user_data:
            await callback_query.answer("This sudo record no longer exists.", show_alert=True)
            return
        return_page = int(session.get("page", 1))
        session.update({"kind": "edit", "target_id": user_id, "target_name": f"User {user_id}", "return_page": return_page})
        await callback_query.answer()
        await _show_power_editor(callback_query.message, user_id, user_data, token=token, return_page=return_page)
        return

    if action == "back":
        if session.get("kind") != "edit" or session.get("return_page") is None:
            await callback_query.answer("No roster page to return to.", show_alert=True)
            return
        try:
            page = int(argument or session.get("return_page", 1))
            session["kind"] = "list"
            session.pop("target_id", None)
            session.pop("target_name", None)
            session.pop("return_page", None)
            text, markup = await _render_sudo_list(session, page)
            await callback_query.answer()
            await edit_panel(callback_query.message, text, reply_markup=markup)
        except Exception:
            logger.exception("sudo roster back navigation failed")
            await callback_query.answer("Could not return to the roster.", show_alert=True)
        return

    if action == "toggle":
        if session.get("kind") != "edit" or argument not in ALL_POWERS:
            await callback_query.answer("Unknown power or expired editor.", show_alert=True)
            return
        user_id = int(session["target_id"])
        user_data = await sudo_users.find_one({"_id": user_id})
        if not user_data:
            _SUDO_SESSIONS.pop(token, None)
            await callback_query.answer("This sudo record no longer exists.", show_alert=True)
            await edit_panel(callback_query.message, rich_card("Sudo account not found", "The role was removed. Reopen the roster to refresh.", "⚠️"), reply_markup=InlineKeyboardMarkup([]))
            return
        powers = user_data.get("powers") or {}
        new_status = not bool(powers.get(argument, False))
        await sudo_users.update_one({"_id": user_id}, {"$set": {f"powers.{argument}": new_status}})
        updated_user = await sudo_users.find_one({"_id": user_id}) or user_data
        record_admin_action(f"sudo power {argument} {'enabled' if new_status else 'disabled'} by {session['actor_id']} for {user_id}")
        await callback_query.answer(f"{argument}: {'enabled' if new_status else 'disabled'}")
        await _show_power_editor(
            callback_query.message,
            user_id,
            updated_user,
            token=token,
            return_page=session.get("return_page"),
        )
        return

    if action == "close":
        _SUDO_SESSIONS.pop(token, None)
        await callback_query.answer("Closed")
        await edit_panel(callback_query.message, rich_card("Sudo controls closed", "No pending change remains.", "ℹ️"), reply_markup=InlineKeyboardMarkup([]))
        return

    await callback_query.answer("Unexpected step — reopen the sudo controls.", show_alert=True)


__all__ = [
    "ALL_POWERS",
    "sudo_users",
    "add_sudo",
    "remove_sudo",
    "edit_sudo",
    "sudo_list",
    "sudo_control_callback",
]

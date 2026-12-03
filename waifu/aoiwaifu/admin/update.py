from aoiwaifu.unit.rich_ui import (
    reply_notice,
    edit_notice,
    reply_panel,
    edit_panel,
    reply_photo_panel,
    premium_button,
    rich_card,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
import asyncio
import re
import time
import uuid
from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, CallbackQuery
from aoiwaifu import collection, SUDO, app, user_collection, require_power
from aoiwaifu.admin.upload import require_character_image_url, edit_channel_card
from aoiwaifu.unit.aoi_rarity import rarity_map
from aoiwaifu.unit.media_kind import media_kind
from aoiwaifu.unit.aoi_parse_fix import EXTRA_COMMAND_PREFIXES
SUDO_USERS = SUDO

def _id_candidates(stored_id):
    """All storable forms of a character id (str/zero-padded/int), deduplicated."""
    s = str(stored_id)
    values = [stored_id, s]
    if s.isdigit():
        values.append(s.zfill(2))
        values.append(int(s))
    return list(dict.fromkeys(values))


async def _find_character_by_id(character_id):
    for candidate in _id_candidates(character_id):
        character = await collection.find_one({"id": candidate})
        if character:
            return character
    return None


_pending_deletes: dict = {}


def _prune_pending_deletes() -> None:
    now = time.monotonic()
    for token, pending in list(_pending_deletes.items()):
        if now - pending["created"] > _PENDING_UPDATE_TTL:
            _pending_deletes.pop(token, None)


@app.on_message(filters.command(["gdelete", "deletechar"]))
@require_power("delete_character")
async def delete_handler(client, message):
    lang = await get_effective_lang(message)
    args = (message.text or "").split()
    if len(args) != 2:
        await reply_notice(message, tr("Usage: /deletechar <id> — remove a character from the catalog and every collector harem.", lang))
        return
    try:
        character = await _find_character_by_id(args[1])
        if not character:
            await reply_notice(message, tr(f"Character with ID {args[1]} was not found in the database.", lang))
            return

        stored_id = character.get("id")
        id_values = _id_candidates(stored_id)
        total_users = await user_collection.count_documents({"characters.id": {"$in": id_values}})

        body = "\n".join((
            _character_card_lines(character, "🗑️"),
            "",
            f"⚡ <b>In harems:</b> <code>{total_users:,}</code> collector(s)",
            "⚠️ <b>This removes the character everywhere. It cannot be undone.</b>",
        ))
        caption = rich_card("DELETE CHARACTER", body, "🗑️")

        _prune_pending_deletes()
        token = uuid.uuid4().hex[:10]
        _pending_deletes[token] = {
            "created": time.monotonic(),
            "user_id": message.from_user.id,
            "stored_id": stored_id,
            "character_pk": character["_id"],
            "total_users": total_users,
        }
        keyboard = InlineKeyboardMarkup([[
            premium_button("Delete forever", emoji="TRASH", style="DANGER", callback_data=f"gdel_yes_{token}"),
            premium_button("Keep it", emoji="CLOSE", style="PRIMARY", callback_data=f"gdel_no_{token}"),
        ]])
        image_url = character.get("img_url")
        if image_url and media_kind(str(image_url)) != "video":
            sent = await reply_photo_panel(message, photo=image_url, caption=caption, reply_markup=keyboard)
            if sent:
                return
        await reply_panel(message, caption, reply_markup=keyboard)
    except Exception as exc:
        await reply_notice(message, tr(f"Error: {str(exc)}", lang))


@app.on_callback_query(filters.regex(r"^gdel_(yes|no)_([a-f0-9]{10})$"))
@require_power("delete_character")
async def delete_confirm(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    action, token = callback_query.matches[0].group(1, 2)
    pending = _pending_deletes.get(token)
    if not pending or time.monotonic() - pending["created"] > _PENDING_UPDATE_TTL:
        _pending_deletes.pop(token, None)
        await callback_query.answer("This delete confirmation expired. Run /deletechar again.", show_alert=True)
        return
    if callback_query.from_user.id != pending["user_id"]:
        await callback_query.answer("Only the admin who started this deletion can confirm it.", show_alert=True)
        return
    if action == "no":
        _pending_deletes.pop(token, None)
        await callback_query.answer("Kept the character.")
        await edit_notice(callback_query.message, tr("Deletion cancelled — the character stays in the catalog.", lang), emoji="ℹ️", title="Delete cancelled", reply_markup=InlineKeyboardMarkup([]))
        return

    pending = _pending_deletes.pop(token, None)
    await callback_query.answer("Deleting…")
    await edit_panel(callback_query.message, rich_card("DELETING", f"⏳ <b>Removing character #{html_escape(str(pending['stored_id']))}…</b>", "🗑️"), reply_markup=InlineKeyboardMarkup([]))
    try:
        stored_id = pending["stored_id"]
        await collection.delete_one({"_id": pending["character_pk"]})
        id_values = _id_candidates(stored_id)
        update_result = await user_collection.update_many(
            {"characters.id": {"$in": id_values}},
            {"$pull": {"characters": {"id": {"$in": id_values}}}},
        )
        body = "\n".join((
            f"🗑️ <b>Character #{html_escape(str(stored_id))} deleted.</b>",
            "",
            f"⚡ <b>Removed from:</b> <code>{update_result.modified_count:,}</code> collector harem(s)",
        ))
        await edit_panel(callback_query.message, rich_card("CHARACTER DELETED", body, "🗑️"), reply_markup=InlineKeyboardMarkup([]))
    except Exception as exc:
        await edit_notice(callback_query.message, tr(f"Error: {str(exc)}", lang), emoji="❌", title="Delete failed")


def _is_character_update_request(_, __, message):
    command = getattr(message, "command", []) or []
    if not command:
        return False
    name = str(command[0]).split("@", 1)[0].lower()
    # Bare /update belongs to the music updater; character /update requires args.
    return name == "gupdate" or (name == "update" and len(command) > 1)


_FIELD_ALIASES = {"image": "img_url", "img": "img_url", "pic": "img_url", "video": "vid_url"}
VALID_FIELDS = {"img_url", "vid_url", "name", "anime", "rarity"}
FIELD_LABELS = {"img_url": "image", "vid_url": "video", "name": "name", "anime": "anime", "rarity": "rarity"}
_pending_updates: dict = {}
_PENDING_UPDATE_TTL = 10 * 60


def _prune_pending_updates() -> None:
    now = time.monotonic()
    for token, pending in list(_pending_updates.items()):
        if now - pending["created"] > _PENDING_UPDATE_TTL:
            _pending_updates.pop(token, None)


def _coerce_field_value(field: str, raw: str, lang: str):
    """Normalise a raw CLI value for one field; raises ValueError with a user-facing message."""
    value = " ".join(str(raw).split())
    if field in {"name", "anime"}:
        # Admin shorthand: dashes/underscores mean "words", so title-case them.
        # A value without them is used exactly as typed — stylized casing wins.
        if "-" in value or "_" in value:
            return value.replace("-", " ").replace("_", " ").title()
        return value
    if field == "rarity":
        try:
            return rarity_map[int(value)]
        except (KeyError, ValueError):
            raise ValueError(f"Invalid rarity number. Choose a number from 1 to {len(rarity_map)}.")
    # img_url / vid_url
    try:
        return require_character_image_url(value)
    except ValueError as exc:
        raise ValueError(str(exc))


def html_escape(text: str) -> str:
    import html as _html
    return _html.escape(text)


def _character_card_lines(character: dict, heading_emoji: str = "🎴") -> str:
    name = html_escape(str(character.get("name") or "Unknown"))
    anime = html_escape(str(character.get("anime") or "Unknown"))
    rarity = html_escape(str(character.get("rarity") or "Unknown"))
    stored_id = character.get("id", "?")
    return "\n".join((
        f"{heading_emoji} <b>{name}</b>  ·  <code>#{stored_id}</code>",
        f"📺 <i>{anime}</i>",
        f"💎 <b>Rarity:</b> {rarity}",
    ))


async def _build_update_preview(character, field_to_update, new_value, lang: str):
    stored_id = character.get("id")
    old_value = character.get(field_to_update)
    if old_value is None or (field_to_update == "img_url" and not old_value):
        old_value = "—"
    old_shown = html_escape(str(old_value))
    new_shown = html_escape(str(new_value))
    if len(old_shown) > 80:
        old_shown = old_shown[:77] + "…"
    if len(new_shown) > 80:
        new_shown = new_shown[:77] + "…"

    id_values = _id_candidates(stored_id)
    total_users = await user_collection.count_documents({"characters.id": {"$in": id_values}})

    # Mirror upload.py: a video URL assigned to img_url also becomes vid_url.
    sync_vid = field_to_update == "img_url" and media_kind(str(new_value)) == "video"
    body = "\n".join((
        _character_card_lines(character, "✏️"),
        "",
        f"🔧 <b>Field:</b> <code>{FIELD_LABELS[field_to_update]}</code>",
        f"↤ <b>Old:</b> <code>{old_shown}</code>",
        f"↦ <b>New:</b> <code>{new_shown}</code>",
        f"⚡ <b>Syncs:</b> <code>{total_users:,}</code> collector harem(s)" + ("  ·  🎥 vid_url synced too" if sync_vid else ""),
    ))
    caption = rich_card("UPDATE CHARACTER", body, "✏️")
    return caption, total_users, sync_vid


@app.on_message(filters.command(["gupdate", "update"]) & filters.create(_is_character_update_request))
@require_power("update_character")
async def update(client: Client, message: Message):
    """Summon-style /update <id> <field> <value> with a rich preview confirmation."""
    lang = await get_effective_lang(message)
    parts = (message.text or "").split()
    if len(parts) == 2:
        await _start_field_wizard(client, message, parts[1], lang)
        return
    if len(parts) == 3:
        # /gupdate <id> <field> — open the wizard pre-focused on that field.
        alias = _FIELD_ALIASES.get(parts[2].strip().lower(), parts[2].strip().lower())
        preselect = {"img_url": "image", "vid_url": "video"}.get(alias, alias)
        if preselect not in _WIZARD_FIELDS:
            await reply_notice(
                message,
                tr("Invalid field. Use name, anime, rarity, image, or video — or send /gupdate <id> for the button wizard.", lang),
            )
            return
        await _start_field_wizard(client, message, parts[1], lang, preselect=preselect)
        return
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) != 4:
        await reply_notice(
            message,
            tr("Usage: /gupdate <id> · /gupdate <id> <field> · /gupdate <id> <field> <new-value>", lang),
        )
        return
    character_id = parts[1]
    field_to_update = _FIELD_ALIASES.get(parts[2].strip().lower(), parts[2].strip().lower())
    raw_value = parts[3]
    if field_to_update not in VALID_FIELDS:
        await reply_notice(message, tr("Invalid field. Use name, anime, rarity, image, or video.", lang))
        return

    try:
        character = await _find_character_by_id(character_id)
        if not character:
            await reply_notice(message, tr(f"Character with ID {character_id} was not found.", lang))
            return
        try:
            new_value = _coerce_field_value(field_to_update, raw_value, lang)
        except ValueError as exc:
            await reply_notice(message, tr(str(exc), lang))
            return

        caption, total_users, sync_vid = await _build_update_preview(character, field_to_update, new_value, lang)

        _prune_pending_updates()
        token = uuid.uuid4().hex[:10]
        _pending_updates[token] = {
            "created": time.monotonic(),
            "user_id": message.from_user.id,
            "user_name": message.from_user.first_name or "Admin",
            "character_pk": character["_id"],
            "stored_id": character.get("id"),
            "field_to_update": field_to_update,
            "new_value": new_value,
            "old_value": character.get(field_to_update),
            "sync_vid_url": sync_vid,
            "total_users": total_users,
        }
        keyboard = _confirm_keyboard(token)
        image_url = character.get("img_url")
        if image_url and media_kind(str(image_url)) != "video":
            sent = await reply_photo_panel(message, photo=image_url, caption=caption, reply_markup=keyboard)
            if sent:
                return
        await reply_panel(message, caption, reply_markup=keyboard)
    except Exception as exc:
        await reply_notice(message, tr(f"Error: {str(exc)}", lang))


# --- Interactive /gupdate wizard ---------------------------------------------
# /gupdate <id> alone opens a button-driven flow: pick a field (Rarity opens a
# rarity picker directly), send the value, get the same preview + confirm card
# as /gupdate <id> <field> <value>. One active wizard per admin per chat,
# 10-minute TTL, nothing persisted until the familiar Confirm tap.

_update_wizards: dict = {}
_WIZARD_TTL = 10 * 60

_WIZARD_FIELDS = {
    "name": ("Name", "name"),
    "anime": ("Anime", "anime"),
    "rarity": ("Rarity", "rarity"),
    "image": ("Image", "img_url"),
    "video": ("Video", "vid_url"),
}

_WIZARD_HINTS = {
    "name": "Send the new name — e.g. <code>beast-gohan</code> (dashes become spaces).",
    "anime": "Send the new anime title — e.g. <code>demon-slayer</code>.",
    "image": "Send the new image URL — direct HTTPS from files.catbox.moe, i.ibb.co or endtrz.vercel.app.",
    "video": "Send the new video URL — direct HTTPS from files.catbox.moe, i.ibb.co or endtrz.vercel.app.",
}


def _prune_update_wizards() -> None:
    now = time.monotonic()
    for token, wiz in list(_update_wizards.items()):
        if now - wiz["created"] > _WIZARD_TTL:
            _update_wizards.pop(token, None)
    if len(_update_wizards) > 4096:
        oldest = sorted(_update_wizards, key=lambda t: _update_wizards[t]["created"])
        for token in oldest[: len(_update_wizards) - 4096]:
            _update_wizards.pop(token, None)


def _confirm_keyboard(token: str):
    return InlineKeyboardMarkup([[
        premium_button("Confirm update", emoji="CHECK_CIRCLE", style="SUCCESS", callback_data=f"gupd_yes_{token}"),
        premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"gupd_no_{token}"),
    ]])


def _field_keyboard(token: str):
    return InlineKeyboardMarkup([
        [
            premium_button("Name", emoji="USER", style="PRIMARY", callback_data=f"gunp:field:{token}:name"),
            premium_button("Anime", emoji="ANIME", style="PRIMARY", callback_data=f"gunp:field:{token}:anime"),
            premium_button("Rarity", emoji="STAR", style="SUCCESS", callback_data=f"gunp:field:{token}:rarity"),
        ],
        [
            premium_button("Image", emoji="IMAGE_PHOTO", style="PRIMARY", callback_data=f"gunp:field:{token}:image"),
            premium_button("Video", emoji="VIDEO_ON", style="PRIMARY", callback_data=f"gunp:field:{token}:video"),
        ],
        [premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"gunp:cancel:{token}")],
    ])


def _rarity_keyboard(token: str):
    rows = []
    items = list(rarity_map.items())
    for index in range(0, len(items), 3):
        rows.append([
            premium_button(str(value), emoji=None, style="PRIMARY", callback_data=f"gunp:rarity:{token}:{key}")
            for key, value in items[index : index + 3]
        ])
    rows.append([premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"gunp:cancel:{token}")])
    return InlineKeyboardMarkup(rows)


def _cancel_keyboard(token: str):
    return InlineKeyboardMarkup([[
        premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"gunp:cancel:{token}"),
    ]])


def _truncate_url(url: str, limit: int = 64) -> str:
    url = str(url or "").strip()
    if len(url) > limit:
        return url[: limit - 1] + "…"
    return url


def _wizard_card_lines(character: dict) -> str:
    card = _character_card_lines(character, "✏️")
    image = html_escape(_truncate_url(character.get("img_url"))) or "—"
    video = html_escape(_truncate_url(character.get("vid_url"))) or "—"
    return "\n".join((
        card,
        f"🖼 <code>{image}</code>",
        f"🎬 <code>{video}</code>",
    ))


async def _start_field_wizard(client, message, character_id, lang: str, *, preselect: str | None = None) -> None:
    try:
        character = await _find_character_by_id(character_id)
    except Exception as exc:
        await reply_notice(message, tr(f"Error: {str(exc)}", lang))
        return
    if not character:
        await reply_notice(message, tr(f"Character with ID {character_id} was not found.", lang))
        return
    _prune_update_wizards()
    # One active wizard per admin per chat.
    for token, wiz in list(_update_wizards.items()):
        if wiz.get("user_id") == message.from_user.id and wiz.get("chat_id") == message.chat.id:
            _update_wizards.pop(token, None)
    token = uuid.uuid4().hex[:10]
    wiz = {
        "created": time.monotonic(),
        "user_id": message.from_user.id,
        "user_name": message.from_user.first_name or "Admin",
        "chat_id": message.chat.id,
        "character_pk": character["_id"],
        "stored_id": character.get("id"),
        "field": None,
        "step": "field",
        "message_id": None,
        "card": _wizard_card_lines(character),
    }
    _update_wizards[token] = wiz
    if preselect in _WIZARD_FIELDS:
        label, field_name = _WIZARD_FIELDS[preselect]
        wiz["field"] = field_name
        wiz["step"] = "rarity" if preselect == "rarity" else "await_value"
        if preselect == "rarity":
            panel = rich_card(
                "Pick the new rarity",
                wiz["card"] + f"\n\nRarity for <b>#{html_escape(str(wiz['stored_id']))}</b>:",
                "⭐",
            )
            keyboard = _rarity_keyboard(token)
        else:
            panel = rich_card(
                f"Update {label.lower()} for #{html_escape(str(wiz['stored_id']))}",
                wiz["card"] + "\n\n" + _WIZARD_HINTS[preselect],
                "✏️",
            )
            keyboard = _cancel_keyboard(token)
    else:
        panel = rich_card("Update character", wiz["card"] + "\n\nPick a field to edit:", "✏️")
        keyboard = _field_keyboard(token)
    sent = await reply_panel(message, panel, reply_markup=keyboard)
    if sent is not None:
        wiz["message_id"] = getattr(sent, "id", None) or getattr(sent, "message_id", None)


@app.on_callback_query(filters.regex(r"^gunp:(field|rarity|cancel):([a-f0-9]{10})(?::([A-Za-z0-9]+))?$"))
@require_power("update_character")
async def update_wizard_button(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    action, token, arg = callback_query.matches[0].group(1, 2, 3)
    wiz = _update_wizards.get(token)
    if not wiz or time.monotonic() - wiz["created"] > _WIZARD_TTL:
        _update_wizards.pop(token, None)
        await callback_query.answer("This update session expired. Run /gupdate <id> again.", show_alert=True)
        return
    if callback_query.from_user.id != wiz["user_id"]:
        await callback_query.answer("Only the admin who started this update can use its buttons.", show_alert=True)
        return
    message = callback_query.message
    stored_id = wiz.get("stored_id")
    if action == "cancel":
        _update_wizards.pop(token, None)
        await callback_query.answer("Update cancelled.")
        await edit_panel(
            message,
            rich_card("Update cancelled", f"No changes were made to <b>#{html_escape(str(stored_id))}</b>.", "ℹ️"),
            reply_markup=InlineKeyboardMarkup([]),
        )
        return
    if action == "field":
        key = (arg or "").lower()
        if key not in _WIZARD_FIELDS:
            await callback_query.answer("Unknown field.", show_alert=True)
            return
        label, field_name = _WIZARD_FIELDS[key]
        wiz["field"] = field_name
        if key == "rarity":
            wiz["step"] = "rarity"
            await edit_panel(
                message,
                rich_card("Pick the new rarity", wiz["card"] + f"\n\nRarity for <b>#{html_escape(str(stored_id))}</b>:", "⭐"),
                reply_markup=_rarity_keyboard(token),
            )
        else:
            wiz["step"] = "await_value"
            await edit_panel(
                message,
                rich_card(
                    f"Update {label.lower()} for #{html_escape(str(stored_id))}",
                    wiz["card"] + "\n\n" + _WIZARD_HINTS[key],
                    "✏️",
                ),
                reply_markup=_cancel_keyboard(token),
            )
        await callback_query.answer()
        return
    # action == "rarity": jump straight from the picker to the preview.
    try:
        rarity_key = int(arg or "")
        new_value = rarity_map[rarity_key]
    except (TypeError, ValueError, KeyError):
        await callback_query.answer("Unknown rarity.", show_alert=True)
        return
    wiz["step"] = "preview"
    await callback_query.answer()
    await _wizard_preview(client, message, wiz, token, new_value, lang, from_callback=True)


_COMMAND_PREFIXES = ("/",) + tuple(EXTRA_COMMAND_PREFIXES)


def _looks_like_command(text: str) -> bool:
    text = (text or "").lstrip()
    if not text:
        return True
    return any(text.startswith(prefix) for prefix in _COMMAND_PREFIXES)


@app.on_message((filters.group | filters.private) & (filters.text | filters.caption) & ~filters.service)
async def _capture_wizard_value(client, message):
    user = getattr(message, "from_user", None)
    if user is None:
        return
    if _looks_like_command(message.text or message.caption):
        return
    token, wiz = None, None
    for candidate_token, candidate in list(_update_wizards.items()):
        if (
            candidate.get("step") == "await_value"
            and candidate.get("user_id") == user.id
            and candidate.get("chat_id") == getattr(getattr(message, "chat", None), "id", None)
        ):
            token, wiz = candidate_token, candidate
            break
    if wiz is None:
        return
    text = (message.text or message.caption or "").strip()
    if not text:
        return
    lang = await get_effective_lang(message)
    try:
        new_value = _coerce_field_value(wiz["field"], text, lang)
    except ValueError as exc:
        # Keep the wizard armed; the original prompt with its Cancel button stays visible.
        await reply_notice(
            message,
            tr(f"⚠️ {html_escape(str(exc))} Send a valid value or tap Cancel on the prompt above.", lang),
        )
        return
    wiz["step"] = "preview"
    await _wizard_preview(client, message, wiz, token, new_value, lang)


async def _wizard_preview(client, message, wiz, token, new_value, lang, *, from_callback: bool = False):
    stored_id = wiz.get("stored_id")
    field_to_update = wiz.get("field") or "name"
    try:
        character = await _find_character_by_id(stored_id)
        caption, total_users, sync_vid = (None, None, False)
        if character:
            caption, total_users, sync_vid = await _build_update_preview(character, field_to_update, new_value, lang)
    except Exception as exc:
        # Keep the wizard armed so the admin can simply re-send the value.
        wiz["step"] = "await_value" if field_to_update != "rarity" else "rarity"
        await reply_notice(
            message,
            tr(f"⚠️ Could not build the preview ({html_escape(str(exc))}). Send the value again — nothing was saved.", lang),
        )
        return
    if not character:
        _update_wizards.pop(token, None)
        await edit_panel(
            message,
            rich_card("Not found", f"Character <b>#{html_escape(str(stored_id))}</b> disappeared from the catalog.", "⚠️"),
            reply_markup=InlineKeyboardMarkup([]),
        )
        return
    _prune_pending_updates()
    new_token = uuid.uuid4().hex[:10]
    _pending_updates[new_token] = {
        "created": time.monotonic(),
        "user_id": wiz["user_id"],
        "user_name": wiz.get("user_name") or "Admin",
        "character_pk": character["_id"],
        "stored_id": stored_id,
        "field_to_update": field_to_update,
        "new_value": new_value,
        "old_value": character.get(field_to_update),
        "sync_vid_url": sync_vid,
        "total_users": total_users,
    }
    _update_wizards.pop(token, None)
    keyboard = _confirm_keyboard(new_token)
    # The wizard prompt is now redundant — the preview is the source of truth.
    if from_callback:
        try:
            await edit_panel(
                message,
                rich_card("Got it", "Confirm or cancel the update below.", "✅"),
                reply_markup=InlineKeyboardMarkup([]),
            )
        except Exception:
            pass
    else:
        try:
            wizard_message_id = wiz.get("message_id")
            if wizard_message_id is not None:
                await client.delete_messages(message.chat.id, [wizard_message_id])
        except Exception:
            pass
    image_url = character.get("img_url")
    if image_url and media_kind(str(image_url)) != "video":
        sent = await reply_photo_panel(message, photo=image_url, caption=caption, reply_markup=keyboard)
        if sent:
            return
    await reply_panel(message, caption, reply_markup=keyboard)


async def _apply_character_update(client, status_message, pending, lang: str) -> None:
    """Apply a confirmed update to the catalog and every holder's harem, with progress."""
    field_to_update = pending["field_to_update"]
    new_value = pending["new_value"]
    stored_id = pending["stored_id"]

    set_fields = {field_to_update: new_value}
    if pending.get("sync_vid_url"):
        set_fields["vid_url"] = new_value
    await collection.update_one({"_id": pending["character_pk"]}, {"$set": set_fields})

    id_values = _id_candidates(stored_id)
    total_users = pending.get("total_users", 0)
    if total_users == 0:
        await edit_channel_card(
            status_message,
            tr("Character updated successfully. No collector harems reference it.", lang),
            reply_markup=InlineKeyboardMarkup([]),
        )
        return

    progress_message = status_message
    updated_count = 0
    next_progress_update = 10
    async for user in user_collection.find({"characters.id": {"$in": id_values}}):
        user_set = {f"characters.$.{field_to_update}": new_value}
        if pending.get("sync_vid_url"):
            user_set["characters.$.vid_url"] = new_value
        await user_collection.update_one(
            {"_id": user["_id"], "characters.id": {"$in": id_values}},
            {"$set": user_set},
        )
        updated_count += 1
        progress = updated_count / total_users * 100
        if progress >= next_progress_update:
            await edit_channel_card(progress_message, tr(f"Updating: {int(progress)}% completed…", lang))
            next_progress_update += 10
            await asyncio.sleep(0.2)

    old_shown = html_escape(str(pending.get("old_value") or "—"))
    if len(old_shown) > 80:
        old_shown = old_shown[:77] + "…"
    new_shown = html_escape(str(new_value))
    if len(new_shown) > 80:
        new_shown = new_shown[:77] + "…"
    body = "\n".join((
        f"🎴 <b>Character #{html_escape(str(stored_id))} updated!</b>",
        "",
        f"🔧 <b>Field:</b> <code>{FIELD_LABELS[field_to_update]}</code>",
        f"↤ <b>Old:</b> <code>{old_shown}</code>",
        f"↦ <b>New:</b> <code>{new_shown}</code>",
        f"⚡ <b>Harems synced:</b> <code>{updated_count:,}/{total_users:,}</code>" + ("  ·  🎥 vid_url synced" if pending.get("sync_vid_url") else ""),
    ))
    await edit_channel_card(status_message, rich_card("CHARACTER UPDATED", body, "✅"), reply_markup=InlineKeyboardMarkup([]))


@app.on_callback_query(filters.regex(r"^gupd_(yes|no)_([a-f0-9]{10})$"))
@require_power("update_character")
async def update_confirm(client: Client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    action, token = callback_query.matches[0].group(1, 2)
    pending = _pending_updates.get(token)
    if not pending or time.monotonic() - pending["created"] > _PENDING_UPDATE_TTL:
        _pending_updates.pop(token, None)
        await callback_query.answer("This update confirmation expired. Run /gupdate again.", show_alert=True)
        return
    if callback_query.from_user.id != pending["user_id"]:
        await callback_query.answer("Only the admin who started this update can confirm it.", show_alert=True)
        return
    if action == "no":
        _pending_updates.pop(token, None)
        await callback_query.answer("Update cancelled.")
        await edit_channel_card(
            callback_query.message,
            rich_card("Update cancelled", "No changes were made.", "ℹ️"),
            reply_markup=InlineKeyboardMarkup([]),
        )
        return

    pending = _pending_updates.pop(token, None)
    await callback_query.answer("Applying update…")
    await edit_channel_card(callback_query.message, rich_card("APPLYING UPDATE", f"⏳ <b>Updating character #{html_escape(str(pending['stored_id']))}…</b>", "⏳"), reply_markup=InlineKeyboardMarkup([]))
    try:
        await _apply_character_update(client, callback_query.message, pending, lang)
    except Exception as exc:
        await edit_channel_card(
            callback_query.message,
            rich_card("Update failed", html_escape(str(exc)), "❌"),
            reply_markup=InlineKeyboardMarkup([]),
        )


@app.on_message(filters.command('maxupdate'))
@require_power('update_character')
async def update_multiple(client: Client, message: Message):
    lang = await get_effective_lang(message)
    try:
        args = message.text.split()
        if len(args) < 4:
            await reply_notice(message, tr('Usage: /maxupdate id1,id2,id3 <name|anime|rarity|image|video> new_value', lang))
            return
        character_ids = [cid.strip() for cid in args[1].split(',') if cid.strip()]
        field_to_update = _FIELD_ALIASES.get(args[2].strip().lower(), args[2].strip().lower())
        new_value = ' '.join(args[3:])
        valid_fields = ['img_url', 'vid_url', 'name', 'anime', 'rarity']
        if field_to_update not in valid_fields:
            await reply_notice(message, tr(f"Invalid field. Use one of: {', '.join(valid_fields)}", lang))
            return
        try:
            new_value = _coerce_field_value(field_to_update, new_value, lang)
        except ValueError as exc:
            await reply_notice(message, tr(str(exc), lang))
            return
        sync_vid = field_to_update == "img_url" and media_kind(str(new_value)) == "video"
        set_fields = {field_to_update: new_value}
        if sync_vid:
            set_fields["vid_url"] = new_value

        total_characters = len(character_ids)
        updated_characters = 0
        skipped_characters = 0
        total_users_updated = 0
        progress_message = await reply_notice(message, tr('Updating: 0% completed...', lang))
        next_progress_update = 10
        for i, character_id in enumerate(character_ids, start=1):
            id_values = _id_candidates(character_id)
            result = await collection.update_one({'id': {'$in': id_values}}, {'$set': set_fields})
            if result.modified_count == 0:
                # match-but-unchanged still counts as found for reporting purposes
                existing = await collection.find_one({'id': {'$in': id_values}}, {'_id': 1})
                if not existing:
                    skipped_characters += 1
                    continue
            harem_set = {f'characters.$.{field_to_update}': new_value}
            if sync_vid:
                harem_set['characters.$.vid_url'] = new_value
            users_cursor = user_collection.find({'characters.id': {'$in': id_values}})
            async for user in users_cursor:
                await user_collection.update_one({'_id': user['_id'], 'characters.id': {'$in': id_values}}, {'$set': harem_set})
                total_users_updated += 1
            updated_characters += 1
            progress = i / total_characters * 100
            if progress >= next_progress_update:
                await edit_notice(progress_message, tr(f'Updating: {int(progress)}% completed...', lang))
                next_progress_update += 10
                await asyncio.sleep(0.2)
        await edit_panel(
            progress_message,
            rich_card(
                "BULK UPDATE COMPLETE",
                f"✅ <b>Done.</b>\n\n"
                f"🎴 <b>Characters updated:</b> <code>{updated_characters:,}/{total_characters:,}</code>\n"
                + (f"⚠️ <b>Skipped (not found):</b> <code>{skipped_characters:,}</code>\n" if skipped_characters else "")
                + f"⚡ <b>User collections synced:</b> <code>{total_users_updated:,}</code>"
                + ("  ·  🎥 vid_url synced" if sync_vid else ""),
                "📦",
            ),
            reply_markup=InlineKeyboardMarkup([]),
        )
    except Exception as e:
        await reply_notice(message, tr(f'Error: {str(e)}', lang))

@app.on_message(filters.command('findani') & filters.user(SUDO_USERS))
async def find_anime_ids(client: Client, message: Message):
    lang = await get_effective_lang(message)
    try:
        args = message.text.split(maxsplit=1)
        if len(args) < 2:
            await reply_notice(message, tr('Please provide an anime name. Usage: /findani {anime name}', lang))
            return
        anime_name = re.escape(args[1].strip().lower())
        characters_cursor = collection.find({'anime': {'$regex': f'^{anime_name}$', '$options': 'i'}}, {'id': 1})
        character_ids = [str(character['id']) for character in await characters_cursor.to_list(length=None)]
        if not character_ids:
            await reply_notice(message, tr(f'No characters found for anime name: {anime_name}', lang))
        else:
            ids_list = ','.join(character_ids)
            await reply_notice(message, tr(f"Found {len(character_ids)} character(s) for '{anime_name}':\n{ids_list}\n\nFeed it straight into /maxupdate, e.g.\n/maxupdate {ids_list} rarity 4", lang))
    except Exception as e:
        await reply_notice(message, tr(f'Error: {str(e)}', lang))


# Delete every character belonging to a rarity (VIP only).
@app.on_message(filters.command('rdelete'))
@require_power('VIP')
async def rarity_delete_handler(client, message):
    lang = await get_effective_lang(message)
    args = message.text.split()
    if len(args) != 2 or not args[1].isdigit():
        await reply_notice(message, tr(f'Usage: /rdelete rarity_number (1-{len(rarity_map)})', lang))
        return

    rarity_number = int(args[1])
    rarity_name = rarity_map.get(rarity_number)
    if not rarity_name:
        await reply_notice(message, tr(f'Invalid rarity number. Choose 1 to {len(rarity_map)}.', lang))
        return

    count = await collection.count_documents({'rarity': rarity_name})
    if count == 0:
        await reply_notice(message, tr(f'No characters found for rarity: {rarity_name}', lang))
        return

    keyboard = InlineKeyboardMarkup([
        [
            premium_button('Confirm Delete', emoji='TRASH_DELETE', style='DANGER', callback_data=f'rdel_yes_{rarity_number}_{message.from_user.id}'),
            premium_button('Cancel', emoji='CLOSE', style='PRIMARY', callback_data=f'rdel_no_{message.from_user.id}')
        ]
    ])
    await reply_notice(message,
        tr(f'⚠️ <b>WARNING: PERMANENT BULK DELETE</b>\n\nRarity: {rarity_name}\nCharacters found: {count}\n\nConfirming deletes ALL characters of this rarity from the database and every collector\'s harem. This action cannot be undone.', lang),
        reply_markup=keyboard
    )


@app.on_callback_query(filters.regex(r'^rdel_(yes_(\d+)|(no))_(\d+)$'))
@require_power('VIP')
async def rarity_delete_confirm(client, callback_query: CallbackQuery):
    lang = await get_effective_lang(callback_query)
    action = callback_query.matches[0].group(1)
    owner_id = int(callback_query.matches[0].group(4))
    if callback_query.from_user.id != owner_id:
        await callback_query.answer(tr('This confirmation belongs to another user.', lang), show_alert=True)
        return

    if action == 'no':
        await edit_notice(callback_query.message, tr('❌ Rarity deletion cancelled.', lang), reply_markup=InlineKeyboardMarkup([]))
        await callback_query.answer()
        return

    rarity_number = int(callback_query.matches[0].group(2))
    rarity_name = rarity_map.get(rarity_number)
    if not rarity_name:
        await callback_query.answer(tr('Invalid rarity.', lang), show_alert=True)
        return

    matching = await collection.find({'rarity': rarity_name}, {'id': 1}).to_list(length=None)
    character_ids = [str(item['id']) for item in matching if item.get('id') is not None]
    if not character_ids:
        await edit_notice(callback_query.message, tr('No matching characters remain. Nothing was deleted.', lang))
        await callback_query.answer()
        return

    result = await collection.delete_many({'rarity': rarity_name})
    users_result = await user_collection.update_many(
        {'characters.id': {'$in': character_ids}},
        {'$pull': {'characters': {'id': {'$in': character_ids}}}}
    )
    await edit_notice(callback_query.message,
        tr(f'✅ <b>Rarity deletion completed</b>\n\nRarity: {rarity_name}\nDeleted characters: {result.deleted_count}\nUser collections updated: {users_result.modified_count}', lang),
        reply_markup=InlineKeyboardMarkup([])
    )
    await callback_query.answer('Deletion completed.', show_alert=True)

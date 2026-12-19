from aoiwaifu.unit.rich_ui import (
    reply_notice,
    edit_notice,
    reply_panel,
    edit_panel,
    reply_photo_panel,
    premium_button,
    rich_card,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, DEFAULT_LANG
import asyncio
import logging
import re
import time
import uuid
from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, CallbackQuery, ForceReply
from aoiwaifu import collection, SUDO, app, user_collection, require_power
from aoiwaifu.admin.upload import require_character_image_url
from aoiwaifu.unit.aoi_rarity import rarity_emoji_id, rarity_map
from aoiwaifu.unit.media_kind import media_kind
from aoiwaifu.unit.aoi_parse_fix import EXTRA_COMMAND_PREFIXES
from fiona_shared.replies import is_wizard_reply, same_chat_reply_id
SUDO_USERS = SUDO

logger = logging.getLogger(__name__)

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
    """/gupdate <id>: button wizard. /gupdate <id> <field>: wizard pre-focused. /gupdate <id> <field> <value>: one-shot with preview confirmation."""
    lang = await _safe_lang(message)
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
            tr("Usage: /gupdate <id> (button wizard) · /gupdate <id> <field> · /gupdate <id> <field> <value>", lang),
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
            "chat_id": message.chat.id,
            "wizard_token": None,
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
# /gupdate <id> opens a button-driven flow: pick a field (Rarity gets a built-in
# rarity grid), reply to the prompt with the new value, then get the usual
# preview card with Confirm/Cancel. The value prompt is a native ForceReply
# message and the capture handler only accepts replies to it, so arbitrary
# chatter from the admin is never mistaken for a value. Nothing is persisted
# until the familiar Confirm tap. One wizard per admin per chat, 10-minute TTL.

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
_WIZARD_EXAMPLES = {
    "name": "e.g. beast-gohan",
    "anime": "e.g. demon-slayer",
    "image": "e.g. https://files.catbox.moe/abc123.jpg",
    "video": "e.g. https://files.catbox.moe/abc123.mp4",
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


def _confirm_keyboard(token: str, *, editable: bool = False):
    rows = [[
        premium_button("Confirm update", emoji="CHECK_CIRCLE", style="SUCCESS", callback_data=f"gupd_yes_{token}"),
        premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"gupd_no_{token}"),
    ]]
    if editable:
        rows.append([premium_button("Change value", emoji="PENCIL", style="PRIMARY", callback_data=f"gupd_edit_{token}")])
    return InlineKeyboardMarkup(rows)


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
            premium_button(str(value), emoji=rarity_emoji_id(value), style="PRIMARY", callback_data=f"gunp:rarity:{token}:{key}")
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


def _plain_preview_text(caption: str) -> str:
    text = re.sub(r"<[^>]+>", "", str(caption or ""))
    for entity, plain in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#x27;", "'"), ("&#39;", "'")):
        text = text.replace(entity, plain)
    return text.strip()


async def _safe_lang(value) -> str:
    try:
        return await get_effective_lang(value)
    except Exception:
        return DEFAULT_LANG


async def _reply_safe(message, text: str) -> None:
    """Reply through the shared notice lane (which itself falls back to a
    native text message when Richgram is down). Never raises into the dispatcher."""
    try:
        await reply_notice(message, tr(html_escape(str(text)), DEFAULT_LANG))
    except Exception:
        pass


async def _send_value_prompt(client, hint_message, wiz: dict, field_key: str) -> None:
    """Send a native ForceReply prompt, including Richgram-ref fallback."""
    example = _WIZARD_EXAMPLES.get(field_key, "")
    text = (
        f"✏️ Reply to THIS message with the new {field_key} "
        f"({example}) — or tap Cancel on the card above."
    )
    reply_text = getattr(hint_message, "reply_text", None)
    try:
        chat_id = wiz.get("chat_id") or getattr(getattr(hint_message, "chat", None), "id", None)
        message_id = wiz.get("command_message_id")
        if message_id is None:
            message_id = getattr(hint_message, "id", None) or getattr(hint_message, "message_id", None)
        if chat_id is None or message_id is None:
            raise RuntimeError("Could not target the update wizard prompt.")
        force_reply = ForceReply(selective=True, placeholder="New value…")
        if wiz.get("command_message_id") is not None or not callable(reply_text):
            try:
                sent = await client.send_message(
                    chat_id=chat_id,
                    text=text,
                    reply_to_message_id=message_id,
                    reply_markup=force_reply,
                    disable_web_page_preview=True,
                )
            except Exception:
                if not callable(reply_text):
                    raise
                sent = await reply_text(
                    text,
                    reply_markup=force_reply,
                    disable_web_page_preview=True,
                )
        else:
            sent = await reply_text(
                text,
                reply_markup=force_reply,
                disable_web_page_preview=True,
            )
        wiz["prompt_id"] = getattr(sent, "id", None) or getattr(sent, "message_id", None)
        wiz["prompt_message"] = sent
    except Exception as exc:
        logger.warning("gupdate wizard: could not send ForceReply prompt: %s", exc)
        wiz["prompt_id"] = None
        wiz["prompt_message"] = None


async def _start_field_wizard(client, message, character_id, lang: str, *, preselect: str | None = None) -> None:
    try:
        character = await _find_character_by_id(character_id)
    except Exception as exc:
        await _reply_safe(message, f"Could not read the catalog ({exc}). Nothing was changed.")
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
        "command_message_id": getattr(message, "id", None) or getattr(message, "message_id", None),
        "character_pk": character["_id"],
        "stored_id": character.get("id"),
        "field": None,
        "step": "field",
        "prompt_id": None,
        "prompt_message": None,
        "hint_message": None,
        "card": _wizard_card_lines(character),
    }
    _update_wizards[token] = wiz
    if preselect in _WIZARD_FIELDS:
        await _enter_wizard_step(client, message, wiz, preselect, lang)
        return
    panel = rich_card("Update character", wiz["card"] + "\n\nPick a field to edit:", "✏️")
    hint = None
    try:
        hint = await reply_panel(message, panel, reply_markup=_field_keyboard(token))
    except Exception as exc:
        logger.warning("gupdate wizard: could not send the picker: %s", exc)
    wiz["hint_message"] = hint
    if hint is None:
        _update_wizards.pop(token, None)
        await _reply_safe(message, "Could not open the update wizard — please try again.")


async def _enter_wizard_step(client, message, wiz, key: str, lang: str):
    token = _wizard_token(wiz)
    label, field_name = _WIZARD_FIELDS[key]
    wiz["field"] = field_name
    stored_id = html_escape(str(wiz.get("stored_id")))
    if key == "rarity":
        wiz["step"] = "rarity"
        panel = rich_card(
            "Pick the new rarity",
            wiz["card"] + f"\n\nRarity for <b>#{stored_id}</b>:",
            "⭐",
        )
        keyboard = _rarity_keyboard(token)
        await _edit_hint(wiz, panel, keyboard)
        return
    wiz["step"] = "await_value"
    panel = rich_card(
        f"Update {label.lower()} for #{stored_id}",
        wiz["card"] + "\n\n" + _WIZARD_HINTS[key],
        "✏️",
    )
    await _edit_hint(wiz, panel, _cancel_keyboard(token))
    await _send_value_prompt(client, message, wiz, key)


def _wizard_token(wiz) -> str:
    for token, candidate in _update_wizards.items():
        if candidate is wiz:
            return token
    return ""


async def _edit_hint(wiz, panel, keyboard) -> None:
    hint = wiz.get("hint_message")
    if hint is None:
        return
    try:
        await edit_panel(hint, panel, reply_markup=keyboard)
    except Exception as exc:
        logger.warning("gupdate wizard: could not edit the hint card: %s", exc)


_COMMAND_PREFIXES = ("/",) + tuple(EXTRA_COMMAND_PREFIXES)


def _looks_like_command(text: str) -> bool:
    text = (text or "").lstrip()
    if not text:
        return True
    return any(text.startswith(prefix) for prefix in _COMMAND_PREFIXES)


@app.on_callback_query(filters.regex(r"^gunp:(field|rarity|cancel):([a-f0-9]{10})(?::([A-Za-z0-9]+))?$"))
@require_power("update_character")
async def update_wizard_button(client: Client, callback_query: CallbackQuery):
    try:
        lang = await _safe_lang(callback_query)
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
        callback_chat_id = getattr(getattr(message, "chat", None), "id", None)
        if callback_chat_id != wiz.get("chat_id"):
            await callback_query.answer("This update wizard belongs to another chat.", show_alert=True)
            return
        stored_id = wiz.get("stored_id")
        wiz["hint_message"] = message or wiz.get("hint_message")
        if action == "cancel":
            _update_wizards.pop(token, None)
            await callback_query.answer("Update cancelled.")
            await _edit_hint(
                wiz,
                rich_card("Update cancelled", f"No changes were made to <b>#{html_escape(str(stored_id))}</b>.", "ℹ️"),
                InlineKeyboardMarkup([]),
            )
            return
        if action == "field":
            key = (arg or "").lower()
            if key not in _WIZARD_FIELDS:
                await callback_query.answer("Unknown field.", show_alert=True)
                return
            await _enter_wizard_step(client, message, wiz, key, lang)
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
    except Exception as exc:
        logger.exception("gupdate wizard: button handler failed: %s", exc)
        try:
            await callback_query.answer("Something went wrong — nothing was saved.", show_alert=True)
        except Exception:
            pass


def _is_update_wizard_reply(_filter, _client, message):
    return is_wizard_reply(message, _update_wizards, {"await_value"}, _WIZARD_TTL)


@app.on_message(filters.create(_is_update_wizard_reply) & (filters.text | filters.caption) & ~filters.service)
async def _capture_wizard_value(client, message):
    try:
        user = getattr(message, "from_user", None)
        reply_id = same_chat_reply_id(message)
        if user is None or reply_id is None:
            return
        chat = getattr(message, "chat", None)
        if reply_id is None or chat is None:
            return
        token, wiz = None, None
        for candidate_token, candidate in list(_update_wizards.items()):
            if (candidate.get("step") == "await_value" and candidate.get("prompt_id") == reply_id
                    and candidate.get("user_id") == user.id and candidate.get("chat_id") == getattr(chat, "id", None)
                    and time.monotonic() - candidate.get("created", 0) <= _WIZARD_TTL):
                token, wiz = candidate_token, candidate
                break
        if wiz is None:
            return
        if wiz.get("user_id") != user.id or wiz.get("chat_id") != getattr(chat, "id", None):
            return
        text = (message.text or message.caption or "").strip()
        if not text:
            await _reply_safe(message, "That message has no text — reply to the prompt with the new value.")
            return
        if _looks_like_command(text):
            await _reply_safe(message, "That looks like a command, so it was not used as the value. Reply to the prompt with the new value or tap Cancel on the card.")
            return
        lang = await _safe_lang(message)
        try:
            new_value = _coerce_field_value(wiz["field"], text, lang)
        except ValueError as exc:
            await _reply_safe(message, f"⚠️ {exc} Reply to the prompt with a valid value — nothing was saved.")
            return
        wiz["step"] = "preview"
        await _wizard_preview(client, message, wiz, token, new_value, lang)
    except Exception as exc:
        logger.exception("gupdate wizard: capture failed: %s", exc)
        try:
            await _reply_safe(message, "⚠️ Something went wrong — nothing was changed. Run /gupdate <id> again.")
        except Exception:
            pass


async def _wizard_preview(client, message, wiz, token, new_value, lang, *, from_callback: bool = False):
    stored_id = wiz.get("stored_id")
    field_to_update = wiz.get("field") or "name"
    try:
        character = await _find_character_by_id(stored_id)
        if character:
            caption, total_users, sync_vid = await _build_update_preview(character, field_to_update, new_value, lang)
        else:
            caption, total_users, sync_vid = None, None, False
    except Exception as exc:
        # Re-arm the wizard instead of stranding it; nothing was saved.
        wiz["step"] = "rarity" if field_to_update == "rarity" else "await_value"
        await _reply_safe(message, f"⚠️ Could not build the preview ({exc}). Reply to the prompt with the value again — nothing was saved.")
        return
    if not character:
        _update_wizards.pop(token, None)
        await _edit_hint(
            wiz,
            rich_card("Not found", f"Character <b>#{html_escape(str(stored_id))}</b> disappeared from the catalog.", "⚠️"),
            InlineKeyboardMarkup([]),
        )
        return
    _prune_pending_updates()
    new_token = uuid.uuid4().hex[:10]
    _pending_updates[new_token] = {
        "created": time.monotonic(),
        "user_id": wiz["user_id"],
        "chat_id": wiz.get("chat_id"),
        "wizard_token": token,
        "user_name": wiz.get("user_name") or "Admin",
        "character_pk": character["_id"],
        "stored_id": stored_id,
        "field_to_update": field_to_update,
        "new_value": new_value,
        "old_value": character.get(field_to_update),
        "sync_vid_url": sync_vid,
        "total_users": total_users,
    }
    # Keep the wizard draft alive until the admin confirms, cancels, or edits.
    wiz["step"] = "preview"
    # The hint card's job is done — edit it into a done-line. Never delete anything.
    await _edit_hint(
        wiz,
        rich_card("Got it", "Confirm, change the value, or cancel the update below.", "✅"),
        InlineKeyboardMarkup([]),
    )
    keyboard = _confirm_keyboard(new_token, editable=True)
    image_url = character.get("img_url")
    sent = None
    if image_url and media_kind(str(image_url)) != "video":
        try:
            sent = await reply_photo_panel(message, photo=image_url, caption=caption, reply_markup=keyboard)
        except Exception as exc:
            logger.warning("gupdate wizard: photo preview failed, falling back to panel: %s", exc)
            sent = None
    if sent is None:
        try:
            sent = await reply_panel(message, caption, reply_markup=keyboard)
        except Exception as exc:
            logger.warning("gupdate wizard: rich preview failed, falling back to plain reply: %s", exc)
            sent = None
    if sent is None:
        # Last resort: the shared notice lane with the confirm keyboard attached
        # (it falls back to a native text message when Richgram is down).
        try:
            sent = await reply_notice(
                message,
                tr(html_escape(_plain_preview_text(caption)), lang),
                reply_markup=keyboard,
                title="CHARACTER PREVIEW",
            )
        except Exception as exc:
            logger.warning("gupdate wizard: plain preview also failed: %s", exc)
            sent = None
    if sent is None:
        # Nothing could be shown — drop the dangling confirm and re-arm.
        _pending_updates.pop(new_token, None)
        wiz["step"] = "await_value" if field_to_update != "rarity" else "rarity"
        _update_wizards[token] = wiz
        await _reply_safe(message, "⚠️ Could not post the preview (nothing was saved). Check the bot's logs / database and try again.")
    else:
        wiz["preview_message"] = sent
        wiz["preview_id"] = getattr(sent, "id", None) or getattr(sent, "message_id", None)
        wiz["pending_token"] = new_token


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
        await edit_notice(status_message, tr("Character updated successfully. No collector harems reference it.", lang))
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
            await edit_notice(progress_message, tr(f"Updating: {int(progress)}% completed…", lang))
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
    await edit_panel(status_message, rich_card("CHARACTER UPDATED", body, "✅"), reply_markup=InlineKeyboardMarkup([]))


@app.on_callback_query(filters.regex(r"^gupd_(yes|no|edit)_([a-f0-9]{10})$"))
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
        await callback_query.answer("Only the admin who started this update can use its buttons.", show_alert=True)
        return
    callback_chat_id = getattr(getattr(callback_query.message, "chat", None), "id", None)
    if pending.get("chat_id") is not None and callback_chat_id != pending["chat_id"]:
        await callback_query.answer("This update belongs to another chat.", show_alert=True)
        return

    if action == "edit":
        wizard_token = pending.get("wizard_token")
        wiz = _update_wizards.get(wizard_token)
        if not wizard_token or not wiz or time.monotonic() - wiz["created"] > _WIZARD_TTL:
            await callback_query.answer("This wizard has expired. Run /gupdate again.", show_alert=True)
            return
        field_key = {
            "name": "name",
            "anime": "anime",
            "rarity": "rarity",
            "img_url": "image",
            "vid_url": "video",
        }.get(pending.get("field_to_update"))
        if not field_key:
            await callback_query.answer("This value cannot be edited from the wizard.", show_alert=True)
            return
        _pending_updates.pop(token, None)
        wiz["hint_message"] = callback_query.message
        wiz["prompt_id"] = None
        wiz.pop("pending_token", None)
        await callback_query.answer("Choose a new value")
        await _enter_wizard_step(client, callback_query.message, wiz, field_key, lang)
        return

    if action == "no":
        _pending_updates.pop(token, None)
        wizard_token = pending.get("wizard_token")
        if wizard_token:
            _update_wizards.pop(wizard_token, None)
        await callback_query.answer("Update cancelled.")
        await edit_notice(callback_query.message, tr("The character update was cancelled.", lang), emoji="ℹ️", title="Update cancelled", reply_markup=InlineKeyboardMarkup([]))
        return

    pending = _pending_updates.pop(token, None)
    wizard_token = pending.get("wizard_token")
    if wizard_token:
        _update_wizards.pop(wizard_token, None)
    await callback_query.answer("Applying update…")
    await edit_panel(callback_query.message, rich_card("APPLYING UPDATE", f"⏳ <b>Updating character #{html_escape(str(pending['stored_id']))}…</b>", "⏳"), reply_markup=InlineKeyboardMarkup([]))
    try:
        await _apply_character_update(client, callback_query.message, pending, lang)
    except Exception as exc:
        await edit_notice(callback_query.message, tr(f"Error: {str(exc)}", lang), emoji="❌", title="Update failed")


# /maxupdate is a bulk/destructive action: stage a bounded, actor-and-chat-bound
# confirmation first. No catalog or collector document is written by the command
# handler; writes only happen after the explicit Confirm tap.
_PENDING_MAX_UPDATES: dict[str, dict] = {}
_MAXUPDATE_TTL = 10 * 60


def _prune_pending_max_updates() -> None:
    now = time.monotonic()
    for token, pending in list(_PENDING_MAX_UPDATES.items()):
        if now - pending["created"] > _MAXUPDATE_TTL:
            _PENDING_MAX_UPDATES.pop(token, None)
    if len(_PENDING_MAX_UPDATES) > 4096:
        oldest = sorted(_PENDING_MAX_UPDATES, key=lambda token: _PENDING_MAX_UPDATES[token]["created"])
        for token in oldest[: len(_PENDING_MAX_UPDATES) - 4096]:
            _PENDING_MAX_UPDATES.pop(token, None)


def _maxupdate_session_is_owned(pending: dict, user_id: int, chat_id: int, *, now: float | None = None) -> bool:
    if not pending:
        return False
    now = time.monotonic() if now is None else now
    created = pending.get("created")
    if created is None or now - created > _MAXUPDATE_TTL:
        return False
    return pending.get("user_id") == user_id and pending.get("chat_id") == chat_id


def _maxupdate_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button(
            "Confirm bulk update",
            emoji="CHECK_CIRCLE",
            style="DANGER",
            callback_data=f"maxupd:confirm:{token}",
        ),
        premium_button(
            "Cancel",
            emoji="CLOSE",
            style="PRIMARY",
            callback_data=f"maxupd:cancel:{token}",
        ),
    ]])


def _maxupdate_clip(value, limit: int = 72) -> str:
    text = str(value if value is not None else "—")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _maxupdate_preview(pending: dict) -> str:
    targets = pending.get("targets") or []
    missing = pending.get("missing_ids") or []
    field = pending.get("field_to_update")
    label = FIELD_LABELS.get(field, field or "unknown")
    new_value = html_escape(_maxupdate_clip(pending.get("new_value"), 96))
    requested = pending.get("requested_count", len(targets) + len(missing))
    lines = [
        f"🎴 <b>Unique characters staged:</b> <code>{len(targets):,}</code> · <b>IDs requested:</b> <code>{requested:,}</code>",
        f"🔧 <b>Field:</b> <code>{html_escape(str(label))}</code>",
        f"↦ <b>New value:</b> <code>{new_value}</code>",
        f"⚡ <b>Collectors with a matching harem entry:</b> <code>{pending.get('total_collectors', 0):,}</code>",
    ]
    if pending.get("sync_vid_url"):
        lines.append("🎥 <b>Also sync:</b> <code>video URL</code>")
    lines.extend(("", "<b>Preview (up to 4 characters):</b>"))
    for target in targets[:4]:
        character_id = html_escape(_maxupdate_clip(target.get("stored_id"), 32))
        name = html_escape(_maxupdate_clip(target.get("name") or "Unknown", 36))
        old_value = html_escape(_maxupdate_clip(target.get("old_value"), 52))
        lines.append(f"• <code>#{character_id}</code> {name}: <code>{old_value}</code> → <code>{new_value}</code>")
    if len(targets) > 4:
        lines.append(f"• <i>…and {len(targets) - 4:,} more</i>")
    if missing:
        missing_preview = ", ".join(
            f"<code>#{html_escape(_maxupdate_clip(character_id, 24))}</code>"
            for character_id in missing[:8]
        )
        lines.extend(("", f"⚠️ <b>Not found:</b> <code>{len(missing):,}</code> — {missing_preview}"))
        if len(missing) > 8:
            lines.append(f"<i>…and {len(missing) - 8:,} more missing IDs</i>")
    lines.extend((
        "",
        "<i>Repeated IDs resolving to the same character are applied once.</i>",
        f"<i>No changes have been made. Confirm to apply this update to all {len(targets):,} staged character(s), or cancel.</i>",
    ))
    return rich_card("CONFIRM BULK UPDATE", "\n".join(lines), "📦")


async def _apply_maxupdate(client, status_message, pending: dict, lang: str) -> None:
    """Apply a confirmed staged batch and report partial progress accurately."""
    targets = pending.get("targets") or []
    field_to_update = pending["field_to_update"]
    new_value = pending["new_value"]
    sync_vid = bool(pending.get("sync_vid_url"))
    set_fields = {field_to_update: new_value}
    if sync_vid:
        set_fields["vid_url"] = new_value

    updated_characters = 0
    skipped_characters = 0
    total_users_updated = 0
    error_text = None
    next_progress_update = 10
    total_characters = len(targets)

    for index, target in enumerate(targets, start=1):
        try:
            result = await collection.update_one(
                {"_id": target["character_pk"]},
                {"$set": set_fields},
            )
            matched_count = getattr(result, "matched_count", None)
            found = matched_count != 0
            if matched_count is None and getattr(result, "modified_count", 0) == 0:
                existing = await collection.find_one({"_id": target["character_pk"]}, {"_id": 1})
                found = bool(existing)
            if not found:
                skipped_characters += 1
            else:
                updated_characters += 1
                id_values = _id_candidates(target.get("stored_id"))
                harem_set = {f"characters.$.{field_to_update}": new_value}
                if sync_vid:
                    harem_set["characters.$.vid_url"] = new_value
                users_cursor = user_collection.find({"characters.id": {"$in": id_values}})
                async for user in users_cursor:
                    await user_collection.update_one(
                        {"_id": user["_id"], "characters.id": {"$in": id_values}},
                        {"$set": harem_set},
                    )
                    total_users_updated += 1
        except Exception as exc:
            logger.exception("maxupdate: bulk update interrupted at character %s", target.get("stored_id"))
            error_text = str(exc)
            break

        progress = index / total_characters * 100 if total_characters else 100
        if progress >= next_progress_update and index < total_characters:
            try:
                await edit_notice(status_message, tr(f"Bulk update: {int(progress)}% completed…", lang))
            except Exception as exc:
                logger.warning("maxupdate: could not update progress card: %s", exc)
            next_progress_update = (int(progress // 10) + 1) * 10
            await asyncio.sleep(0.2)

    body = (
        f"🎴 <b>Characters updated:</b> <code>{updated_characters:,}/{total_characters:,}</code>\n"
        + (f"⚠️ <b>Skipped (removed after preview):</b> <code>{skipped_characters:,}</code>\n" if skipped_characters else "")
        + f"⚡ <b>Collector harem sync operations:</b> <code>{total_users_updated:,}</code>\n"
        + f"🔧 <b>Field:</b> <code>{html_escape(FIELD_LABELS.get(field_to_update, field_to_update))}</code>\n"
        + f"↦ <b>New value:</b> <code>{html_escape(_maxupdate_clip(new_value, 96))}</code>"
        + ("\n🎥 <b>Video URL synced too.</b>" if sync_vid else "")
    )
    if error_text is not None:
        body += f"\n\n❌ <b>Stopped after a database error:</b> <code>{html_escape(_maxupdate_clip(error_text, 180))}</code>"
        title = "BULK UPDATE INTERRUPTED"
        emoji = "⚠️"
    else:
        title = "BULK UPDATE COMPLETE"
        emoji = "📦"
    await edit_panel(status_message, rich_card(title, body, emoji), reply_markup=InlineKeyboardMarkup([]))


@app.on_message(filters.command('maxupdate'))
@require_power('update_character')
async def update_multiple(client: Client, message: Message):
    lang = await _safe_lang(message)
    try:
        args = (message.text or "").split()
        if len(args) < 4:
            await reply_notice(message, tr('Usage: /maxupdate id1,id2,id3 <name|anime|rarity|image|video> new_value', lang))
            return
        character_ids = list(dict.fromkeys(cid.strip() for cid in args[1].split(',') if cid.strip()))
        if not character_ids:
            await reply_notice(message, tr("Provide at least one character ID. No changes were made.", lang))
            return
        field_to_update = _FIELD_ALIASES.get(args[2].strip().lower(), args[2].strip().lower())
        new_value = ' '.join(args[3:])
        if field_to_update not in VALID_FIELDS:
            await reply_notice(message, tr(f"Invalid field. Use one of: {', '.join(FIELD_LABELS.values())}", lang))
            return
        try:
            new_value = _coerce_field_value(field_to_update, new_value, lang)
        except ValueError as exc:
            await reply_notice(message, tr(str(exc), lang))
            return

        targets = []
        missing_ids = []
        seen_character_ids = set()
        for character_id in character_ids:
            character = await _find_character_by_id(character_id)
            if not character:
                missing_ids.append(character_id)
                continue
            character_pk = character.get("_id")
            if character_pk in seen_character_ids:
                continue
            seen_character_ids.add(character_pk)
            targets.append({
                "character_pk": character_pk,
                "stored_id": character.get("id"),
                "name": character.get("name") or "Unknown",
                "old_value": character.get(field_to_update),
            })
        if not targets:
            missing_preview = ", ".join(f"#{html_escape(_maxupdate_clip(value, 32))}" for value in missing_ids[:8])
            await reply_notice(
                message,
                tr(f"No matching characters were found ({missing_preview}). No changes were made.", lang),
            )
            return

        sync_vid = field_to_update == "img_url" and media_kind(str(new_value)) == "video"
        harem_ids = list(dict.fromkeys(
            candidate
            for target in targets
            for candidate in _id_candidates(target.get("stored_id"))
        ))
        total_collectors = await user_collection.count_documents({"characters.id": {"$in": harem_ids}})
        pending = {
            "created": time.monotonic(),
            "user_id": int(message.from_user.id),
            "chat_id": int(message.chat.id),
            "targets": targets,
            "requested_count": len(character_ids),
            "missing_ids": missing_ids,
            "field_to_update": field_to_update,
            "new_value": new_value,
            "sync_vid_url": sync_vid,
            "total_collectors": total_collectors,
        }
        _prune_pending_max_updates()
        token = uuid.uuid4().hex[:10]
        card = _maxupdate_preview(pending)
        keyboard = _maxupdate_keyboard(token)
        _PENDING_MAX_UPDATES[token] = pending
        sent = None
        try:
            sent = await reply_panel(message, card, reply_markup=keyboard)
        except Exception as exc:
            logger.warning("maxupdate: rich confirmation preview failed: %s", exc)
        if sent is None:
            try:
                sent = await reply_notice(
                    message,
                    tr(_plain_preview_text(card), lang),
                    reply_markup=keyboard,
                    title="CONFIRM BULK UPDATE",
                )
            except Exception as exc:
                logger.warning("maxupdate: confirmation fallback failed: %s", exc)
        if sent is None:
            _PENDING_MAX_UPDATES.pop(token, None)
            await _reply_safe(message, "Could not show the bulk-update confirmation. Nothing was changed; please try again.")
    except Exception as exc:
        logger.exception("maxupdate: could not prepare bulk update")
        await reply_notice(message, tr(f'Error: {str(exc)}. No changes were made.', lang))


@app.on_callback_query(filters.regex(r"^maxupd:(confirm|cancel):([a-f0-9]{10})$"))
@require_power('update_character')
async def maxupdate_confirm(client: Client, callback_query: CallbackQuery):
    lang = await _safe_lang(callback_query)
    action, token = callback_query.matches[0].group(1, 2)
    pending = _PENDING_MAX_UPDATES.get(token)
    if not pending or time.monotonic() - pending.get("created", 0) > _MAXUPDATE_TTL:
        _PENDING_MAX_UPDATES.pop(token, None)
        await callback_query.answer("This bulk update expired. Run /maxupdate again.", show_alert=True)
        return

    callback_chat_id = getattr(getattr(callback_query.message, "chat", None), "id", None)
    if not _maxupdate_session_is_owned(pending, callback_query.from_user.id, callback_chat_id):
        await callback_query.answer("Only the admin who opened this preview in this chat can use it.", show_alert=True)
        return

    _PENDING_MAX_UPDATES.pop(token, None)
    if action == "cancel":
        await callback_query.answer("Bulk update cancelled.")
        await edit_panel(
            callback_query.message,
            rich_card("BULK UPDATE CANCELLED", "No catalog or collector records were changed.", "ℹ️"),
            reply_markup=InlineKeyboardMarkup([]),
        )
        return

    await callback_query.answer("Applying bulk update…")
    try:
        await edit_panel(
            callback_query.message,
            rich_card("APPLYING BULK UPDATE", f"⏳ Updating <code>{len(pending.get('targets') or []):,}</code> character(s)…", "⏳"),
            reply_markup=InlineKeyboardMarkup([]),
        )
    except Exception as exc:
        logger.warning("maxupdate: could not display applying status: %s", exc)
    try:
        await _apply_maxupdate(client, callback_query.message, pending, lang)
    except Exception as exc:
        logger.exception("maxupdate: confirmed bulk update failed")
        await edit_notice(
            callback_query.message,
            tr(f"Bulk update stopped with an error after confirmation: {exc}. Check the catalog and collectors for partial changes.", lang),
            emoji="❌",
            title="Bulk update interrupted",
        )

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

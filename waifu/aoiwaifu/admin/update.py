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
from aoiwaifu.admin.upload import require_character_image_url
from aoiwaifu.unit.aoi_rarity import rarity_map
from aoiwaifu.unit.media_kind import media_kind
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
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) != 4:
        await reply_notice(
            message,
            tr("Usage: /update <id> <name|anime|rarity|image|video> <new-value>", lang),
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
        keyboard = InlineKeyboardMarkup([[
            premium_button("Confirm update", emoji="CHECK_CIRCLE", style="SUCCESS", callback_data=f"gupd_yes_{token}"),
            premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"gupd_no_{token}"),
        ]])
        image_url = character.get("img_url")
        if image_url and media_kind(str(image_url)) != "video":
            sent = await reply_photo_panel(message, photo=image_url, caption=caption, reply_markup=keyboard)
            if sent:
                return
        await reply_panel(message, caption, reply_markup=keyboard)
    except Exception as exc:
        await reply_notice(message, tr(f"Error: {str(exc)}", lang))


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
        await edit_notice(callback_query.message, tr("The character update was cancelled.", lang), emoji="ℹ️", title="Update cancelled", reply_markup=InlineKeyboardMarkup([]))
        return

    pending = _pending_updates.pop(token, None)
    await callback_query.answer("Applying update…")
    await edit_panel(callback_query.message, rich_card("APPLYING UPDATE", f"⏳ <b>Updating character #{html_escape(str(pending['stored_id']))}…</b>", "⏳"), reply_markup=InlineKeyboardMarkup([]))
    try:
        await _apply_character_update(client, callback_query.message, pending, lang)
    except Exception as exc:
        await edit_notice(callback_query.message, tr(f"Error: {str(exc)}", lang), emoji="❌", title="Update failed")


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

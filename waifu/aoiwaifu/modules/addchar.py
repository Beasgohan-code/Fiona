"""User character submission workflow with a per-request ImgBB/Catbox/Endtrz selection."""

from aoiwaifu.unit.rich_ui import (
    send_media_panel,
    edit_panel,
    premium_button,
    premium_text,
    reply_notice,
    reply_panel,
    rich_card,
)
import asyncio
import html
import os
import time
import uuid
from bson.objectid import ObjectId
from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup

from aoiwaifu import CHARA_CHANNEL_ID, app as ZYRO, collection, db, rarity_map, require_power
from aoiwaifu.admin.upload import (
    _uploaded_character_panel,
    character_channel_target_error,
    edit_channel_card,
    find_available_id,
    format_character_upload_error,
    host_prompt_card,
    upload_failed_card,
    upload_progress_card,
    upload_to_catbox,
    upload_to_endtrz,
    upload_to_imgbb,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.aoi_rarity import rarity_emoji_id
from aoiwaifu.unit.media_kind import media_kind


def addchar_format_card() -> str:
    """Usage card for /addchar — syntax, example, and what happens next."""
    return rich_card(
        "Character submission",
        "Reply to the character media with:\n"
        "<code>/addchar &lt;name&gt; &lt;anime&gt;</code>\n\n"
        "<b>Example</b>\n"
        "<code>/addchar muzan-kibutsuji demon-slayer</code>\n\n"
        "A moderator picks the rarity when the upload is approved — nothing is added yet.",
        "📥",
    )
upload_collection = db.uploads
_pending_addchar_uploads = {}
_addchar_upload_lock = None
_PENDING_ADDCHAR_TTL = 10 * 60


def _get_addchar_upload_lock():
    global _addchar_upload_lock
    if _addchar_upload_lock is None:
        _addchar_upload_lock = asyncio.Lock()
    return _addchar_upload_lock


def _prune_addchar_uploads():
    now = time.monotonic()
    for token, pending in list(_pending_addchar_uploads.items()):
        if now - pending["created"] > _PENDING_ADDCHAR_TTL:
            _pending_addchar_uploads.pop(token, None)


HOST_LABELS = {"imgbb": "ImgBB", "catbox": "Catbox", "endtrz": "Endtrz"}


def _media_type_label_from(source_message) -> str:
    """PHOTO/VIDEO/GIF for the replied media, detected from message attributes."""
    if source_message is None:
        return "PHOTO"
    if getattr(source_message, "animation", None):
        return "GIF"
    if getattr(source_message, "video", None):
        return "VIDEO"
    document = getattr(source_message, "document", None)
    mime = (getattr(document, "mime_type", "") or "").lower() if document else ""
    if mime == "image/gif":
        return "GIF"
    if mime.startswith("video/"):
        return "VIDEO"
    return "PHOTO"


def _addchar_host_keyboard(token):
    return InlineKeyboardMarkup([
        [
            premium_button("ImgBB", emoji="IMAGE_PHOTO", style="PRIMARY", callback_data=f"addcharhost:{token}:imgbb"),
            premium_button("Catbox", emoji="UPLOAD", style="PRIMARY", callback_data=f"addcharhost:{token}:catbox"),
            premium_button("Endtrz", emoji="SHARE", style="PRIMARY", callback_data=f"addcharhost:{token}:endtrz"),
        ],
        [premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"addcharhost:{token}:cancel")],
    ])


@ZYRO.on_message(filters.command(["addchar"]))
async def request_upload(client, message):
    lang = await get_effective_lang(message)
    reply = message.reply_to_message
    if not reply or not (reply.photo or reply.video or reply.animation or reply.document):
        return await reply_notice(message, tr("Please reply to a photo, GIF, or video.", lang))

    if reply.document:
        mime = getattr(reply.document, "mime_type", "") or ""
        if not (mime.startswith("image/") or mime.startswith("video/")):
            return await reply_notice(message, tr("Only image and video files are supported.", lang))

    args = (message.text or "").split()
    if len(args) != 3:
        return await reply_panel(message, addchar_format_card())
    if not CHARA_CHANNEL_ID:
        return await reply_notice(
            message,
            "Character submissions are unavailable until <code>CHARA_CHANNEL_ID</code> or <code>GLOG</code> is configured.",
        )
    target_error = character_channel_target_error(CHARA_CHANNEL_ID)
    if target_error:
        return await reply_notice(message, html.escape(target_error))

    _prune_addchar_uploads()
    token = uuid.uuid4().hex[:10]
    _pending_addchar_uploads[token] = {
        "created": time.monotonic(),
        "user_id": message.from_user.id,
        "user_name": message.from_user.first_name or "Collector",
        "source_message": reply,
        "name": args[1].replace("-", " ").title(),
        "anime": args[2].replace("-", " ").title(),
    }
    prompt = await reply_panel(
        message,
        host_prompt_card(
            args[1].replace("-", " ").title(),
            args[2].replace("-", " ").title(),
            message.from_user.id,
            message.from_user.first_name,
            footer="ImgBB is images-only — videos and GIFs go to Catbox or Endtrz.",
        ),
        reply_markup=_addchar_host_keyboard(token),
    )
    if not prompt:
        _pending_addchar_uploads.pop(token, None)


@ZYRO.on_callback_query(filters.regex(r"^addcharhost:([a-f0-9]{10}):(imgbb|catbox|endtrz|cancel)$"))
async def choose_addchar_host(client, callback_query):
    lang = await get_effective_lang(callback_query)
    token, provider = callback_query.matches[0].group(1, 2)
    pending = _pending_addchar_uploads.get(token)
    if not pending or time.monotonic() - pending["created"] > _PENDING_ADDCHAR_TTL:
        _pending_addchar_uploads.pop(token, None)
        await callback_query.answer("This upload choice expired. Run /addchar again.", show_alert=True)
        return
    if callback_query.from_user.id != pending["user_id"]:
        await callback_query.answer("Only the person who started this submission can choose its host.", show_alert=True)
        return

    if provider == "imgbb":
        src_reply = pending.get("source_message")
        src_video = (
            getattr(src_reply, "video", None)
            or getattr(src_reply, "animation", None)
            or (
                getattr(getattr(src_reply, "document", None), "mime_type", "") or ""
            ).lower().startswith("video/")
        )
        if src_video:
            await callback_query.answer("Videos can only go to Catbox or Endtrz — ImgBB accepts images only.", show_alert=True)
            return

    if provider == "cancel":
        _pending_addchar_uploads.pop(token, None)
        await callback_query.answer("Submission cancelled.")
        await edit_panel(
            callback_query.message,
            rich_card("Submission cancelled", "No media was downloaded or published.", "ℹ️"),
            reply_markup=None,
        )
        return

    lock = _get_addchar_upload_lock()
    if lock.locked():
        await callback_query.answer(
            tr("Another upload is in progress. Please wait until it is completed.", lang),
            show_alert=True,
        )
        return

    async with lock:
        pending = _pending_addchar_uploads.pop(token, None)
        if not pending:
            await callback_query.answer("This upload choice was already used or expired.", show_alert=True)
            return
        await callback_query.answer()
        path = None
        inserted_id = None
        try:
            await edit_panel(
                callback_query.message,
                upload_progress_card(
                    pending["name"],
                    pending["anime"],
                    HOST_LABELS.get(provider, "Catbox"),
                    _media_type_label_from(pending.get("source_message")),
                ),
                reply_markup=None,
            )
            path = await pending["source_message"].download()
            if not path:
                raise RuntimeError("Telegram did not return a local media file.")
            upload_func = {"imgbb": upload_to_imgbb, "catbox": upload_to_catbox, "endtrz": upload_to_endtrz}[provider]
            img_url = await asyncio.to_thread(upload_func, path)
            reply_message = pending.get("source_message")
            doc = getattr(reply_message, "document", None)
            doc_mime = (getattr(doc, "mime_type", "") or "").lower() if doc else ""
            if getattr(reply_message, "animation", None) or doc_mime == "image/gif" or media_kind(img_url) == "gif":
                media_type = "GIF"
            elif getattr(reply_message, "video", None) or doc_mime.startswith("video/") or media_kind(img_url) == "video":
                media_type = "VIDEO"
            else:
                media_type = "PHOTO"
            upload_data = {
                "name": pending["name"],
                "anime": pending["anime"],
                "img_url": img_url,
                "media_type": media_type,
                "image_host": HOST_LABELS.get(provider, "Catbox"),
                "requested_by": {
                    "id": pending["user_id"],
                    "name": pending["user_name"],
                },
            }
            result = await upload_collection.insert_one(upload_data)
            inserted_id = result.inserted_id

            rarity_buttons = []
            rarity_items = list(rarity_map.items())
            for i in range(0, len(rarity_items), 4):
                row = [
                    premium_button(value, emoji=rarity_emoji_id(value), style="PRIMARY", callback_data=f"rarity_{inserted_id}_{key}")
                    for key, value in rarity_items[i : i + 4]
                ]
                rarity_buttons.append(row)
            rarity_buttons.append(
                [premium_button("Cancel request", emoji="CLOSE", style="DANGER", callback_data=f"cancel_{inserted_id}")]
            )
            try:
                await send_media_panel(client,
                    chat_id=CHARA_CHANNEL_ID,
                    photo=img_url,
                    caption=premium_text(tr_panel(
                        rich_card(
                            "Character submission pending",
                            f"<b>Name:</b> {html.escape(pending['name'])}\n"
                            f"<b>Anime:</b> {html.escape(pending['anime'])}\n"
                            f"<b>Image host:</b> {HOST_LABELS.get(provider, 'Catbox')}\n"
                            f"<b>Requested by:</b> <a href='tg://user?id={pending['user_id']}'>"
                            f"{html.escape(pending['user_name'])}</a>\n\n"
                            "Choose a rarity to approve or cancel this request.",
                            "📥",
                        ),
                        lang,
                    )),
                    parse_mode="html",
                    reply_markup=InlineKeyboardMarkup(rarity_buttons),
                )
            except Exception:
                await upload_collection.delete_one({"_id": inserted_id})
                inserted_id = None
                raise

            await edit_panel(
                callback_query.message,
                rich_card(
                    "Submitted for review",
                    f"<b>Name</b> · {html.escape(pending['name'])}\n"
                    f"<b>Anime</b> · {html.escape(pending['anime'])}\n"
                    "A moderator picks the rarity — the character goes live once approved.",
                    "✅",
                ),
                reply_markup=None,
            )
        except Exception as exc:
            await edit_panel(
                callback_query.message,
                upload_failed_card(f"Request upload failed.\n{format_character_upload_error(exc)}"),
                reply_markup=None,
            )
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass


@ZYRO.on_callback_query(filters.regex(r"^rarity_([0-9a-fA-F]+)_(\d+)$"))
@require_power(("add_character", "approve_request"))
async def approve_upload(client, callback_query):
    lang = await get_effective_lang(callback_query)
    upload_id = callback_query.matches[0].group(1)
    rarity_key = int(callback_query.matches[0].group(2))
    upload_data = await upload_collection.find_one({"_id": ObjectId(upload_id)})
    if not upload_data:
        return await callback_query.answer(tr("Request already processed or not found.", lang), show_alert=True)

    rarity_text = rarity_map.get(rarity_key, rarity_map[1])
    available_id = await find_available_id()
    media_type = str(upload_data.get("media_type") or "PHOTO").upper()
    if media_type not in ("PHOTO", "VIDEO", "GIF"):
        media_type = "PHOTO"
    if media_type == "PHOTO":
        kind_from_url = media_kind(str(upload_data.get("img_url") or ""))
        media_type = {"gif": "GIF", "video": "VIDEO"}.get(kind_from_url or "", "PHOTO")
    character = {
        "name": upload_data["name"],
        "anime": upload_data["anime"],
        "rarity": rarity_text,
        "id": available_id,
        "img_url": upload_data["img_url"],
    }
    if media_type != "PHOTO":
        character["vid_url"] = upload_data["img_url"]
    await collection.insert_one(character)
    await upload_collection.delete_one({"_id": ObjectId(upload_id)})
    requested = upload_data.get("requested_by") or {}
    approver = callback_query.from_user
    await edit_channel_card(
        callback_query.message,
        _uploaded_character_panel(
            available_id,
            character["name"],
            character["anime"],
            rarity_text,
            uploader_id=requested.get("id") or approver.id,
            uploader_name=requested.get("name") or "Admin",
            approved_by_id=approver.id,
            approved_by_name=approver.first_name or "Admin",
            media_type=media_type,
        ),
        reply_markup=None,
        media_url=str(upload_data.get("img_url") or ""),
    )
    await callback_query.answer(tr("✅ Character approved and added!", lang))


@ZYRO.on_callback_query(filters.regex(r"^cancel_([0-9a-fA-F]+)$"))
@require_power(("add_character", "approve_request"))
async def cancel_upload(client, callback_query):
    lang = await get_effective_lang(callback_query)
    upload_id = callback_query.matches[0].group(1)
    pending_doc = await upload_collection.find_one({"_id": ObjectId(upload_id)}, {"img_url": 1})
    await upload_collection.delete_one({"_id": ObjectId(upload_id)})
    await edit_channel_card(
        callback_query.message,
        rich_card(
            "Submission cancelled",
            f"No character was added. Cancelled by {html.escape(callback_query.from_user.first_name or 'Admin')}.",
            "❌",
        ),
        reply_markup=None,
        media_url=str((pending_doc or {}).get("img_url") or ""),
    )
    await callback_query.answer(tr("❌ Request cancelled.", lang))

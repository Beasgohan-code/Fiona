"""Admin character upload commands with a per-upload ImgBB/Catbox/Endtrz choice."""

from aoiwaifu.unit.rich_ui import (
    send_media_panel,
    edit_panel,
    edit_media_caption,
    premium_text,
    reply_notice,
    reply_panel,
    rich_card,
    rich_showcase_panel,
    rich_table,
    premium_button,
)
import asyncio
import html
import logging
import os
import re
import requests
import time
import uuid
from urllib.parse import urlparse
from pyrogram import filters
from pyrogram.types import ForceReply, InlineKeyboardMarkup

from aoiwaifu import (
    CHARA_CHANNEL_ID,
    IMGBB_API_KEYS,
    ZYRO,
    collection,
    rarity_map,
    require_power,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.aoi_rarity import rarity_emoji_id, rarity_premium_html
from aoiwaifu.unit.media_kind import media_kind
from AoiMusic.utils.premium_emoji import pe
from fiona_shared.replies import is_wizard_reply, same_chat_reply_id

IMGBB_UPLOAD_URL = "https://api.imgbb.com/1/upload"
logger = logging.getLogger(__name__)


def _media_type_label(source_message=None, url: str = "") -> str:
    """Classify an upload as PHOTO/VIDEO/GIF from the source message, then the URL."""
    reply = source_message
    if reply is not None:
        if getattr(reply, "animation", None):
            return "GIF"
        if getattr(reply, "video", None):
            return "VIDEO"
        document = getattr(reply, "document", None)
        mime = (getattr(document, "mime_type", "") or "").lower() if document else ""
        if mime.startswith("video/"):
            return "VIDEO"
        if mime == "image/gif":
            return "GIF"
        if mime.startswith("image/"):
            return "PHOTO"
    kind = media_kind(url or "")
    return {"photo": "PHOTO", "gif": "GIF", "video": "VIDEO"}.get(kind or "", "PHOTO")


_MEDIA_TYPE_ICONS = {
    "PHOTO": "IMAGE_PHOTO",
    "VIDEO": "VIDEO_ON",
    "GIF": "VIDEO_STREAM",
}


def character_channel_target_error(target) -> str | None:
    """Reject phone numbers and positive user IDs before beginning an upload."""
    if isinstance(target, int) and target >= 0:
        return (
            "CHARA_CHANNEL_ID/GLOG must be a channel or group destination, not a phone/user ID. "
            "Use the numeric chat ID (usually starts with -100) or a public @channel username."
        )
    if isinstance(target, str) and target.startswith("+") and target[1:].isdigit():
        return (
            "CHARA_CHANNEL_ID/GLOG is set to a phone number. Bots cannot resolve phone numbers; "
            "use the channel's numeric chat ID (usually starts with -100) or public @channel username."
        )
    return ""


def format_character_upload_error(error: Exception) -> str:
    """Give actionable setup guidance for bot-incompatible phone chat targets."""
    detail = str(error)
    if "contacts.ResolvePhone" in detail or "BOT_METHOD_INVALID" in detail:
        return (
            "Telegram is treating the configured character destination as a phone number, "
            "which bots cannot resolve. Set CHARA_CHANNEL_ID (or GLOG) to the channel's "
            "numeric chat ID, usually beginning with -100, or its public @channel username; "
            "do not use a phone number. Ensure Nyxa can post in that channel."
        )
    return detail

def _uploaded_character_panel(
    character_id,
    name,
    anime,
    rarity,
    uploader_id,
    uploader_name,
    approved_by_id=None,
    approved_by_name=None,
    media_type: str = "PHOTO",
):
    """Format the shared channel announcement for every accepted upload.

    ``media_type`` is PHOTO/VIDEO/GIF (detected from the source message or the
    hosted URL); videos and GIFs announce themselves correctly. ``approved_by_*``
    add the optional "Approved By" line for the /addchar review flow.
    """
    media_type = str(media_type or "PHOTO").upper()
    if media_type not in _MEDIA_TYPE_ICONS:
        media_type = "PHOTO"
    type_icon = pe(_MEDIA_TYPE_ICONS[media_type])
    lines = [
        f"{pe('GRID')} <b>ID:</b> <code>{html.escape(str(character_id))}</code>",
        f"{pe('ANIME_COOL')} <b>Anime:</b> {html.escape(str(anime))}",
        f"{pe('USER')} <b>Name:</b> {html.escape(str(name))}",
        f"{pe('SPARKLES_AI')} <b>Rarity:</b> {rarity_premium_html(str(rarity))}",
        f"{type_icon} <b>Type:</b> {media_type}",
        f"{pe('CROWN_OWNER')} <b>Uploaded By:</b> <a href=\"tg://user?id={int(uploader_id)}\">{html.escape(str(uploader_name or 'Admin'))}</a>",
    ]
    if approved_by_id is not None:
        lines.append(
            f"{pe('CHECK_CIRCLE')} <b>Approved By:</b> <a href=\"tg://user?id={int(approved_by_id)}\">{html.escape(str(approved_by_name or 'Admin'))}</a>"
        )
    body = "<blockquote>\n" + "\n".join(lines) + "\n</blockquote>"
    return premium_text(rich_showcase_panel("NEW CHARACTER UPLOADED", body, pe("NEW_BADGE")))


def _rarity_index_text() -> str:
    rows = [
        (f"<code>{number:02}</code>", f"<b>{rarity_premium_html(name)}</b>")
        for number, name in rarity_map.items()
    ]
    return rich_table(("#", "Rarity"), rows)


def gupload_format_card() -> str:
    """Rich usage card for the guided flow and its quick-entry shortcut."""
    body = (
        "<blockquote>"
        "Reply to a <b>photo, GIF, or video</b> with <code>/gupload</code>. "
        "The wizard collects a name and anime, lets you tap a rarity, shows a review, "
        "then asks where to host the media."
        "</blockquote>\n\n"
        "<b>⚡ Quick entry</b>\n"
        "<code>/gupload &lt;name&gt; &lt;anime&gt; &lt;rarity number&gt;</code>\n"
        "<code>/gupload muzan-kibutsuji demon-slayer 14</code>\n"
        "<i>Quick entry still requires replying to the source media.</i>\n\n"
        "<b>💎 Rarity numbers</b>\n"
        f"{_rarity_index_text()}\n\n"
        "<i>ImgBB accepts still images; Catbox and Endtrz also support videos and GIFs.</i>"
    )
    return rich_card("Character upload", body, "🎴")


def host_prompt_card(name, anime, user_id, user_name, *, footer: str, rarity=None, media_type=None) -> str:
    """Shared 'choose an upload host' prompt for /gupload and /addchar."""
    details = [
        f"<b>{html.escape(str(name))}</b> · {html.escape(str(anime))}",
    ]
    if rarity:
        details.append(f"💎 <b>Rarity:</b> {html.escape(str(rarity))}")
    if media_type:
        details.append(f"🎞 <b>Media:</b> {html.escape(str(media_type))}")
    details.append(f"From: <a href='tg://user?id={int(user_id)}'>{html.escape(str(user_name or 'Admin'))}</a>")
    return rich_card(
        "Choose an upload host",
        "\n".join(details) + f"\n\n{footer}",
        "📤",
    )


def upload_progress_card(name, anime, provider_name, media_type) -> str:
    return rich_card(
        "Uploading character",
        f"<b>{html.escape(str(name))}</b> · {html.escape(str(anime))}\n"
        f"Host: <b>{html.escape(str(provider_name))}</b> · Type: <b>{html.escape(str(media_type))}</b>\n"
        "<i>Downloading media and posting to the character channel…</i>",
        "⏳",
    )


def character_added_card(character_id, name, anime, rarity, host_label=None, *, channel=None) -> str:
    """Success card shared by /add, /gupload, and the review workflow."""
    lines = [
        f"<b>ID</b> · <code>#{html.escape(str(character_id))}</code>",
        f"<b>Name</b> · <b>{html.escape(str(name))}</b>",
        f"<b>Anime</b> · {html.escape(str(anime))}",
        f"<b>Rarity</b> · {html.escape(str(rarity))}",
    ]
    if host_label:
        lines.append(f"<b>Host</b> · {html.escape(str(host_label))}")
    if channel is not None:
        lines.append(f"<b>Posted in</b> · <code>{html.escape(str(channel))}</code>")
    return rich_card("Character added", "\n".join(lines), "✅")


def upload_failed_card(detail) -> str:
    return rich_card("Upload failed", html.escape(str(detail or "Unknown error.")), "❌")


async def edit_channel_card(message, caption, reply_markup=None, *, media_url=None) -> bool:
    """Edit a channel submission card in place.

    Media messages blank their caption through the rich/text lane, so native
    media always starts with the caption edit (same contract as gift
    deliveries). Posts made through the rich lane (``<img>`` embeds) are not
    native media, so those rebuild the rich content with the same image
    re-attached; the plain panel edit is the last resort.
    """
    is_media = any(
        getattr(message, attr, None) is not None
        for attr in ("video", "photo", "animation", "document")
    )
    if is_media:
        if await edit_media_caption(message, caption, reply_markup=reply_markup):
            return True
        return await edit_panel(message, caption, reply_markup=reply_markup)
    if media_url:
        try:
            from AoiMusic.utils.rich_msg import edit_rich

            chat = getattr(message, "chat", None)
            chat_id = getattr(chat, "id", None)
            if chat_id is not None:
                body = f'<img src="{html.escape(str(media_url), quote=True)}"/>' + premium_text(caption)
                if await edit_rich(chat_id, message.id, body, reply_markup=reply_markup):
                    return True
        except Exception:
            pass
    return await edit_panel(message, caption, reply_markup=reply_markup)


async def find():
    cursor = collection.find().sort("id", 1)
    ids = []
    async for doc in cursor:
        if "id" in doc:
            try:
                ids.append(int(doc["id"]))
            except (TypeError, ValueError):
                continue
    ids.sort()
    for i in range(1, len(ids) + 2):
        if i not in ids:
            return str(i).zfill(2)
    return str(len(ids) + 1).zfill(2)


async def find_available_id():
    return await find()


def upload_to_imgbb(file_path: str) -> str:
    """Upload a local image file to ImgBB using configured API key(s)."""
    if not file_path or not os.path.isfile(file_path):
        raise Exception(f"Invalid file path: {file_path}")

    api_keys = list(IMGBB_API_KEYS) or [
        key.strip()
        for key in os.getenv("IMGBB_API_KEYS", os.getenv("IMGBB_API_KEY", "")).split(",")
        if key.strip()
    ]
    if not api_keys:
        raise Exception(
            "ImgBB API key is not configured. Set IMGBB_API_KEYS or IMGBB_API_KEY in your environment."
        )

    errors = []
    for index, api_key in enumerate(api_keys, start=1):
        try:
            with open(file_path, "rb") as image_file:
                response = requests.post(
                    IMGBB_UPLOAD_URL,
                    data={"key": api_key},
                    files={"image": image_file},
                    timeout=60,
                )
            if response.status_code == 200:
                data = response.json()
                if data.get("success") and data.get("data", {}).get("url"):
                    return data["data"]["url"]
                err_msg = data.get("error", {}).get("message", "Unexpected ImgBB response")
                errors.append(f"key #{index}: {err_msg}")
            else:
                errors.append(f"key #{index}: HTTP {response.status_code} - {response.text[:200]}")
        except Exception as exc:
            errors.append(f"key #{index}: {str(exc)[:200]}")

    raise Exception("ImgBB upload failed: " + " | ".join(errors))


def upload_to_endtrz(file_path: str) -> str:
    """Upload a media file to the Endtrz host; key comes from ENDTRZ_API_KEY."""
    if not file_path or not os.path.isfile(file_path):
        raise Exception(f"Invalid file path: {file_path}")

    api_key = os.getenv("ENDTRZ_API_KEY", "").strip()
    if not api_key or not re.fullmatch(r"[A-Za-z0-9_-]+", api_key):
        raise Exception(
            "Endtrz API key is not configured. Set ENDTRZ_API_KEY in your environment."
        )

    with open(file_path, "rb") as media_file:
        response = requests.post(
            f"https://endtrz.vercel.app/api/{api_key}/upload",
            files={"file": (os.path.basename(file_path), media_file)},
            timeout=90,
        )
    if response.status_code != 200:
        raise Exception(f"Endtrz upload failed: HTTP {response.status_code} - {(response.text or '')[:200]}")

    try:
        data = response.json()
    except ValueError:
        raise Exception("Endtrz returned an unreadable response.")

    file_url = str((data or {}).get("url") or "").strip()
    parsed = urlparse(file_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.hostname != "endtrz.vercel.app"
        or not parsed.path.strip("/")
        or parsed.username
        or parsed.password
    ):
        raise Exception(f"Endtrz returned an unexpected URL: {file_url[:120] or '(empty)'}")
    return file_url


CHARACTER_IMAGE_HOSTS = {"files.catbox.moe", "i.ibb.co", "endtrz.vercel.app"}


def _is_video_reply(reply) -> bool:
    """True when the replied message carries a video/GIF rather than a still image."""
    if not reply:
        return False
    if getattr(reply, "video", None) or getattr(reply, "animation", None):
        return True
    document = getattr(reply, "document", None)
    if document:
        mime = (getattr(document, "mime_type", "") or "").lower()
        return mime.startswith("video/")
    return False


def require_character_image_url(image_url: str) -> str:
    """Accept only direct HTTPS image URLs from the supported Catbox/ImgBB hosts."""
    value = str(image_url or "").strip()
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in CHARACTER_IMAGE_HOSTS
        or not parsed.path.strip("/")
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Use a direct HTTPS image URL from files.catbox.moe, i.ibb.co, or endtrz.vercel.app.")
    return value


def upload_to_catbox(file_path: str) -> str:
    """Upload one image to Catbox and validate its returned public URL."""
    if not file_path or not os.path.isfile(file_path):
        raise Exception(f"Invalid file path: {file_path}")
    if os.path.getsize(file_path) > 200 * 1024 * 1024:
        raise Exception("Catbox supports image uploads up to 200 MB.")

    with open(file_path, "rb") as image_file:
        response = requests.post(
            "https://catbox.moe/user/api.php",
            data={"reqtype": "fileupload"},
            files={"fileToUpload": (os.path.basename(file_path), image_file)},
            timeout=90,
        )
    if response.status_code != 200:
        raise Exception(f"Catbox upload failed: HTTP {response.status_code}")

    image_url = (response.text or "").strip()
    parsed = urlparse(image_url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "files.catbox.moe"
        or not parsed.path.strip("/")
    ):
        raise Exception("Catbox returned an invalid image URL.")
    return image_url


_upload_lock = None
_pending_uploads = {}
_PENDING_UPLOAD_TTL = 10 * 60


def _get_upload_lock() -> asyncio.Lock:
    global _upload_lock
    if _upload_lock is None:
        _upload_lock = asyncio.Lock()
    return _upload_lock


def _is_character_add(_, __, message):
    """Disambiguates the Summon-style character /add from the economy /add.

    The economy /add (<c|b> <amount> [target]) owns the c/b prefix; the
    character form requires exactly <name> <anime> <rarity-id> <url> with a
    numeric rarity and a non-c/b first argument, so the two never both reply.
    """
    command = getattr(message, "command", []) or []
    if len(command) != 5:
        return False
    if str(command[1]).lower() in ("c", "b"):
        return False
    return str(command[3]).isdigit()


@ZYRO.on_message(filters.command(["add"]) & filters.create(_is_character_add))
@require_power("add_character")
async def add_character_command(client, message):
    """Summon-compatible direct URL form: /add name anime rarity-id image-url."""
    lang = await get_effective_lang(message)
    args = (message.text or "").split()
    if len(args) != 5:
        await reply_notice(
            message,
            "Usage: <code>/add &lt;name&gt; &lt;anime&gt; &lt;rarity-id&gt; &lt;Catbox-or-ImgBB-HTTPS-URL&gt;</code>",
        )
        return
    if not CHARA_CHANNEL_ID:
        await reply_notice(message, "Set <code>CHARA_CHANNEL_ID</code> (or <code>GLOG</code>) before adding characters.")
        return
    target_error = character_channel_target_error(CHARA_CHANNEL_ID)
    if target_error:
        await reply_notice(message, html.escape(target_error))
        return

    name = args[1].replace("-", " ").title()
    anime = args[2].replace("-", " ").title()
    try:
        rarity_number = int(args[3])
        rarity = rarity_map[rarity_number]
        image_url = require_character_image_url(args[4])
    except (ValueError, KeyError) as exc:
        await reply_notice(message, f"Invalid rarity or image URL: {html.escape(str(exc))}")
        return

    lock = _get_upload_lock()
    if lock.locked():
        await reply_notice(message, tr("Another upload is in progress. Please wait until it is completed.", lang))
        return
    async with lock:
        available_id = await find_available_id()
        media_type = _media_type_label(None, image_url)
        character = {
            "name": name,
            "anime": anime,
            "rarity": rarity,
            "id": available_id,
            "img_url": image_url,
        }
        if media_type != "PHOTO":
            character["vid_url"] = image_url
        try:
            await send_media_panel(client,
                chat_id=CHARA_CHANNEL_ID,
                photo=image_url,
                caption=_uploaded_character_panel(
                    available_id,
                    name,
                    anime,
                    rarity,
                    message.from_user.id,
                    message.from_user.first_name,
                    media_type=media_type,
                ),
                parse_mode="html",
            )
            await collection.insert_one(character)
            await reply_panel(
                message,
                character_added_card(available_id, name, anime, rarity, channel=CHARA_CHANNEL_ID),
            )
        except Exception as exc:
            await reply_notice(message, f"Character add failed: {html.escape(format_character_upload_error(exc))}")


@ZYRO.on_message(filters.command(["find"]))
@require_power("add_character")
async def find_next_id_cmd(client, message):
    lang = await get_effective_lang(message)
    available_id = await find()
    await reply_panel(
        message,
        rich_card("Next character ID", f"<code>#{html.escape(str(available_id))}</code>", "🔎"),
    )


def _prune_pending_uploads() -> None:
    now = time.monotonic()
    for token, pending in list(_pending_uploads.items()):
        if now - pending["created"] > _PENDING_UPLOAD_TTL:
            _pending_uploads.pop(token, None)
    if len(_pending_uploads) > 4096:
        oldest = sorted(_pending_uploads, key=lambda token: _pending_uploads[token]["created"])
        for token in oldest[: len(_pending_uploads) - 4096]:
            _pending_uploads.pop(token, None)


def _provider_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("ImgBB", emoji="IMAGE_PHOTO", style="PRIMARY", callback_data=f"gupload:{token}:imgbb"),
            premium_button("Catbox", emoji="UPLOAD", style="PRIMARY", callback_data=f"gupload:{token}:catbox"),
            premium_button("Endtrz", emoji="SHARE", style="PRIMARY", callback_data=f"gupload:{token}:endtrz"),
        ],
        [premium_button("Cancel", emoji="CLOSE", style="DANGER", callback_data=f"gupload:{token}:cancel")],
    ])


def _upload_cancel_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        premium_button("Cancel upload", emoji="CLOSE", style="DANGER", callback_data=f"gupload:{token}:cancel"),
    ]])


def _upload_rarity_keyboard(token: str) -> InlineKeyboardMarkup:
    items = list(rarity_map.items())
    rows = []
    for index in range(0, len(items), 3):
        rows.append([
            premium_button(
                f"{number} · {label}",
                emoji=rarity_emoji_id(label),
                style="PRIMARY",
                callback_data=f"gupload:{token}:rarity:{number}",
            )
            for number, label in items[index : index + 3]
        ])
    rows.append([premium_button("Cancel upload", emoji="CLOSE", style="DANGER", callback_data=f"gupload:{token}:cancel")])
    return InlineKeyboardMarkup(rows)


def _upload_review_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("Edit name", emoji="USER", style="PRIMARY", callback_data=f"gupload:{token}:edit_name"),
            premium_button("Edit anime", emoji="ANIME", style="PRIMARY", callback_data=f"gupload:{token}:edit_anime"),
            premium_button("Edit rarity", emoji="STAR", style="PRIMARY", callback_data=f"gupload:{token}:edit_rarity"),
        ],
        [premium_button("Choose host", emoji="UPLOAD", style="SUCCESS", callback_data=f"gupload:{token}:host")],
        [premium_button("Cancel upload", emoji="CLOSE", style="DANGER", callback_data=f"gupload:{token}:cancel")],
    ])


def _upload_session_is_owned(pending: dict, user_id: int, chat_id: int, *, now: float | None = None) -> bool:
    """Bind upload steps to both the initiating admin and the starting chat."""
    if not pending:
        return False
    now = time.monotonic() if now is None else now
    created = pending.get("created")
    return (
        created is not None
        and now - created <= _PENDING_UPLOAD_TTL
        and pending.get("user_id") == user_id
        and pending.get("chat_id") == chat_id
    )


def _upload_text_value(raw: str, field: str) -> str:
    value = " ".join(str(raw or "").split())
    if not value:
        raise ValueError("Please send a non-empty value.")
    if value.startswith("/"):
        raise ValueError("That looks like a command, so it was not used as metadata.")
    if len(value) > 80:
        raise ValueError("Keep the name and anime title to 80 characters or fewer.")
    if "-" in value or "_" in value:
        value = value.replace("-", " ").replace("_", " ").title()
    if field not in {"name", "anime"}:
        raise ValueError("Unknown upload field.")
    return value


def _upload_step_card(pending: dict, step: str) -> str:
    name = html.escape(str(pending.get("name") or "—"))
    anime = html.escape(str(pending.get("anime") or "—"))
    rarity = html.escape(str(pending.get("rarity") or "—"))
    media_type = html.escape(_media_type_label(pending.get("source_message")))
    summary = rich_table(
        ("Field", "Details"),
        [
            ("🎴 Name", f"<b>{name}</b>"),
            ("📺 Anime", anime),
            ("💎 Rarity", rarity),
            ("🎞 Media", media_type),
        ],
    )
    if step == "name":
        return rich_card("Upload wizard · 1/3", summary + "\n\n<b>Step 1</b> · Reply with the character's display name.", "🎴")
    if step == "anime":
        return rich_card("Upload wizard · 2/3", summary + "\n\n<b>Step 2</b> · Reply with the anime or series title.", "📺")
    if step == "rarity":
        return rich_card("Upload wizard · 3/3", summary + "\n\n<b>Step 3</b> · Tap the rarity that belongs to this character.", "💎")
    if step == "review":
        return rich_card("Review character details", summary + "\n\nCheck the details, edit any field, or continue to host selection. Upload starts after you choose a host.", "🔎")
    if step == "host":
        return host_prompt_card(
            pending["name"],
            pending["anime"],
            pending["user_id"],
            pending["user_name"],
            rarity=pending["rarity"],
            media_type=_media_type_label(pending.get("source_message")),
            footer="ImgBB is images-only — videos and GIFs go to Catbox or Endtrz. Choosing a host starts publishing.",
        )
    raise ValueError(f"Unknown upload wizard step: {step}")


async def _send_upload_value_prompt(client, hint_message, pending: dict, field: str) -> None:
    field_label = "character name" if field == "name" else "anime or series title"
    placeholder = "Character name…" if field == "name" else "Anime title…"
    text = (
        f"<b>✏️ Upload wizard · {html.escape(field_label.title())}</b>\n"
        f"Reply to this message with the {field_label}. You can use spaces; up to 80 characters."
    )
    reply_text = getattr(hint_message, "reply_text", None)
    chat_id = pending.get("chat_id") or getattr(getattr(hint_message, "chat", None), "id", None)
    message_id = pending.get("command_message_id")
    if message_id is None:
        message_id = getattr(hint_message, "id", None) or getattr(hint_message, "message_id", None)
    if chat_id is None or message_id is None:
        raise RuntimeError("Could not target the upload wizard prompt.")
    force_reply = ForceReply(selective=True, placeholder=placeholder)
    if pending.get("command_message_id") is not None or not callable(reply_text):
        try:
            sent = await client.send_message(
                chat_id=chat_id,
                text=text,
                reply_to_message_id=message_id,
                reply_markup=force_reply,
                parse_mode="html",
                disable_web_page_preview=True,
            )
        except Exception:
            if not callable(reply_text):
                raise
            sent = await reply_text(
                text,
                reply_markup=force_reply,
                parse_mode="html",
                disable_web_page_preview=True,
            )
    else:
        sent = await reply_text(
            text,
            reply_markup=force_reply,
            parse_mode="html",
            disable_web_page_preview=True,
        )
    pending["prompt_id"] = getattr(sent, "id", None) or getattr(sent, "message_id", None)
    pending["prompt_message"] = sent


async def _show_upload_step(client, pending: dict, token: str, step: str) -> bool:
    """Edit the upload card and prompt for exactly one guided step."""
    hint = pending.get("hint_message")
    if hint is None:
        return False
    pending["step"] = step
    pending["prompt_id"] = None
    if step in {"name", "anime"}:
        markup = _upload_cancel_keyboard(token)
    elif step == "rarity":
        markup = _upload_rarity_keyboard(token)
    elif step == "review":
        markup = _upload_review_keyboard(token)
    elif step == "host":
        markup = _provider_keyboard(token)
    else:
        return False
    try:
        await edit_panel(hint, _upload_step_card(pending, step), reply_markup=markup)
        if step in {"name", "anime"}:
            await _send_upload_value_prompt(client, hint, pending, step)
        return True
    except Exception as exc:
        logger.warning("gupload wizard step %s could not be displayed: %s", step, exc)
        return False


async def _finish_upload(client, status_message, pending, provider: str, lang: str) -> None:
    path = None
    provider_name = {"imgbb": "ImgBB", "catbox": "Catbox", "endtrz": "Endtrz"}.get(provider, "Catbox")
    try:
        await edit_panel(
            status_message,
            upload_progress_card(
                pending["name"],
                pending["anime"],
                provider_name,
                _media_type_label(pending.get("source_message")),
            ),
            reply_markup=None,
        )
        path = await pending["source_message"].download()
        if not path:
            raise RuntimeError("Telegram did not return a local media file.")

        upload_func = {"imgbb": upload_to_imgbb, "catbox": upload_to_catbox, "endtrz": upload_to_endtrz}[provider]
        file_url = await asyncio.to_thread(upload_func, path)
        media_type = _media_type_label(pending.get("source_message"), file_url)
        available_id = await find_available_id()
        character = {
            "name": pending["name"],
            "anime": pending["anime"],
            "rarity": pending["rarity"],
            "id": available_id,
            "img_url": file_url,
        }
        if media_type != "PHOTO":
            # Keep vid_url in sync so video cards/spawns/awards route natively.
            character["vid_url"] = file_url
        await send_media_panel(client,
            chat_id=CHARA_CHANNEL_ID,
            photo=file_url,
            caption=_uploaded_character_panel(
                available_id,
                pending["name"],
                pending["anime"],
                pending["rarity"],
                pending["user_id"],
                pending["user_name"],
                media_type=media_type,
            ),
            parse_mode="html",
        )
        await collection.insert_one(character)
        await edit_panel(
            status_message,
            character_added_card(
                available_id,
                pending["name"],
                pending["anime"],
                pending["rarity"],
                provider_name,
                channel=CHARA_CHANNEL_ID,
            ),
            reply_markup=None,
        )
    except Exception as exc:
        try:
            await edit_panel(
                status_message,
                upload_failed_card(format_character_upload_error(exc)),
                reply_markup=None,
            )
        except Exception:
            pass
    finally:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass


@ZYRO.on_message(filters.command(["gupload", "u", "upload"]))
@require_power("add_character")
async def ul_main(client, message):
    lang = await get_effective_lang(message)
    reply = message.reply_to_message
    if not reply or not (reply.photo or reply.video or reply.animation or reply.document):
        await reply_panel(message, gupload_format_card())
        return

    if reply.document:
        mime = getattr(reply.document, "mime_type", "") or ""
        if not (mime.startswith("image/") or mime.startswith("video/")):
            await reply_notice(message, tr("Only image and video files are supported for character uploads.", lang))
            return

    args = (message.text or "").split()
    if len(args) not in {1, 4}:
        await reply_panel(message, gupload_format_card())
        return

    quick_entry = len(args) == 4
    character_name = ""
    anime = ""
    rarity = None
    if quick_entry:
        try:
            character_name = _upload_text_value(args[1], "name")
            anime = _upload_text_value(args[2], "anime")
            rarity_number = int(args[3])
            rarity = rarity_map[rarity_number]
        except (ValueError, KeyError):
            await reply_panel(message, gupload_format_card())
            return

    if not CHARA_CHANNEL_ID:
        await reply_notice(
            message,
            "Set <code>CHARA_CHANNEL_ID</code> (or <code>GLOG</code>) before uploading characters.",
            emoji="⚠️",
            title="Character channel is not configured",
        )
        return
    target_error = character_channel_target_error(CHARA_CHANNEL_ID)
    if target_error:
        await reply_notice(message, html.escape(target_error), emoji="⚠️", title="Character channel configuration")
        return

    _prune_pending_uploads()
    chat_id = int(message.chat.id)
    user_id = int(message.from_user.id)
    for old_token, old_pending in list(_pending_uploads.items()):
        if old_pending.get("user_id") == user_id and old_pending.get("chat_id") == chat_id:
            _pending_uploads.pop(old_token, None)

    token = uuid.uuid4().hex[:10]
    pending = {
        "created": time.monotonic(),
        "user_id": user_id,
        "user_name": message.from_user.first_name or "Admin",
        "chat_id": chat_id,
        "command_message_id": getattr(message, "id", None) or getattr(message, "message_id", None),
        "source_message": reply,
        "name": character_name,
        "anime": anime,
        "rarity": rarity,
        "mode": "quick" if quick_entry else "wizard",
        "step": None,
        "prompt_id": None,
        "prompt_message": None,
        "hint_message": None,
    }
    _pending_uploads[token] = pending
    first_step = "host" if quick_entry else "name"
    try:
        prompt = await reply_panel(
            message,
            _upload_step_card(pending, first_step),
            reply_markup=_provider_keyboard(token) if quick_entry else _upload_cancel_keyboard(token),
        )
    except Exception as exc:
        logger.warning("gupload wizard: could not open the card: %s", exc)
        prompt = None
    if not prompt:
        _pending_uploads.pop(token, None)
        return

    pending["hint_message"] = prompt
    if not await _show_upload_step(client, pending, token, first_step):
        _pending_uploads.pop(token, None)
        await reply_notice(message, "Could not open the upload wizard. Nothing was downloaded or published; please try again.")


def _is_upload_wizard_reply(_filter, _client, message):
    return is_wizard_reply(message, _pending_uploads, {"name", "anime"}, _PENDING_UPLOAD_TTL)


@ZYRO.on_message(filters.create(_is_upload_wizard_reply) & (filters.text | filters.caption) & ~filters.service)
async def _capture_upload_wizard_value(client, message):
    try:
        user = getattr(message, "from_user", None)
        chat = getattr(message, "chat", None)
        reply_id = same_chat_reply_id(message)
        if user is None or chat is None or reply_id is None:
            return
        _prune_pending_uploads()
        token, pending = None, None
        for candidate_token, candidate in list(_pending_uploads.items()):
            if (candidate.get("step") in {"name", "anime"} and candidate.get("prompt_id") == reply_id
                    and _upload_session_is_owned(candidate, int(user.id), int(chat.id))):
                token, pending = candidate_token, candidate
                break
        if pending is None:
            return
        if not _upload_session_is_owned(pending, int(user.id), int(chat.id)):
            return

        field = pending["step"]
        raw = (getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
        try:
            value = _upload_text_value(raw, field)
        except ValueError as exc:
            await reply_notice(message, f"⚠️ {html.escape(str(exc))} Reply to the prompt with a valid value; nothing was published.")
            return
        pending[field] = value
        pending["prompt_id"] = None
        if pending.pop("editing_review", False):
            next_step = "review"
        else:
            next_step = "anime" if field == "name" else "rarity"
        if not await _show_upload_step(client, pending, token, next_step):
            await reply_notice(message, "Could not continue the upload wizard. Nothing was downloaded or published; run /gupload again.")
    except Exception as exc:
        logger.exception("gupload wizard value capture failed: %s", exc)
        try:
            await reply_notice(message, "⚠️ Something went wrong — nothing was published. Run /gupload again.")
        except Exception:
            pass


@ZYRO.on_callback_query(filters.regex(r"^gupload:([a-f0-9]{10}):(imgbb|catbox|endtrz|cancel|edit_name|edit_anime|edit_rarity|rarity|host)(?::(\d+))?$"))
@require_power("add_character")
async def choose_upload_provider(client, callback_query):
    lang = await get_effective_lang(callback_query)
    token, action, argument = callback_query.matches[0].group(1, 2, 3)
    pending = _pending_uploads.get(token)
    chat_id = getattr(getattr(callback_query.message, "chat", None), "id", None)
    if not pending or time.monotonic() - pending.get("created", 0) > _PENDING_UPLOAD_TTL:
        _pending_uploads.pop(token, None)
        await callback_query.answer("This upload choice expired. Run /gupload again.", show_alert=True)
        return
    if not _upload_session_is_owned(pending, int(callback_query.from_user.id), chat_id):
        await callback_query.answer("Only the admin who started this upload, in its original chat, can use these buttons.", show_alert=True)
        return

    if action == "cancel":
        _pending_uploads.pop(token, None)
        await callback_query.answer("Upload cancelled.")
        await edit_panel(
            callback_query.message,
            rich_card("Upload cancelled", "No media was downloaded or published.", "ℹ️"),
            reply_markup=None,
        )
        return

    if action in {"edit_name", "edit_anime", "edit_rarity"}:
        if pending.get("mode") != "wizard" or pending.get("step") != "review":
            await callback_query.answer("Return to the review step before editing details.", show_alert=True)
            return
        step = {"edit_name": "name", "edit_anime": "anime", "edit_rarity": "rarity"}[action]
        pending["editing_review"] = True
        pending["hint_message"] = callback_query.message
        await callback_query.answer()
        if not await _show_upload_step(client, pending, token, step):
            _pending_uploads.pop(token, None)
            await reply_notice(callback_query.message, "Could not reopen the wizard. Nothing was published.")
        return

    if action == "rarity":
        if pending.get("mode") != "wizard" or pending.get("step") != "rarity":
            await callback_query.answer("That rarity picker is no longer active.", show_alert=True)
            return
        try:
            rarity_number = int(argument or "")
            pending["rarity"] = rarity_map[rarity_number]
        except (TypeError, ValueError, KeyError):
            await callback_query.answer("Unknown rarity. Choose one from the current picker.", show_alert=True)
            return
        pending["hint_message"] = callback_query.message
        await callback_query.answer()
        if not await _show_upload_step(client, pending, token, "review"):
            _pending_uploads.pop(token, None)
            await reply_notice(callback_query.message, "Could not open the review step. Nothing was published.")
        return

    if action == "host":
        if pending.get("mode") != "wizard" or pending.get("step") != "review":
            await callback_query.answer("Review the character details before choosing a host.", show_alert=True)
            return
        pending["hint_message"] = callback_query.message
        await callback_query.answer()
        if not await _show_upload_step(client, pending, token, "host"):
            _pending_uploads.pop(token, None)
            await reply_notice(callback_query.message, "Could not open host selection. Nothing was published.")
        return

    provider = action
    if provider not in {"imgbb", "catbox", "endtrz"} or pending.get("step") != "host":
        await callback_query.answer("Choose an upload host from the current step.", show_alert=True)
        return
    if provider == "imgbb" and _is_video_reply(pending.get("source_message")):
        await callback_query.answer("Videos can only go to Catbox or Endtrz — ImgBB accepts images only.", show_alert=True)
        return

    lock = _get_upload_lock()
    if lock.locked():
        await callback_query.answer(
            tr("Another upload is in progress. Please wait until it is completed.", lang),
            show_alert=True,
        )
        return

    async with lock:
        pending = _pending_uploads.pop(token, None)
        if not pending:
            await callback_query.answer("This upload choice was already used or expired.", show_alert=True)
            return
        await callback_query.answer()
        await _finish_upload(client, callback_query.message, pending, provider, lang)

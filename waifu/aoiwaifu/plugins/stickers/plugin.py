"""Sticker inspection, original-file export and safe static PNG conversion."""
from __future__ import annotations

import asyncio
import html
import logging
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageFont
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from aoiwaifu.unit.rich_ui import reply_panel, rich_card
from fiona_shared.replies import fetch_replied_message

logger = logging.getLogger(__name__)
_MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024
_MAX_IMAGE_SIDE = 512
_MAX_IMAGE_PIXELS = _MAX_IMAGE_SIDE * _MAX_IMAGE_SIDE
_STICKER_SET_NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")


async def _sticker_from_message(client, message: Message):
    direct = getattr(message, "sticker", None)
    if direct is not None:
        return direct
    replied = await fetch_replied_message(client, message)
    return getattr(replied, "sticker", None)


def _sticker_kind(sticker) -> str:
    if getattr(sticker, "is_video", False):
        return "Video sticker"
    if getattr(sticker, "is_animated", False):
        return "Animated sticker"
    sticker_type = getattr(sticker, "type", None)
    sticker_type = getattr(sticker_type, "value", sticker_type)
    if sticker_type and str(sticker_type).casefold() not in {"regular", "sticker"}:
        return f"{str(sticker_type).replace('_', ' ').title()} sticker"
    return "Static sticker"


def _pack_markup(sticker) -> InlineKeyboardMarkup | None:
    name = str(getattr(sticker, "set_name", None) or "")
    if not name or not _STICKER_SET_NAME.fullmatch(name):
        return None
    url = "https://t.me/addstickers/" + quote(name, safe="_")
    return InlineKeyboardMarkup([[InlineKeyboardButton("Open sticker pack", url=url)]])


async def _need_sticker(client, message: Message):
    sticker = await _sticker_from_message(client, message)
    if sticker is None:
        await reply_panel(
            message,
            rich_card("Sticker tools", "Reply to a sticker with <code>/stickerinfo</code>, <code>/stickerid</code>, <code>/getsticker</code>, or <code>/stickerfile</code>.", "🎨"),
        )
    return sticker


@Client.on_message(filters.command(["stickerid"]) & (filters.group | filters.private))
async def sticker_id_command(client, message: Message) -> None:
    """Show the file IDs for a replied-to or directly sent sticker."""
    sticker = await _need_sticker(client, message)
    if sticker is None:
        return
    file_id = html.escape(str(getattr(sticker, "file_id", "") or ""))
    unique_id = html.escape(str(getattr(sticker, "file_unique_id", "") or ""))
    body = f"<b>File ID</b>\n<code>{file_id}</code>\n\n<b>Unique ID</b>\n<code>{unique_id}</code>"
    await reply_panel(message, rich_card("Sticker IDs", body, "🆔"))


@Client.on_message(filters.command(["stickerinfo", "stinfo"]) & (filters.group | filters.private))
async def sticker_info_command(client, message: Message) -> None:
    """Show sticker format, dimensions, emoji, pack and Telegram file IDs."""
    sticker = await _need_sticker(client, message)
    if sticker is None:
        return
    emoji = html.escape(str(getattr(sticker, "emoji", None) or "—"))
    pack = html.escape(str(getattr(sticker, "set_name", None) or "Not in a named pack"))
    kind = html.escape(_sticker_kind(sticker))
    width = int(getattr(sticker, "width", 0) or 0)
    height = int(getattr(sticker, "height", 0) or 0)
    file_id = html.escape(str(getattr(sticker, "file_id", "") or ""))
    unique_id = html.escape(str(getattr(sticker, "file_unique_id", "") or ""))
    body = (
        f"<b>Format</b> · {kind}\n"
        f"<b>Emoji</b> · {emoji}\n"
        f"<b>Dimensions</b> · <code>{width} × {height}</code>\n"
        f"<b>Pack</b> · <code>{pack}</code>\n\n"
        f"<b>File ID</b>\n<code>{file_id}</code>\n\n"
        f"<b>Unique ID</b>\n<code>{unique_id}</code>"
    )
    await reply_panel(
        message,
        rich_card("Sticker information", body, "🎨"),
        reply_markup=_pack_markup(sticker),
    )


@Client.on_message(filters.command(["getsticker"]) & (filters.group | filters.private))
async def get_sticker_command(client, message: Message) -> None:
    """Export a static sticker as a PNG document using a cleaned temporary directory."""
    sticker = await _need_sticker(client, message)
    if sticker is None:
        return
    if getattr(sticker, "is_animated", False) or getattr(sticker, "is_video", False):
        return await reply_panel(
            message,
            rich_card("Sticker export", "PNG export supports static stickers only. Use <code>/stickerfile</code> to save the original animated or video file.", "⚠️"),
        )

    try:
        if int(getattr(sticker, "file_size", 0) or 0) > _MAX_DOWNLOAD_BYTES:
            raise ValueError("Sticker file exceeds the 2 MiB export limit")
        with TemporaryDirectory(prefix="fiona-sticker-") as temp_dir:
            workspace = Path(temp_dir).resolve()
            source_hint = workspace / "source.webp"
            downloaded = await client.download_media(str(sticker.file_id), file_name=str(source_hint))
            if not downloaded:
                raise ValueError("Telegram did not return a local sticker file")
            source = Path(downloaded).resolve(strict=True)
            if workspace not in source.parents or not source.is_file():
                raise ValueError("Sticker download resolved outside its temporary workspace")
            if source.stat().st_size > _MAX_DOWNLOAD_BYTES:
                raise ValueError("Sticker file exceeds the 2 MiB export limit")

            png_path = workspace / "sticker.png"
            with Image.open(source) as image:
                width, height = image.size
                if (
                    width <= 0
                    or height <= 0
                    or width > _MAX_IMAGE_SIDE
                    or height > _MAX_IMAGE_SIDE
                    or width * height > _MAX_IMAGE_PIXELS
                ):
                    raise ValueError("Sticker dimensions exceed Telegram's 512-pixel static sticker limit")
                image.convert("RGBA").save(png_path, format="PNG", optimize=True)

            caption = (
                f"<b>Sticker PNG</b> · {html.escape(str(getattr(sticker, 'emoji', None) or '🎨'))}\n"
                f"<code>{int(width)} × {int(height)}</code>"
            )
            await client.send_document(
                chat_id=message.chat.id,
                document=str(png_path),
                file_name="sticker.png",
                caption=caption,
                parse_mode="html",
                reply_to_message_id=getattr(message, "id", None),
            )
    except Exception as exc:
        logger.warning("Sticker PNG export failed (%s)", type(exc).__name__)
        await reply_panel(
            message,
            rich_card("Sticker export", "I couldn't export that sticker. Try a static sticker and check that the bot can download files.", "⚠️"),
        )


@Client.on_message(filters.command(["stickerfile"]) & (filters.group | filters.private))
async def sticker_file_command(client, message: Message) -> None:
    """Return the original sticker bytes, including TGS and WebM animations."""
    sticker = await _need_sticker(client, message)
    if sticker is None:
        return
    extension = "webm" if getattr(sticker, "is_video", False) else (
        "tgs" if getattr(sticker, "is_animated", False) else "webp"
    )
    try:
        if int(getattr(sticker, "file_size", 0) or 0) > _MAX_DOWNLOAD_BYTES:
            raise ValueError("Sticker file exceeds the 2 MiB export limit")
        with TemporaryDirectory(prefix="fiona-sticker-") as temp_dir:
            workspace = Path(temp_dir).resolve()
            name = f"sticker.{extension}"
            downloaded = await client.download_media(str(sticker.file_id), file_name=str(workspace / name))
            if not downloaded:
                raise ValueError("Telegram did not return a local sticker file")
            source = Path(downloaded).resolve(strict=True)
            if workspace not in source.parents or not source.is_file() or source.stat().st_size > _MAX_DOWNLOAD_BYTES:
                raise ValueError("Invalid sticker download")
            await client.send_document(
                chat_id=message.chat.id, document=str(source), file_name=name,
                caption=f"<b>Original sticker</b> · <code>{extension.upper()}</code>\n<i>Original file, not a conversion.</i>",
                parse_mode="html", reply_to_message_id=getattr(message, "id", None),
            )
    except Exception as exc:
        logger.warning("Sticker original export failed (%s)", type(exc).__name__)
        await reply_panel(message, rich_card("Sticker export", "I couldn't download that sticker. Files must be at most 2 MiB.", "⚠️"))


def _quote_font(size: int):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _quote_lines(draw, text: str, font, width: int) -> list[str]:
    lines = []
    for paragraph in text.splitlines():
        line = ""
        for word in paragraph.split():
            candidate = (line + " " + word).strip()
            if draw.textbbox((0, 0), candidate, font=font)[2] > width and line:
                lines.append(line)
                line = word
            else:
                line = candidate
            while line and draw.textbbox((0, 0), line, font=font)[2] > width:
                cut = len(line)
                while cut > 1 and draw.textbbox((0, 0), line[:cut], font=font)[2] > width:
                    cut -= 1
                lines.append(line[:cut])
                line = line[cut:]
        lines.append(line)
    return lines


def _render_quote(path: Path, text: str, author: str, nested: str = "") -> None:
    image = Image.new("RGBA", (512, 512), (28, 32, 43, 255))
    draw = ImageDraw.Draw(image)
    font = _quote_font(24)
    small = _quote_font(18)
    y = 26
    if nested:
        draw.rounded_rectangle((20, 20, 492, 116), radius=12, fill=(49, 56, 72))
        for line in _quote_lines(draw, nested, small, 440)[:3]:
            draw.text((34, y), line, font=small, fill=(192, 204, 220))
            y += 25
        y = 135
    lines = _quote_lines(draw, text, font, 452)
    max_lines = max(1, (425 - y) // 31)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:40] + "…"
    for line in lines:
        draw.text((30, y), line, font=font, fill="white")
        y += 31
    draw.text((30, 454), "— " + author[:40], font=small, fill=(163, 201, 255))
    image.save(path, format="PNG", optimize=True)


@Client.on_message(filters.command(["q", "qr"]) & (filters.group | filters.private))
async def quote_command(client, message: Message) -> None:
    """Create a text quote sticker, optionally including one replied-to message."""
    replied = await fetch_replied_message(client, message)
    text = getattr(replied, "text", None) or getattr(replied, "caption", None)
    if not text:
        await reply_panel(message, rich_card("Quote", "Reply to a text message or caption with <code>/q</code>.", "💬"))
        return
    if getattr(replied, "has_protected_content", False):
        await reply_panel(message, rich_card("Quote", "Protected messages cannot be quoted.", "🔒"))
        return
    command = getattr(message, "command", []) or []
    wants_nested = command[0].lower() == "qr" or (len(command) > 1 and command[1].lower() == "r")
    nested = ""
    if wants_nested:
        previous = await fetch_replied_message(client, replied)
        if previous and not getattr(previous, "has_protected_content", False):
            nested = str(getattr(previous, "text", None) or getattr(previous, "caption", None) or "")[:180]
    user = getattr(replied, "from_user", None)
    chat = getattr(replied, "sender_chat", None)
    author = str(getattr(user, "first_name", None) or getattr(chat, "title", None) or "Anonymous")
    try:
        with TemporaryDirectory(prefix="fiona-quote-") as directory:
            path = Path(directory) / "quote.png"
            await asyncio.to_thread(_render_quote, path, str(text)[:600], author, nested)
            await client.send_sticker(message.chat.id, str(path), reply_to_message_id=getattr(message, "id", None))
    except Exception as exc:
        logger.warning("Quote creation failed (%s)", type(exc).__name__)
        await reply_panel(message, rich_card("Quote", "I couldn't create that quote sticker. Please try a shorter message.", "⚠️"))


async def shutdown(_client=None) -> None:
    """All sticker files live in TemporaryDirectory contexts and need no cleanup."""

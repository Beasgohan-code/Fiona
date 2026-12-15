"""Shared rich-message and premium-button helpers for Nyxa's bot UI."""

from __future__ import annotations

from types import SimpleNamespace

from pyrogram.enums import ParseMode

from AoiMusic.utils.rich_msg import send_rich

from AoiMusic.utils.premium_emoji import pbtn, pe
from AoiMusic.utils.rich_msg import _extract_inline_keyboard, _rich_html_to_tg_html, edit_rich, premiumize_html, rich_esc

from aoiwaifu.unit.media_kind import media_kind
from aoiwaifu.unit.aoi_rarity import rarity_premium_html

# Nyxa Nova card system — heading + body only, no divider rules.
# Deliberately free of box art and noisy sparkle separator lines
# (modules/admin stay test-clean). Deliberately box-art free everywhere.
_SPARK = "✨"
_FLOWER = "🌸"


def rich_section(title: str, emoji: str = _FLOWER) -> str:
    """Ornate in-card section divider for multi-part panels."""
    return f"<b>{emoji} {rich_esc(title)}</b>"


def sans_bold(text: str) -> str:
    """Map ASCII letters/digits to Unicode Mathematical Sans-Serif Bold glyphs."""
    out = []
    for ch in str(text or ""):
        o = ord(ch)
        if "A" <= ch <= "Z":
            out.append(chr(0x1D5D4 + o - ord("A")))
        elif "a" <= ch <= "z":
            out.append(chr(0x1D5EE + o - ord("a")))
        elif "0" <= ch <= "9":
            out.append(chr(0x1D7EC + o - ord("0")))
        else:
            out.append(ch)
    return "".join(out)


def premium_text(text: str) -> str:
    """Decorate supported emoji in rich HTML while preserving standard fallbacks."""
    try:
        return premiumize_html(str(text or ""))
    except Exception:
        return str(text or "")


def premium_button(text: str, emoji: str = None, **kwargs):
    """Build a native premium-icon button with graceful plain-button fallback.

    Pass emoji=None (or omit it) for a glyph-only button in contexts where the
    unicode label should stand alone."""
    return pbtn(text=text, emoji=emoji, **kwargs)


def rich_heading(title: str, emoji: str = "✨") -> str:
    """Render the canonical card heading.

    Every card across Nyxa — Waifu and Music alike — opens with an ``<h4>``
    line carrying an optional premium icon and an escaped title, so all
    panels share one look. (The plain-text fallback lane rewrites ``<h4>``
    to ``<b>``.)
    """
    icon = f"{emoji} " if emoji else ""
    return f"<h4>{icon}{rich_esc(title)}</h4>"


def rich_quote(text: str) -> str:
    """Render a Telegram blockquote — the same callout Music panels use."""
    return f"<blockquote>{rich_esc(text)}</blockquote>"


def rich_progress_bar(current, maximum, width: int = 12) -> str:
    """Render a compact Unicode progress bar for rich cards."""
    width = max(4, int(width or 12))
    try:
        maximum = int(maximum)
        current = max(0, int(current))
    except (TypeError, ValueError):
        current, maximum = 0, 0
    if maximum <= 0:
        filled = width
    else:
        filled = min(width, max(0, round(current / maximum * width)))
    return _SPARK + "●" * filled + "◦" * (width - filled) + _SPARK  # ✨●●●◦◦✨


def user_mention(user, fallback: str = "User") -> str:
    """Return an HTML-safe tg:// mention link for rich cards and panels."""
    name = rich_esc(getattr(user, "first_name", None) or fallback)
    user_id = getattr(user, "id", None)
    if user_id is None:
        return name
    return f'<a href="tg://user?id={int(user_id)}">{name}</a>'


def rich_table(headers, rows) -> str:
    """Render a real Telegram rich <table> (Bot API 10.3).

    Rich clients get an actual table; the plain-lane fallback rewrites it to
    compact " · "-separated lines through the shared rich->Telegram HTML
    converter, so both lanes stay readable. Cell values may contain trusted
    HTML such as <code> or <b> tags; header cells are plain escaped text.
    """
    header_cells = "".join(f"<th>{rich_esc(str(cell))}</th>" for cell in headers)
    body_rows = []
    for row in rows:
        cells = "".join(f"<td>{cell}</td>" for cell in row)
        body_rows.append(f"<tr>{cells}</tr>")
    return (
        "<table><thead><tr>" + header_cells + "</tr></thead>"
        "<tbody>" + "".join(body_rows) + "</tbody></table>"
    )


def character_info_card(
    name,
    anime,
    rarity,
    character_id,
    *,
    heading: str,
    heading_icon: str = "🎴",
    collector=None,
    extra_lines=(),
    footer: str | None = None,
) -> str:
    """Nyxa's premium Summon-style character card.

    A short bold heading over a blockquote of single-emoji label lines — the
    Summon-bot card, but with guaranteed premium custom emojis, bold name and
    rarity (the two things collectors flex), an accent-dot separator and a
    monospace ID chip.

    ``collector`` may carry ``(user_id, display_name, count)`` to prepend the
    owning-collector line (used by the inline collection results). ``extra_lines``
    are appended inside the blockquote after the ID line; ``footer`` is trusted
    HTML appended after the blockquote. Values are escaped here; there are no
    column headers and no divider rules.
    """
    # Bound every dynamic value before display so the card stays well under
    # Telegram's 1024-char media-caption limit even for pathological inputs.
    name, anime, rarity, character_id = (str(v)[:64] for v in (name, anime, rarity, character_id))
    lines = []
    if collector is not None:
        owner_id, owner_name, count = collector
        owner_name = str(owner_name)[:48]
        lines.append(
            f"{pe('CROWN_OWNER')} <b>Collector</b> · <a href='tg://user?id={int(owner_id)}'>{rich_esc(owner_name)}</a> · <code>×{int(count)}</code>"
        )
    lines.append(f"{pe('USER')} <b>Name</b> · <b>{rich_esc(name)}</b>")
    lines.append(f"{pe('ANIME')} <b>Anime</b> · {rich_esc(anime)}")
    lines.append(f"{pe('SPARKLES_AI')} <b>Rarity</b> · <b>{rarity_premium_html(rarity)}</b>")
    lines.append(f"{pe('GRID')} <b>ID</b> · <code>#{rich_esc(character_id)}</code>")
    lines.extend(extra_lines)
    body = "<blockquote>" + "\n".join(lines) + "</blockquote>"
    if footer:
        body += "\n" + str(footer)
    icon = f"{heading_icon} " if heading_icon else ""
    return f"<h4>{icon}{rich_esc(str(heading))}</h4>\n{body}"


def rich_card(title: str, body: str, emoji: str = "✨") -> str:
    """Render a compact borderless Nyxa panel using Richgram-compatible tags."""
    body = str(body or "").strip()
    if not body:
        return rich_heading(str(title or 'Nyxa'), emoji)
    heading = rich_heading(str(title or "Nyxa"), emoji)
    return "\n".join((heading, body))


def rich_showcase_panel(title: str, body: str, emoji: str = "✨") -> str:
    """Build an emphasized Richgram panel with a structural heading.

    ``body`` is trusted Richgram HTML assembled by the caller. The title is
    escaped so user-provided names cannot inject markup.
    """
    body = str(body or "").strip()
    heading = f"<h4>{emoji} {rich_esc(str(title or 'Nyxa'))}</h4>"
    if not body:
        return heading
    return f"{heading}\n{body}"


def richgram_notice_card(
    text: str,
    emoji: str | None = None,
    title: str = "Nyxa",
) -> str:
    """Render a borderless notice; ``emoji``/``title`` are accepted for compatibility but no longer shown."""
    raw = str(text or "").strip()
    return premium_text(f"<blockquote>{rich_esc(raw)}</blockquote>")


def notice_card(
    text: str,
    emoji: str | None = None,
    title: str = "Nyxa",
) -> str:
    """Turn plain user-facing text into a safe, borderless Richgram notice.

    ``emoji``/``title`` are accepted for backwards compatibility with existing
    call sites but are no longer rendered — the card is just the message.
    """
    raw = str(text or "").strip()
    body = raw  # notice body, escaped for safety
    return premium_text(f"<blockquote>{rich_esc(body)}</blockquote>")


import re as _re

_TAG_RE = _re.compile(r"<[^>]+>")


def _native_caption(text: str) -> str:
    """Caption safe for native Telegram media.

    Rich-only structure (``<h4>``..``<mark>``/``<p>``/``<aside>``) becomes
    standard Telegram HTML, ``<tg-emoji>`` becomes ``<emoji id="…">`` and image
    tags are dropped — native captions can't embed pictures. Plain glyphs in
    the text are still upgraded to premium custom emoji.
    """
    return _rich_html_to_tg_html(str(text or ""))[0]


def _plain_text(text: str) -> str:
    """Last-resort plain text for total send failures."""
    import html as _html

    return _html.unescape(_TAG_RE.sub("", _native_caption(text))).strip()


class _RichMessageRef:
    """Minimal editable reference when Richgram sends but message fetch fails."""

    def __init__(self, chat_id: int, message_id: int):
        self.chat = SimpleNamespace(id=chat_id)
        self.chat_id = chat_id
        self.id = message_id

    async def edit_text(self, text, reply_markup=None, **kwargs):
        return await edit_rich(self.chat_id, self.id, str(text), reply_markup=reply_markup)

    async def edit_caption(self, caption, reply_markup=None, **kwargs):
        return await edit_rich(self.chat_id, self.id, str(caption), reply_markup=reply_markup)

    async def edit_reply_markup(self, reply_markup=None, **kwargs):
        from AoiMusic import app as music_app

        try:
            await music_app.edit_message_reply_markup(
                self.chat_id, self.id, reply_markup=reply_markup
            )
            return True
        except Exception:
            return False


async def _send_rich_reply(message, content: str, reply_markup=None):
    """Send through the shared Richgram client and return an editable message ref."""
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    reply_to = getattr(message, "id", None) or getattr(message, "message_id", None)
    if not chat_id:
        return None
    try:
        message_id = await send_rich(
            chat_id,
            content,
            reply_markup=reply_markup,
            reply_to=reply_to,
        )
        if not message_id:
            return None
        try:
            client = getattr(message, "_client", None)
            if client is None:
                from AoiMusic import app as client
            fetched = await client.get_messages(chat_id, int(message_id))
            if fetched:
                return fetched
        except Exception:
            pass
        return _RichMessageRef(chat_id, int(message_id))
    except Exception:
        return None


async def send_panel(client, *args, **kwargs):
    """Send an outbound text panel through Richgram, with Bot API fallback."""
    if args:
        chat_id = args[0]
        content = args[1] if len(args) > 1 else kwargs.pop("text", "")
    else:
        chat_id = kwargs.pop("chat_id")
        content = kwargs.pop("text", kwargs.pop("content", ""))
    reply_markup = kwargs.pop("reply_markup", None)
    rich_message = None
    try:
        message_id = await send_rich(
            chat_id,
            premium_text(str(content or "")),
            reply_markup=reply_markup,
        )
        if message_id:
            try:
                rich_client = client if hasattr(client, "get_messages") else None
                if rich_client is None:
                    from AoiMusic import app as rich_client
                fetched = await rich_client.get_messages(chat_id, int(message_id))
                if fetched:
                    return fetched
            except Exception:
                pass
            rich_message = _RichMessageRef(chat_id, int(message_id))
    except Exception:
        pass
    if rich_message:
        return rich_message
    kwargs["reply_markup"] = reply_markup
    kwargs.setdefault("parse_mode", ParseMode.HTML)
    kwargs.setdefault("disable_web_page_preview", True)
    tg_text = _rich_html_to_tg_html(premium_text(str(content or "")))[0]
    return await client.send_message(chat_id=chat_id, text=tg_text or " ", **kwargs)


async def send_media_panel(client, *args, **kwargs):
    """Send an image/video-backed Richgram card, retaining media API fallback."""
    chat_id = kwargs.pop("chat_id", args[0] if args else None)
    media = kwargs.pop("photo", args[1] if len(args) > 1 else None)
    if media is None:
        media = kwargs.pop("video", None) or kwargs.pop("animation", None)
    caption = kwargs.pop("caption", "")
    reply_markup = kwargs.pop("reply_markup", None)
    kwargs.pop("parse_mode", None)
    kind = media_kind(media) if media else None
    fallback_caption, fallback_markup = _extract_inline_keyboard(str(caption or ""), reply_markup)
    if media and kind in ("video", "gif"):
        native_caption = _native_caption(premium_text(fallback_caption))
        method_name = "send_animation" if kind == "gif" else "send_video"
        field = "animation" if kind == "gif" else "video"
        try:
            return await getattr(client, method_name)(
                chat_id=chat_id,
                **{field: media},
                caption=native_caption,
                reply_markup=fallback_markup,
                parse_mode=ParseMode.HTML,
                **kwargs,
            )
        except Exception:
            return await client.send_message(
                chat_id=chat_id,
                text=_plain_text(native_caption) or " ",
                reply_markup=fallback_markup,
            )
    # Rich <img> accepts remote URLs, not Telegram file IDs or local files.
    # Preserve options such as spoilers/protection with the native API.
    if isinstance(media, str) and media.lower().startswith(("https://", "http://")) and not kwargs:
        try:
            import html

            body = f'<img src="{html.escape(str(media), quote=True)}"/>' + premium_text(caption)
            message_id = await send_rich(chat_id, body, reply_markup=reply_markup)
            if message_id:
                return _RichMessageRef(chat_id, int(message_id))
        except Exception:
            pass
    kwargs["reply_markup"] = fallback_markup
    kwargs.setdefault("caption", _native_caption(premium_text(fallback_caption)))
    kwargs.setdefault("parse_mode", ParseMode.HTML)
    return await client.send_photo(chat_id=chat_id, photo=media, **kwargs)


async def reply_panel(message, content: str | None = None, reply_markup=None, **kwargs):
    """Send a complete Nyxa panel through Richgram, with safe Bot API fallback."""
    if content is None:
        content = kwargs.pop("text", "")
    rich_message = await _send_rich_reply(
        message,
        premium_text(str(content or "")),
        reply_markup=reply_markup,
    )
    if rich_message:
        return rich_message
    fallback_content, fallback_markup = _extract_inline_keyboard(str(content or ""), reply_markup)
    fallback_kwargs = dict(kwargs)
    fallback_kwargs["reply_markup"] = fallback_markup
    fallback_kwargs.setdefault("parse_mode", ParseMode.HTML)
    fallback_kwargs.setdefault("disable_web_page_preview", True)
    tg_content = _rich_html_to_tg_html(premium_text(fallback_content))[0]
    try:
        return await message.reply_text(tg_content or " ", **fallback_kwargs)
    except Exception as exc:
        reason = str(exc).lower()
        if not any(token in reason for token in ("parse entities", "can't parse", "unsupported start tag", "can't find end tag")):
            raise
        fallback_kwargs.pop("parse_mode", None)
        return await message.reply_text(_plain_text(tg_content) or " ", **fallback_kwargs)


async def reply_media_panel(
    message,
    media_url: str | None = None,
    caption: str = "",
    *,
    reply_markup=None,
    media_type: str | None = None,
    **kwargs,
):
    """Send a photo/GIF/video card; Richgram when possible, native media otherwise.

    ``media_type`` may force ``photo``/``video``/``gif``; when omitted the kind
    is detected from the file extension (AMV Edition characters are videos).
    """
    media_url = media_url or kwargs.pop("video", None) or kwargs.pop("photo", None) or kwargs.pop("animation", None)
    caption = kwargs.pop("caption", caption)
    kwargs.pop("parse_mode", None)
    kind = media_type or (media_kind(media_url) if media_url else None) or "photo"
    fallback_caption, fallback_markup = _extract_inline_keyboard(str(caption or ""), reply_markup)
    native_caption = _native_caption(premium_text(fallback_caption))

    if (kind == "photo" and isinstance(media_url, str)
            and media_url.lower().startswith(("https://", "http://")) and not kwargs):
        import html

        media_tag = f'<img src="{html.escape(str(media_url), quote=True)}"/>'
        rich_message = await _send_rich_reply(
            message,
            media_tag + premium_text(caption),
            reply_markup=reply_markup,
        )
        if rich_message:
            return rich_message
    if media_url and kind in ("video", "gif"):
        method = getattr(message, "reply_animation" if kind == "gif" else "reply_video")
        media_arg = {"animation" if kind == "gif" else "video": media_url}
        fallback_kwargs = dict(kwargs)
        fallback_kwargs.update(
            caption=native_caption,
            reply_markup=fallback_markup,
            parse_mode=ParseMode.HTML,
        )
        try:
            return await method(**media_arg, **fallback_kwargs)
        except Exception:
            # Retry the send with a tag-free caption before giving up on the
            # media: a caption formatting failure must not cost the video.
            plain = _plain_text(native_caption)
            try:
                retry_kwargs = dict(kwargs)
                retry_kwargs.update(
                    caption=plain,
                    reply_markup=fallback_markup,
                    parse_mode=ParseMode.DISABLED,
                )
                return await method(**media_arg, **retry_kwargs)
            except Exception:
                if plain:
                    return await message.reply_text(plain, reply_markup=fallback_markup)
                raise

    # photo or unknown kind: native send_photo with a container-safe caption
    fallback_kwargs = dict(kwargs)
    fallback_kwargs.update(
        caption=native_caption,
        reply_markup=fallback_markup,
        parse_mode=ParseMode.HTML,
    )
    return await message.reply_photo(photo=media_url, **fallback_kwargs)


async def reply_photo_panel(message, *args, **kwargs):
    """Richgram-enabled ``reply_photo`` drop-in for Nyxa message handlers."""
    media_url = args[0] if args else kwargs.pop("photo", None)
    caption = kwargs.pop("caption", "")
    reply_markup = kwargs.pop("reply_markup", None)
    return await reply_media_panel(
        message,
        media_url,
        caption,
        reply_markup=reply_markup,
        media_type=None,
        **kwargs,
    )


async def reply_video_panel(message, *args, **kwargs):
    """Keep video media native while routing its caption through Richgram."""
    media_url = args[0] if args else kwargs.pop("video", None)
    caption = kwargs.pop("caption", "")
    reply_markup = kwargs.pop("reply_markup", None)
    return await reply_media_panel(
        message,
        media_url,
        caption,
        reply_markup=reply_markup,
        media_type="video",
        **kwargs,
    )


async def reply_notice(
    message,
    text=None,
    *,
    emoji: str | None = None,
    title: str = "Nyxa",
    **kwargs,
):
    """Reply with a native Richgram card; retain an editable safe fallback."""
    raw = str(text or "")
    markup = kwargs.get("reply_markup")
    rich_message = await _send_rich_reply(
        message,
        richgram_notice_card(raw, emoji=emoji, title=title),
        reply_markup=markup,
    )
    if rich_message:
        return rich_message

    rich_kwargs = dict(kwargs)
    rich_kwargs.setdefault("disable_web_page_preview", True)
    rich_kwargs["parse_mode"] = kwargs.get("parse_mode") or ParseMode.HTML
    return await message.reply_text(
        notice_card(raw, emoji=emoji, title=title),
        **rich_kwargs,
    )


async def edit_notice(
    message,
    text,
    *,
    emoji: str | None = None,
    title: str = "Nyxa",
    reply_markup=None,
) -> bool:
    """Edit an existing message into the same safe Richgram notice style."""
    return await edit_panel(
        message,
        notice_card(text, emoji=emoji, title=title),
        reply_markup=reply_markup,
    )


async def edit_media_caption(message, caption: str, reply_markup=None) -> bool:
    """Media messages can only have their caption edited.

    Edits with native Telegram HTML via ``edit_caption`` (falling back to
    ``edit_text`` for text messages). The rich-text/``edit_panel`` lane cannot
    touch media and blanked the caption, so media edits must start here.
    """
    native = _native_caption(premium_text(str(caption or "")))
    markup = reply_markup if reply_markup is not None else getattr(message, "reply_markup", None)
    try:
        await message.edit_caption(
            caption=native,
            reply_markup=markup,
            parse_mode=ParseMode.HTML,
        )
        return True
    except Exception:
        try:
            await message.edit_text(
                text=native,
                reply_markup=markup,
                disable_web_page_preview=True,
                parse_mode=ParseMode.HTML,
            )
            return True
        except Exception:
            return False


async def edit_panel(message, text: str, reply_markup=None) -> bool:
    """Edit a Nyxa panel through the shared rich renderer, then fall back safely."""
    html = premium_text(text)
    try:
        if await edit_rich(
            message.chat.id,
            message.id,
            html,
            reply_markup=reply_markup,
        ):
            return True
    except Exception:
        pass

    fallback_html, fallback_markup = _extract_inline_keyboard(html, reply_markup)
    tg_html = _rich_html_to_tg_html(fallback_html)[0]
    try:
        await message.edit_caption(
            caption=tg_html,
            reply_markup=fallback_markup,
            parse_mode=ParseMode.HTML,
        )
        return True
    except Exception:
        try:
            await message.edit_text(
                text=tg_html,
                reply_markup=fallback_markup,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
            return True
        except Exception:
            return False

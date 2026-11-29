import re
import html
import inspect
from functools import wraps
from pyrogram import Client, enums
from pyrogram.types import Message, CallbackQuery, InputMediaPhoto, InputMediaVideo, InputMediaAnimation
from pyrogram.errors import BadRequest
from aoiwaifu.unit.aoi_lang import (
    get_cached_lang_for_chat_or_user,
    get_effective_lang,
    translate_text_phrases,
    translate_reply_markup,
    DEFAULT_LANG,
)

_HTML_TAG_RE = re.compile(r"</?(?:b|strong|i|em|u|s|strike|del|code|pre|blockquote|a|tg-spoiler|tg-emoji)\b[^>]*>", re.IGNORECASE)
_MD_SYNTAX_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")

import logging

logger = logging.getLogger(__name__)

# Tags Telegram's Bot API HTML parser CANNOT handle. Anything in this set
# means the content belongs to the Richgram lane, not the classic lane —
# feeding it to pyrogram.edit_message_* raises a non-entity BadRequest that
# callers historically swallowed, which looked like "the edit never
# happened". Rich content is therefore routed to edit_rich instead of the
# wrapped client call (see _wrap_send_or_edit / _wrap_edit_media).
_RICH_CONTENT_RE = re.compile(
    r"</?(?:h[1-6]|p|br|hr|mark|aside|footer|img|table|thead|tbody|tr|th|td"
    r"|ul|ol|li|sub|sup|details|summary|button|tg-(?!emoji\b)[a-z-]+)\b",
    re.IGNORECASE,
)


def _looks_rich(text) -> bool:
    if not text or not isinstance(text, str):
        return False
    return bool(_RICH_CONTENT_RE.search(text))


def _extract_chat_message_ids(args, kwargs) -> tuple[int | None, int | None]:
    """Resolve (chat_id, message_id) for Client/Message/CallbackQuery edit calls."""
    if args:
        self_obj = args[0]
        if hasattr(self_obj, "chat") and getattr(getattr(self_obj, "chat", None), "id", None) is not None:
            mid = getattr(self_obj, "id", None) or getattr(self_obj, "message_id", None)
            try:
                return int(self_obj.chat.id), int(mid) if mid is not None else None
            except (TypeError, ValueError):
                return None, None
        inner = getattr(self_obj, "message", None)
        if inner is not None:
            mid = getattr(inner, "id", None) or getattr(inner, "message_id", None)
            chat = getattr(inner, "chat", None)
            chat_id = getattr(chat, "id", None) if chat else None
            try:
                return int(chat_id), int(mid) if mid is not None else None
            except (TypeError, ValueError):
                return None, None
    chat_id = kwargs.get("chat_id")
    message_id = kwargs.get("message_id")
    if chat_id is None and len(args) >= 2 and isinstance(args[1], (int, str)):
        chat_id = args[1]
        if message_id is None and len(args) >= 3 and isinstance(args[2], (int, str)):
            message_id = args[2]
    elif message_id is None and len(args) >= 2 and isinstance(args[1], (int, str)):
        message_id = args[1]
    try:
        chat_id = int(chat_id) if chat_id is not None else None
    except (TypeError, ValueError):
        chat_id = None
    try:
        message_id = int(message_id) if message_id is not None else None
    except (TypeError, ValueError):
        message_id = None
    return chat_id, message_id


async def _rich_lane_edit(chat_id, message_id, html, reply_markup=None) -> bool:
    """Edit via the rich/normal-message lane (handles rich & classic targets)."""
    try:
        from AoiMusic.utils.rich_msg import edit_rich
        return await edit_rich(int(chat_id), int(message_id), str(html), reply_markup=reply_markup)
    except Exception as exc:
        logger.warning("rich-lane edit failed for %s/%s: %s", chat_id, message_id, exc)
        return False


async def _repost_rich(chat_id, message_id, html, reply_markup=None, media=None) -> bool:
    """Last resort: post a fresh rich card, then best-effort delete the old one.

    Guarantees the user always ends up seeing an updated card, even when the
    message underneath is a rich message (classic edits can never touch it).
    """
    try:
        from AoiMusic.utils.rich_msg import _client, _rich_html_to_tg_html, delete_msg, send_rich
        import html as _html
        from pyrogram.enums import ParseMode
    except Exception:
        return False
    caption_tg = (_rich_html_to_tg_html(str(html))[0] or "")[:1024]
    url = (media or {}).get("url")
    kind = (media or {}).get("kind")
    try:
        if url and kind in ("video", "gif"):
            try:
                if kind == "video":
                    await _client().send_video(chat_id=chat_id, video=url, caption=caption_tg, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
                else:
                    await _client().send_animation(chat_id=chat_id, animation=url, caption=caption_tg, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
                await delete_msg(chat_id, int(message_id))
                return True
            except Exception as exc:
                logger.warning("rich repost (media) failed: %s", exc)
        body = str(html)
        if url and "<img" not in body.lower():
            body = f'<img src="{_html.escape(str(url), quote=True)}"/>' + body
        mid = await send_rich(int(chat_id), body, reply_markup=reply_markup)
        if not mid:
            return False
        await delete_msg(chat_id, int(message_id))
        return True
    except Exception as exc:
        logger.warning("rich repost failed for %s/%s: %s", chat_id, message_id, exc)
        return False


def normalize_parse_mode(pm, text: str = None):
    """Normalize string or enum parse_mode into Pyrogram enums.ParseMode and auto-detect HTML/Markdown when omitted."""
    if isinstance(pm, enums.ParseMode):
        return pm
    if isinstance(pm, str):
        val = pm.strip().lower()
        if val in ("html", "htm"):
            return enums.ParseMode.HTML
        if val in ("markdown", "md", "markdownv2"):
            return enums.ParseMode.MARKDOWN
        if val in ("disabled", "none", "off"):
            return enums.ParseMode.DISABLED
        if val == "default":
            return enums.ParseMode.DEFAULT
    if pm is None and text and isinstance(text, str):
        if _HTML_TAG_RE.search(text):
            return enums.ParseMode.HTML
        if _MD_SYNTAX_RE.search(text) and "<" not in text and ">" not in text:
            return enums.ParseMode.MARKDOWN
    return enums.ParseMode.DISABLED if pm is None else pm


def strip_formatting_tags(text: str) -> str:
    if not text or not isinstance(text, str):
        return text
    cleaned = _HTML_TAG_RE.sub("", text)
    cleaned = html.unescape(cleaned)
    return cleaned


def _extract_chat_and_user_ids(args, kwargs) -> tuple[int | None, int | None]:
    chat_id = kwargs.get("chat_id")
    user_id = None
    if args:
        self_obj = args[0]
        if hasattr(self_obj, "chat") and getattr(self_obj.chat, "id", None) is not None:
            chat_id = self_obj.chat.id
        if hasattr(self_obj, "from_user") and getattr(self_obj.from_user, "id", None) is not None:
            if not getattr(self_obj.from_user, "is_bot", False):
                user_id = self_obj.from_user.id
        if hasattr(self_obj, "message") and getattr(self_obj, "message", None) is not None:
            m = self_obj.message
            if chat_id is None and hasattr(m, "chat") and getattr(m.chat, "id", None) is not None:
                chat_id = m.chat.id
        if chat_id is None and len(args) >= 2 and isinstance(args[1], (int, str)):
            try:
                chat_id = int(args[1])
            except (ValueError, TypeError):
                pass
    try:
        chat_id = int(chat_id) if chat_id is not None else None
    except (ValueError, TypeError):
        chat_id = None
    try:
        user_id = int(user_id) if user_id is not None else None
    except (ValueError, TypeError):
        user_id = None
    return chat_id, user_id


def _resolve_call_lang(args, kwargs) -> str:
    """Resolve active language synchronously from cache."""
    chat_id, user_id = _extract_chat_and_user_ids(args, kwargs)
    return get_cached_lang_for_chat_or_user(chat_id=chat_id, user_id=user_id)


async def _resolve_call_lang_async(args, kwargs) -> str:
    """Resolve active language asynchronously (cache + MongoDB fallback)."""
    chat_id, user_id = _extract_chat_and_user_ids(args, kwargs)
    cached = get_cached_lang_for_chat_or_user(chat_id=chat_id, user_id=user_id)
    if cached != DEFAULT_LANG:
        return cached
    return await get_effective_lang(chat_id=chat_id, user_id=user_id)


def _wrap_send_or_edit(func, text_Param="text"):
    @wraps(func)
    async def wrapper(*args, **kwargs):
        kwargs.pop("quote", None)

        if any(k in kwargs for k in ("rich_text", "rich_text_parse_mode", "rich_preview", "rich_preview_parse_mode")):
            # Raw rich-lane call (e.g. edit_rich -> Client.edit_message_text rich).
            # Feeds the fork dedicated rich kwargs — never translate and never
            # coerce parse modes; the rich lane owns its own failure handling.
            return await func(*args, **kwargs)

        try:
            sig_params = inspect.signature(func).parameters
            has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
            if not has_var_kw:
                if "disable_web_page_preview" in kwargs and "disable_web_page_preview" not in sig_params:
                    dwp = kwargs.pop("disable_web_page_preview")
                    if "link_preview_options" in sig_params and "link_preview_options" not in kwargs:
                        try:
                            from pyrogram.types import LinkPreviewOptions
                            kwargs["link_preview_options"] = LinkPreviewOptions(is_disabled=bool(dwp))
                        except Exception:
                            pass
                for k in list(kwargs.keys()):
                    if k not in sig_params:
                        kwargs.pop(k, None)
        except Exception:
            kwargs.pop("disable_web_page_preview", None)

        lang = await _resolve_call_lang_async(args, kwargs)

        if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
            translate_reply_markup(kwargs["reply_markup"], lang)

        txt = kwargs.get(text_Param)
        if txt is not None and isinstance(txt, str) and lang != DEFAULT_LANG:
            txt = translate_text_phrases(txt, lang)
            kwargs[text_Param] = txt
        elif txt is None and len(args) >= 2 and text_Param == "text" and isinstance(args[1], str):
            txt = args[1]
            if lang != DEFAULT_LANG:
                txt = translate_text_phrases(txt, lang)
                args = (args[0], txt) + args[2:]
        elif txt is None and len(args) >= 3 and text_Param == "text" and isinstance(args[2], str):
            txt = args[2]
            if lang != DEFAULT_LANG:
                txt = translate_text_phrases(txt, lang)
                args = (args[0], args[1], txt) + args[3:]

        if txt is not None and _looks_rich(txt):
            rich_chat, rich_mid = _extract_chat_message_ids(args, kwargs)
            if rich_chat is not None and rich_mid is not None:
                markup = kwargs.get("reply_markup")
                if await _rich_lane_edit(rich_chat, rich_mid, txt, markup):
                    return True
                if await _repost_rich(rich_chat, rich_mid, txt, markup, media=None):
                    return True
                # Both rich-lane attempts failed — fall through to the classic
                # DISABLED-strip net below as a final fallback.

        positional_parse_mode = False
        try:
            bound = inspect.signature(func).bind_partial(*args, **kwargs)
            positional_parse_mode = (
                "parse_mode" in bound.arguments
                and "parse_mode" not in kwargs
            )
        except (TypeError, ValueError):
            pass

        if ("parse_mode" in kwargs or txt) and not positional_parse_mode:
            kwargs["parse_mode"] = normalize_parse_mode(kwargs.get("parse_mode"), txt)

        try:
            return await func(*args, **kwargs)
        except BadRequest as e:
            err_str = str(e).upper()
            if any(k in err_str for k in ("ENTITY", "PARSE", "TAG", "MARKDOWN", "HTML", "CAN'T FIND END")):
                if positional_parse_mode:
                    args = list(args)
                    try:
                        parse_index = list(inspect.signature(func).parameters).index("parse_mode")
                        args[parse_index] = enums.ParseMode.DISABLED
                        args = tuple(args)
                    except (ValueError, IndexError):
                        pass
                else:
                    kwargs["parse_mode"] = enums.ParseMode.DISABLED
                if text_Param in kwargs and isinstance(kwargs[text_Param], str):
                    kwargs[text_Param] = strip_formatting_tags(kwargs[text_Param])
                return await func(*args, **kwargs)
            raise
    return wrapper


def _wrap_edit_reply_markup(func):
    @wraps(func)
    async def wrapper(*args, **kwargs):
        lang = await _resolve_call_lang_async(args, kwargs)
        if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
            translate_reply_markup(kwargs["reply_markup"], lang)
        elif len(args) >= 2 and getattr(args[-1], "inline_keyboard", None) is not None:
            translate_reply_markup(args[-1], lang)
        return await func(*args, **kwargs)
    return wrapper


def _wrap_edit_media(func):
    @wraps(func)
    async def wrapper(*args, **kwargs):
        lang = await _resolve_call_lang_async(args, kwargs)
        if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
            translate_reply_markup(kwargs["reply_markup"], lang)

        media = kwargs.get("media")
        if media is None and len(args) >= 2:
            media = args[1]
        original_rich_html = None
        if media is not None and hasattr(media, "caption") and getattr(media, "caption", None):
            if lang != DEFAULT_LANG and isinstance(media.caption, str):
                media.caption = translate_text_phrases(media.caption, lang)
            original_rich_html = media.caption
            try:
                from AoiMusic.utils.rich_msg import _rich_html_to_tg_html
                tg_caption = (_rich_html_to_tg_html(str(media.caption))[0] or "")[:1024]
                media.caption = tg_caption or media.caption
                media.parse_mode = enums.ParseMode.HTML
            except Exception:
                pm = getattr(media, "parse_mode", None)
                media.parse_mode = normalize_parse_mode(pm, media.caption)
        try:
            return await func(*args, **kwargs)
        except BadRequest as e:
            err_str = str(e).upper()
            if media is not None and any(k in err_str for k in ("ENTITY", "PARSE", "TAG", "MARKDOWN", "HTML", "CAN'T FIND END")):
                media.parse_mode = enums.ParseMode.DISABLED
                if getattr(media, "caption", None):
                    media.caption = strip_formatting_tags(media.caption)
                try:
                    return await func(*args, **kwargs)
                except Exception as exc:
                    logger.warning("media edit strip-retry failed: %s", exc)
        except Exception as exc:
            logger.warning("media edit failed (%s: %s)", type(exc).__name__, exc)

        # Total failure (rich message under the handle, unreachable media URL,
        # or repeated entity rejection): edit the caption through the rich
        # lane; failing that, repost a fresh card so the update still lands.
        rich_chat, rich_mid = _extract_chat_message_ids(args, kwargs)
        if rich_chat is not None and rich_mid is not None and original_rich_html:
            markup = kwargs.get("reply_markup")
            if await _rich_lane_edit(rich_chat, rich_mid, original_rich_html, markup):
                return True
            url = getattr(media, "media", None)
            try:
                from aoiwaifu.unit.media_kind import media_kind
                kind = media_kind(str(url)) if url else None
            except Exception:
                kind = None
            if await _repost_rich(rich_chat, rich_mid, original_rich_html, markup, media={"url": url, "kind": kind}):
                return True
        return False
    return wrapper


def _wrap_callback_answer(func):
    @wraps(func)
    async def wrapper(*args, **kwargs):
        lang = await _resolve_call_lang_async(args, kwargs)
        if "text" in kwargs and kwargs["text"] is not None:
            val = str(kwargs["text"])
            if lang != DEFAULT_LANG:
                val = translate_text_phrases(val, lang)
            if len(val) > 200:
                val = val[:197] + "..."
            kwargs["text"] = val
        elif len(args) >= 2 and isinstance(args[1], str):
            val = args[1]
            if lang != DEFAULT_LANG:
                val = translate_text_phrases(val, lang)
            if len(val) > 200:
                val = val[:197] + "..."
            args = list(args)
            args[1] = val
            args = tuple(args)
        try:
            return await func(*args, **kwargs)
        except Exception:
            return False
    return wrapper


# Extra prefixes accepted by every command, in addition to "/". The word
# prefix lets users address the bot by name, e.g. "nyxa play believer".
# Mirror of AoiMusic.errors_compat.EXTRA_COMMAND_PREFIXES (kept local so a
# standalone waifu deployment works without the music package).
EXTRA_COMMAND_PREFIXES = (
    ".", "!", "?", ",", ";", "-", "+", "*",
    "nyxa ", "Nyxa ", "NYXA ",
)

_PREFIX_PATCHED = False


def install_command_prefix_patch():
    """Make pyrogram.filters.command also accept EXTRA_COMMAND_PREFIXES.

    Preserves callers that pass None/"" (no-prefix semantics) and unions the
    extras into any explicit list. Idempotent; safe to call after the music
    package installed its own wrapper (union is set-based).
    """
    global _PREFIX_PATCHED
    if _PREFIX_PATCHED:
        return
    _PREFIX_PATCHED = True
    try:
        import pyrogram.filters as _filters
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("command prefix patch not installed: %s", exc)
        return
    _original_command = _filters.command

    def _command(commands, prefixes="/", case_sensitive=False):
        if prefixes == "" or prefixes is None:
            return _original_command(commands, prefixes=prefixes, case_sensitive=case_sensitive)
        if isinstance(prefixes, str):
            base = {prefixes}
        else:
            try:
                base = set(prefixes)
            except TypeError:
                base = {"/"}
        base |= set(EXTRA_COMMAND_PREFIXES)
        return _original_command(commands, prefixes=sorted(base), case_sensitive=case_sensitive)

    _filters.command = _command


_PATCHED = False

def install_parse_mode_guard():
    """Patch Pyrogram Client, Message, and CallbackQuery methods to prevent any parse_mode crashes and apply i18n."""
    global _PATCHED
    if _PATCHED:
        return
    _PATCHED = True

    # Client methods
    Client.send_message = _wrap_send_or_edit(Client.send_message, "text")
    Client.send_photo = _wrap_send_or_edit(Client.send_photo, "caption")
    Client.send_video = _wrap_send_or_edit(Client.send_video, "caption")
    Client.send_animation = _wrap_send_or_edit(Client.send_animation, "caption")
    Client.send_document = _wrap_send_or_edit(Client.send_document, "caption")
    Client.edit_message_text = _wrap_send_or_edit(Client.edit_message_text, "text")
    Client.edit_message_caption = _wrap_send_or_edit(Client.edit_message_caption, "caption")
    Client.edit_message_media = _wrap_edit_media(Client.edit_message_media)
    if hasattr(Client, "edit_message_reply_markup"):
        Client.edit_message_reply_markup = _wrap_edit_reply_markup(Client.edit_message_reply_markup)
    if hasattr(Client, "edit_inline_text"):
        Client.edit_inline_text = _wrap_send_or_edit(Client.edit_inline_text, "text")
    if hasattr(Client, "edit_inline_caption"):
        Client.edit_inline_caption = _wrap_send_or_edit(Client.edit_inline_caption, "caption")

    # Message bound shortcuts
    Message.reply_text = _wrap_send_or_edit(Message.reply_text, "text")
    Message.reply = _wrap_send_or_edit(Message.reply, "text")
    Message.reply_photo = _wrap_send_or_edit(Message.reply_photo, "caption")
    Message.reply_video = _wrap_send_or_edit(Message.reply_video, "caption")
    Message.reply_animation = _wrap_send_or_edit(Message.reply_animation, "caption")
    Message.edit_text = _wrap_send_or_edit(Message.edit_text, "text")
    Message.edit = _wrap_send_or_edit(Message.edit, "text")
    Message.edit_caption = _wrap_send_or_edit(Message.edit_caption, "caption")
    Message.edit_media = _wrap_edit_media(Message.edit_media)
    if hasattr(Message, "edit_reply_markup"):
        Message.edit_reply_markup = _wrap_edit_reply_markup(Message.edit_reply_markup)

    # CallbackQuery shortcuts
    CallbackQuery.edit_message_text = _wrap_send_or_edit(CallbackQuery.edit_message_text, "text")
    CallbackQuery.edit_message_caption = _wrap_send_or_edit(CallbackQuery.edit_message_caption, "caption")
    CallbackQuery.edit_message_media = _wrap_edit_media(CallbackQuery.edit_message_media)
    if hasattr(CallbackQuery, "edit_message_reply_markup"):
        CallbackQuery.edit_message_reply_markup = _wrap_edit_reply_markup(CallbackQuery.edit_message_reply_markup)
    CallbackQuery.answer = _wrap_callback_answer(CallbackQuery.answer)


class SudoUsersHybrid:
    """
    Hybrid proxy that acts as BOTH:
    1) A Motor collection (`await sudo_users.find_one(...)`, `await sudo_users.update_one(...)`, etc.)
    2) A list/set of sudo user IDs (`user_id in sudo_users` or `str(user_id) in sudo_users`)
    This resolves the collision between `sudo_users = SUDO` and `sudo_users = db['sudo_users']`.
    """
    def __init__(self, motor_collection, static_sudo_ids, owner_id=None):
        self._col = motor_collection
        self._ids = set()
        for uid in (static_sudo_ids or []):
            try:
                self._ids.add(int(uid))
                self._ids.add(str(int(uid)))
            except (ValueError, TypeError):
                pass
        if owner_id is not None:
            try:
                self._ids.add(int(owner_id))
                self._ids.add(str(int(owner_id)))
            except (ValueError, TypeError):
                pass

    def __contains__(self, item):
        return item in self._ids

    def __iter__(self):
        return iter(x for x in self._ids if isinstance(x, int))

    def __getattr__(self, name):
        return getattr(self._col, name)

"""Configurable, group-scoped word filter with safe literal matching."""
from __future__ import annotations

import html
import logging
import time
import unicodedata

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.types import Message

from aoiwaifu import OWNER_ID, db
from aoiwaifu.unit.rich_ui import reply_panel, rich_card, rich_table

logger = logging.getLogger(__name__)
_SETTINGS = db["group_word_filters"]
_MAX_TERMS = 100
_MAX_TERM_CHARS = 64
_CACHE: TTLCache[int, dict] = TTLCache(maxsize=5000, ttl=8)
_NOTICE_CACHE: TTLCache[tuple[int, str], bool] = TTLCache(maxsize=5000, ttl=30)


def normalize_text(value: str) -> str:
    """Normalize compatibility forms, zero-width controls, punctuation and spacing."""
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    kept = []
    for char in normalized:
        category = unicodedata.category(char)
        if category == "Cf":
            continue
        if char.isspace() or category[0] in {"L", "M", "N"}:
            kept.append(" " if char.isspace() else char)
        else:
            kept.append(" ")
    return " ".join("".join(kept).split())


def _normalize_term(value: str) -> str:
    return normalize_text(value)[:_MAX_TERM_CHARS]


def _default_settings(chat_id: int) -> dict:
    return {"_id": int(chat_id), "enabled": False, "terms": []}


async def _get_settings(chat_id: int) -> dict:
    chat_id = int(chat_id)
    cached = _CACHE.get(chat_id)
    if cached is not None:
        return {**cached, "terms": list(cached.get("terms") or [])}
    try:
        document = await _SETTINGS.find_one({"_id": chat_id})
        settings = document or _default_settings(chat_id)
        terms = settings.get("terms")
        settings = {
            "_id": chat_id,
            "enabled": bool(settings.get("enabled")),
            "terms": list(terms[:_MAX_TERMS]) if isinstance(terms, list) else [],
        }
    except Exception as exc:
        # A storage outage must not delete messages based on stale configuration.
        logger.warning("Word filter settings unavailable for chat %s (%s)", chat_id, type(exc).__name__)
        settings = _default_settings(chat_id)
    _CACHE[chat_id] = settings
    return {**settings, "terms": list(settings["terms"])}


async def _save_settings(chat_id: int, settings: dict) -> None:
    document = {
        "_id": int(chat_id),
        "enabled": bool(settings.get("enabled")),
        "terms": list(settings.get("terms") or []),
        "updated_at": int(time.time()),
    }
    await _SETTINGS.update_one(
        {"_id": int(chat_id)},
        {"$set": {key: value for key, value in document.items() if key != "_id"}},
        upsert=True,
    )
    _CACHE[int(chat_id)] = document


async def _is_admin(client, message: Message) -> bool:
    user = getattr(message, "from_user", None)
    if user is None:
        return False
    try:
        owner_id = int(OWNER_ID or 0)
    except (TypeError, ValueError):
        owner_id = 0
    if owner_id > 0 and int(user.id) == owner_id:
        return True
    try:
        member = await client.get_chat_member(message.chat.id, user.id)
    except Exception:
        return False
    status = getattr(getattr(member, "status", None), "value", getattr(member, "status", None))
    return str(status).casefold() in {"administrator", "creator", "owner"}


def _match_term(text: str, terms: list[dict]) -> dict | None:
    normalized = normalize_text(text[:4096])
    if not normalized:
        return None
    padded_text = f" {normalized} "
    for term in terms:
        if isinstance(term, str):
            display = term
            needle = _normalize_term(term)
        elif isinstance(term, dict):
            display = str(term.get("display") or term.get("normalized") or "")
            needle = _normalize_term(str(term.get("normalized") or display))
        else:
            continue
        if needle and f" {needle} " in padded_text:
            return {"display": display, "normalized": needle}
    return None


def _usage() -> str:
    return (
        "<code>/wordfilter add &lt;word or phrase&gt;</code> · add a literal rule\n"
        "<code>/wordfilter remove &lt;word or phrase&gt;</code> · remove one\n"
        "<code>/wordfilter list</code> · <code>/wordfilter clear</code>\n"
        "<code>/wordfilter on</code> · <code>/wordfilter off</code> · <code>/wordfilter status</code>\n\n"
        "<i>Rules match normalized literal words or phrases; group admins are exempt.</i>"
    )


async def _wordfilter_reply(message: Message, title: str, body: str, emoji: str = "🧹"):
    return await reply_panel(message, rich_card(title, body, emoji))


@Client.on_message(filters.command("wordfilter") & filters.group)
async def wordfilter_command(client, message: Message) -> None:
    """Configure this group's bounded list of literal moderation terms."""
    if not await _is_admin(client, message):
        return await _wordfilter_reply(message, "Word filter", "Only a group admin can change these settings.", "🔒")

    args = list(getattr(message, "command", None) or [])[1:]
    if not args:
        settings = await _get_settings(message.chat.id)
        return await _wordfilter_reply(
            message,
            "Group word filter",
            f"Status: <code>{'on' if settings['enabled'] else 'off'}</code> · "
            f"rules: <code>{len(settings['terms'])}</code>\n\n{_usage()}",
        )

    action = str(args[0]).casefold()
    settings = await _get_settings(message.chat.id)
    if action == "status":
        return await _wordfilter_reply(
            message,
            "Group word filter",
            f"Status: <code>{'on' if settings['enabled'] else 'off'}</code> · "
            f"rules: <code>{len(settings['terms'])}</code>",
        )
    if action in {"on", "enable"}:
        settings["enabled"] = True
        try:
            await _save_settings(message.chat.id, settings)
        except Exception as exc:
            logger.warning("Word filter enable failed (%s)", type(exc).__name__)
            return await _wordfilter_reply(message, "Word filter", "Couldn't save the group setting. Try again later.", "⚠️")
        return await _wordfilter_reply(message, "Word filter enabled", f"Now checking <code>{len(settings['terms'])}</code> configured rule(s).")
    if action in {"off", "disable"}:
        settings["enabled"] = False
        try:
            await _save_settings(message.chat.id, settings)
        except Exception as exc:
            logger.warning("Word filter disable failed (%s)", type(exc).__name__)
            return await _wordfilter_reply(message, "Word filter", "Couldn't save the group setting. Try again later.", "⚠️")
        return await _wordfilter_reply(message, "Word filter disabled", "Configured rules are retained and can be enabled again.")

    raw_term = " ".join(str(item) for item in args[1:]).strip()
    if action in {"add", "remove", "delete"}:
        normalized = _normalize_term(raw_term)
        if not raw_term or len(raw_term) > _MAX_TERM_CHARS or not normalized or not any(char.isalnum() for char in normalized):
            return await _wordfilter_reply(message, "Word filter", f"Use a word or short phrase (1–{_MAX_TERM_CHARS} characters).\n\n{_usage()}", "ℹ️")
        terms = list(settings["terms"])
        matches = [
            item for item in terms
            if _normalize_term(str(item.get("normalized") or item.get("display") or "") if isinstance(item, dict) else str(item)) == normalized
        ]
        if action == "add":
            if matches:
                return await _wordfilter_reply(message, "Word filter", "That rule already exists.", "ℹ️")
            if len(terms) >= _MAX_TERMS:
                return await _wordfilter_reply(message, "Word filter", f"This group has reached the {_MAX_TERMS}-rule limit.", "⚠️")
            terms.append({"display": raw_term, "normalized": normalized, "added_by": int(message.from_user.id)})
            body = f"Added <code>{html.escape(raw_term)}</code>. The filter is {'on' if settings['enabled'] else 'off'}; use <code>/wordfilter on</code> to activate it."
        else:
            if not matches:
                return await _wordfilter_reply(message, "Word filter", "No matching rule was found.", "ℹ️")
            terms = [
                item for item in terms
                if _normalize_term(str(item.get("normalized") or item.get("display") or "") if isinstance(item, dict) else str(item)) != normalized
            ]
            body = f"Removed <code>{html.escape(raw_term)}</code>."
        settings["terms"] = terms
        try:
            await _save_settings(message.chat.id, settings)
        except Exception as exc:
            logger.warning("Word filter rule change failed (%s)", type(exc).__name__)
            return await _wordfilter_reply(message, "Word filter", "Couldn't save that rule. Please try again.", "⚠️")
        return await _wordfilter_reply(message, "Word filter", body)

    if action == "clear":
        settings["terms"] = []
        try:
            await _save_settings(message.chat.id, settings)
        except Exception as exc:
            logger.warning("Word filter clear failed (%s)", type(exc).__name__)
            return await _wordfilter_reply(message, "Word filter", "Couldn't clear the rules. Please try again.", "⚠️")
        return await _wordfilter_reply(message, "Word filter", "All rules cleared. The enabled setting is unchanged.")

    if action == "list":
        rows = []
        for index, item in enumerate(settings["terms"][:30], 1):
            label = str(item.get("display") or item.get("normalized") or "") if isinstance(item, dict) else str(item)
            rows.append([f"<code>#{index}</code>", f"<code>{html.escape(label)}</code>"])
        if len(settings["terms"]) > 30:
            rows.append(["…", f"<i>{len(settings['terms']) - 30} more rule(s)</i>"])
        body = rich_table(("#", "Literal rule"), rows) if rows else "No rules configured."
        return await _wordfilter_reply(message, "Group word filter", body)

    return await _wordfilter_reply(message, "Word filter", _usage(), "ℹ️")


@Client.on_message(filters.group & (filters.text | filters.caption), group=15)
async def wordfilter_watcher(client, message: Message) -> None:
    """Delete a non-admin message only when an enabled literal rule matches."""
    user = getattr(message, "from_user", None)
    if user is None or getattr(user, "is_bot", False):
        return
    text = str(getattr(message, "text", None) or getattr(message, "caption", None) or "")
    if not text or text.lstrip().startswith("/"):
        return
    settings = await _get_settings(message.chat.id)
    if not settings["enabled"] or not settings["terms"]:
        return
    match = _match_term(text, settings["terms"])
    if match is None or await _is_admin(client, message):
        return
    try:
        await client.delete_messages(message.chat.id, message.id)
    except Exception as exc:
        logger.warning("Word filter could not delete a matching message (%s)", type(exc).__name__)
        notice_key = (int(message.chat.id), "delete-permission")
        if notice_key not in _NOTICE_CACHE:
            _NOTICE_CACHE[notice_key] = True
            try:
                await _wordfilter_reply(
                    message,
                    "Word filter needs permission",
                    "A configured rule matched, but I couldn't delete the message. Give me delete-message permission to enforce this filter.",
                    "⚠️",
                )
            except Exception:
                logger.debug("Word filter permission notice could not be sent", exc_info=True)
        return
    # Avoid sending a notice for every filtered message in a burst.
    notice_key = (int(message.chat.id), "deleted")
    if notice_key not in _NOTICE_CACHE:
        _NOTICE_CACHE[notice_key] = True
        try:
            await _wordfilter_reply(message, "Message filtered", "A group rule matched; the message was removed.")
        except Exception:
            logger.debug("Word filter deletion notice could not be sent", exc_info=True)


async def shutdown(_client=None) -> None:
    """Clear short-lived lookup and notice caches without touching saved rules."""
    _CACHE.clear()
    _NOTICE_CACHE.clear()

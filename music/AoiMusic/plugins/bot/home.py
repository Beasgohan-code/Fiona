"""Navigation callbacks for Nyxa's unified private-chat home."""

from __future__ import annotations

import html
import logging

from pyrogram import filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup

import config
from AoiMusic import app
from strings import get_string
from AoiMusic.utils.database import get_lang
from AoiMusic.utils.inline.start import private_panel
from AoiMusic.utils.rich_msg import edit_rich, rich_heading, rich_img
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.rich_ui import edit_panel, premium_button, premium_text, rich_card, rich_quote

logger = logging.getLogger(__name__)


def _home_markup(owner_id: int | None = None) -> str:
    try:
        language = get_string("en")
    except Exception:
        language = {}
    return private_panel(language, getattr(app, "username", "") or "", owner_id)


async def render_unified_home(message, lang: str | None = None) -> bool:
    """Edit a private message back to the shared Music/Collection home."""
    try:
        music_lang = await get_lang(int(message.chat.id))
        strings = get_string(music_lang)
    except Exception:
        strings = get_string("en")
    owner_id = None
    try:
        owner_ids = getattr(config, "OWNER_ID", ()) or ()
        if isinstance(owner_ids, (int, str)):
            owner_ids = (owner_ids,)
        owner_id = int(next(iter(owner_ids))) if owner_ids else None
    except (TypeError, ValueError):
        owner_id = None
    heading = rich_heading(f"✨ {html.escape(getattr(app, 'name', 'Nyxa'))} · Home", level=3)
    body = heading + rich_quote("Music, character collection, wallet, help, and settings — choose a button to open a feature.")
    if getattr(config, "START_IMG_URL", None):
        body = rich_img(config.START_IMG_URL) + body
    body += private_panel(strings, getattr(app, "username", "") or "", owner_id)
    return await edit_rich(int(message.chat.id), int(message.id), body)


def _page_keyboard(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([list(row) for row in rows])


def _back_row(lang: str) -> list:
    return [premium_button(tr("Nyxa home", lang), emoji="BACK_ARROW", style="PRIMARY", callback_data="nyxa:home:home")]


async def _show_page(query: CallbackQuery, title: str, body: str, rows, lang: str) -> None:
    await edit_panel(
        query.message,
        premium_text(rich_card(title, body, "✨")),
        reply_markup=_page_keyboard(*rows, _back_row(lang)),
    )
    await query.answer()


def _private_owner(query: CallbackQuery) -> bool:
    message = getattr(query, "message", None)
    chat = getattr(message, "chat", None)
    user = getattr(query, "from_user", None)
    return bool(
        chat
        and user
        and str(getattr(chat, "type", "")).lower().endswith("private")
        and int(chat.id) == int(user.id)
    )


@app.on_callback_query(filters.regex(r"^nyxa:home:(home|music|collection|wallet|help|settings|privacy|music_help)$"))
async def unified_home_callback(client, query: CallbackQuery):
    if not _private_owner(query):
        return await query.answer("This private Nyxa menu belongs to its owner.", show_alert=True)
    action = query.matches[0].group(1)
    lang = await get_effective_lang(query, user_id=query.from_user.id)

    if action == "home":
        await render_unified_home(query.message, lang)
        return await query.answer()
    if action == "music":
        return await _show_page(
            query,
            "Music playback",
            "Play audio or video in a group voice chat.\n\n"
            "• <code>/play &lt;query&gt;</code> — search and play\n"
            "• <code>/queue</code> — view the current queue\n"
            "• <code>/resumequeue</code> — restore saved tracks after a restart\n\n"
            "Start a Telegram voice chat first. The bot and assistant must be able to join the group.",
            [[premium_button("Browse music commands", emoji="HELP_SUPPORT", style="PRIMARY", callback_data="nyxa:home:music_help")]],
            lang,
        )
    if action == "collection":
        username = getattr(app, "username", "") or ""
        if username:
            collection_button = premium_button(
                "Open character collection",
                emoji="USERS_GROUP",
                style="SUCCESS",
                url=f"https://t.me/{username}?start=waifu",
            )
        else:
            collection_button = premium_button(
                "Open collection help",
                emoji="USERS_GROUP",
                style="SUCCESS",
                callback_data="open_help",
            )
        return await _show_page(
            query,
            "Character collection",
            "Catch characters, build your collection, trade with another collector, and claim rewards.\n\n"
            "Start with <code>/waifu</code>, <code>/harem</code>, <code>/guess</code>, or <code>/quests</code>.",
            [[collection_button], [premium_button("Collection help", emoji="HELP_SUPPORT", style="PRIMARY", callback_data="open_help")]],
            lang,
        )
    if action == "wallet":
        try:
            from aoiwaifu.modules.balance import _wallet_panel

            card, wallet_keyboard = await _wallet_panel(
                int(query.from_user.id),
                getattr(query.from_user, "first_name", "User"),
                lang,
            )
            rows = [list(row) for row in wallet_keyboard.inline_keyboard]
            rows.append(_back_row(lang))
            await edit_panel(
                query.message,
                premium_text(tr(card, lang)),
                reply_markup=InlineKeyboardMarkup(rows),
            )
            return await query.answer()
        except Exception as exc:
            logger.warning("Wallet home panel unavailable (%s).", type(exc).__name__)
            return await query.answer(tr("Wallet is temporarily unavailable. Try /balance shortly.", lang), show_alert=True)
    if action == "help":
        return await _show_page(
            query,
            "Nyxa help & commands",
            "Choose the part of Nyxa you want help with. Music playback and the character collection have separate command guides.",
            [
                [premium_button("Music & group tools", emoji="PLAY", style="PRIMARY", callback_data="nyxa:home:music_help")],
                [premium_button("Collection & economy", emoji="USERS_GROUP", style="PRIMARY", callback_data="open_help")],
            ],
            lang,
        )
    if action == "music_help":
        try:
            language = await get_lang(int(query.message.chat.id))
            strings = get_string(language)
            from AoiMusic.plugins.bot.help import build_help_view

            await edit_rich(
                int(query.message.chat.id),
                int(query.message.id),
                await build_help_view(0, int(query.message.chat.id), strings, close=True),
            )
            return await query.answer()
        except Exception as exc:
            logger.warning("Music help view unavailable (%s).", type(exc).__name__)
            return await query.answer(tr("Music help is temporarily unavailable.", lang), show_alert=True)
    if action == "settings":
        return await _show_page(
            query,
            "Personal settings",
            "Choose which language Nyxa uses with you. Group administrators can also set each group's languages and feature access with <code>/groupconfig</code>.",
            [
                [premium_button("Music language", emoji="GLOBE_LANG", style="PRIMARY", callback_data="LG")],
                [premium_button("Collection language", emoji="GLOBE_LANG", style="PRIMARY", callback_data="open_dm_lang")],
                [premium_button("Privacy & data controls", emoji="LOCK", style="PRIMARY", callback_data="nyxa:home:privacy")],
            ],
            lang,
        )
    if action == "privacy":
        from AoiMusic.plugins.bot.privacy import render_privacy_controls

        await render_privacy_controls(query.message, int(query.from_user.id), lang)
        return await query.answer()
    return await query.answer("Unknown Nyxa menu action.", show_alert=True)

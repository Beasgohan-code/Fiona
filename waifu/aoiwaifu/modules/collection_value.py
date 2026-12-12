"""Collector-side collection value summary based on Nyxa rarity prices."""

from __future__ import annotations

import html
import logging
from collections import Counter

from pyrogram import enums, filters

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.modules.shop import LEGACY_RARITY_PRICE, RARITY_PRICE
from aoiwaifu.unit.aoi_rarity import rarity_premium_html
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.rich_ui import premium_text, reply_notice, reply_panel, rich_card, rich_table

logger = logging.getLogger(__name__)

_FALLBACK_RARITY_PRICE = 1000
_MAX_BREAKDOWN_ROWS = 6


def _coins(amount) -> str:
    """Format a non-negative coin amount for a compact user-facing card."""
    return f"{max(0, int(amount or 0)):,}"


def _character_id(character: dict) -> str | None:
    """Return a stable ID for duplicate counting, or None for bad records."""
    raw_value = character.get("id")
    if raw_value is None:
        return None
    value = str(raw_value).strip()
    if not value:
        return None
    if value.isdecimal() and len(value) <= 64:
        try:
            return str(int(value))
        except ValueError:
            pass
    return value[:128]


def _rarity_price(rarity: str) -> int:
    """Use the configured rarity reference value, with the established fallback."""
    try:
        name = str(rarity or "")
        return max(0, int(RARITY_PRICE.get(name, LEGACY_RARITY_PRICE.get(name, _FALLBACK_RARITY_PRICE))))
    except (TypeError, ValueError, OverflowError):
        return _FALLBACK_RARITY_PRICE


def _summarize_collection(characters: list) -> dict:
    """Aggregate valid owned cards without treating malformed rows as value."""
    rarity_counts: Counter[str] = Counter()
    rarity_values: Counter[str] = Counter()
    id_counts: Counter[str] = Counter()
    total_value = 0
    unique_value = 0
    highest_card = None
    valid_count = 0

    for character in characters:
        if not isinstance(character, dict):
            continue
        character_id = _character_id(character)
        if character_id is None:
            continue

        rarity = str(character.get("rarity") or "Unknown").strip() or "Unknown"
        price = _rarity_price(rarity)
        valid_count += 1
        rarity_counts[rarity] += 1
        rarity_values[rarity] += price
        total_value += price
        if id_counts[character_id] == 0:
            unique_value += price
        id_counts[character_id] += 1
        if highest_card is None or price > highest_card["price"]:
            highest_card = {
                "id": character_id,
                "name": str(character.get("name") or "Unknown character")[:96],
                "rarity": rarity[:64],
                "price": price,
            }

    return {
        "copies": valid_count,
        "unique": len(id_counts),
        "duplicates": max(0, valid_count - len(id_counts)),
        "ignored": max(0, len(characters) - valid_count),
        "total_value": total_value,
        "unique_value": unique_value,
        "rarity_counts": rarity_counts,
        "rarity_values": rarity_values,
        "highest_card": highest_card,
    }


def _build_collection_value_panel(summary: dict, lang: str) -> str:
    """Render a compact summary and capped rarity table in the shared card UI."""
    stats_table = rich_table(
        ("COLLECTION", "SUMMARY"),
        (
            ("🃏 Copies", f"<b>{summary['copies']:,}</b>"),
            ("✨ Unique cards", f"<b>{summary['unique']:,}</b>"),
            ("♻️ Duplicate copies", f"<b>{summary['duplicates']:,}</b>"),
            ("🪙 Rarity-value estimate", f"<b>{_coins(summary['total_value'])}</b> coins"),
            ("🎴 One-copy estimate", f"<b>{_coins(summary['unique_value'])}</b> coins"),
        ),
    )

    rarity_rows = sorted(
        summary["rarity_counts"],
        key=lambda rarity: (
            -summary["rarity_values"][rarity],
            -summary["rarity_counts"][rarity],
            rarity.casefold(),
        ),
    )
    shown_rarities = rarity_rows[:_MAX_BREAKDOWN_ROWS]
    breakdown = rich_table(
        ("RARITY", "COPIES", "EST. VALUE"),
        (
            (
                rarity_premium_html(rarity[:64]),
                f"<b>{summary['rarity_counts'][rarity]:,}</b>",
                f"<code>{_coins(summary['rarity_values'][rarity])}</code>",
            )
            for rarity in shown_rarities
        ),
    )
    omitted_rarities = len(rarity_rows) - len(shown_rarities)
    extra_rarity_note = (
        f"\n<i>+{omitted_rarities} more rarit{'y' if omitted_rarities == 1 else 'ies'}</i>"
        if omitted_rarities
        else ""
    )

    highest = summary["highest_card"]
    highest_line = ""
    if highest:
        highest_line = (
            "\n\n<b>Highest-value card</b>\n"
            f"{html.escape(highest['name'])} · {rarity_premium_html(highest['rarity'])} · "
            f"<code>#{html.escape(highest['id'])}</code> · "
            f"<b>{_coins(highest['price'])}</b> coins"
        )
    ignored_line = (
        f"\n\n⚠️ Ignored <b>{summary['ignored']:,}</b> malformed record(s)."
        if summary["ignored"]
        else ""
    )
    footnote = (
        "\n\n<i>Estimate uses current rarity values; AMV and Cinematic are spawn-only and not sold in /shop. "
        "This is not a guaranteed sale price.</i>"
    )
    body = (
        f"{stats_table}\n\n<b>RARITY BREAKDOWN</b>\n{breakdown}"
        f"{extra_rarity_note}{highest_line}{ignored_line}{footnote}"
    )
    return premium_text(
        tr_panel(rich_card("Collection value", body, "🧾"), lang)
    )


@app.on_message(filters.command(["collectionvalue", "colvalue", "haremvalue"]))
async def collection_value(client, message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    if await is_user_blocklisted(message.from_user.id):
        return await reply_notice(message, tr("🚫 Your account cannot view collection value.", lang))

    try:
        user = await user_collection.find_one({"id": message.from_user.id})
    except Exception as exc:
        logger.warning("collection value lookup failed (%s)", type(exc).__name__)
        return await reply_notice(
            message,
            tr("I couldn't load your collection value right now. Please try again shortly.", lang),
        )

    if not user:
        return await reply_notice(message, tr("Use /waifu first to create your collector profile.", lang))
    characters = user.get("characters") or []
    if not isinstance(characters, list):
        return await reply_notice(message, tr("⚠️ Your collection data is invalid. Please contact support.", lang))
    if not characters:
        return await reply_notice(message, tr("Your collection is empty. Catch characters before checking its value.", lang))

    summary = _summarize_collection(characters)
    if not summary["copies"]:
        return await reply_notice(
            message,
            tr("⚠️ Your collection contains no valid character entries. Please contact support.", lang),
        )

    return await reply_panel(
        message,
        _build_collection_value_panel(summary, lang),
        parse_mode=enums.ParseMode.HTML,
    )


@app.on_callback_query(filters.regex(r"^collectionvalue:(\d+)$"))
async def collection_value_callback(client, query):
    """Show a private quick estimate from the owner's harem card."""
    lang = await get_effective_lang(query)
    try:
        owner_id = int(str(query.data).split(":", 1)[1])
    except (AttributeError, IndexError, TypeError, ValueError):
        return await query.answer(tr("That collection shortcut is invalid.", lang), show_alert=True)

    user = getattr(query, "from_user", None)
    if user is None or int(user.id) != owner_id:
        return await query.answer(tr("This value shortcut belongs to another collector.", lang), show_alert=True)
    if await is_user_blocklisted(owner_id):
        return await query.answer(tr("🚫 Your account cannot view collection value.", lang), show_alert=True)

    try:
        collector = await user_collection.find_one({"id": owner_id})
    except Exception as exc:
        logger.warning("collection value shortcut lookup failed (%s)", type(exc).__name__)
        return await query.answer(
            tr("I couldn't load your collection value right now. Please try again shortly.", lang),
            show_alert=True,
        )

    characters = (collector or {}).get("characters") or []
    if not isinstance(characters, list):
        return await query.answer(tr("Your collection data is invalid.", lang), show_alert=True)
    summary = _summarize_collection(characters)
    if not summary["copies"]:
        return await query.answer(tr("Your collection has no valid character entries yet.", lang), show_alert=True)

    quick_summary = (
        f"🪙 Rarity-value estimate: {_coins(summary['total_value'])} coins · "
        f"✨ {summary['unique']:,} unique · ♻️ {summary['duplicates']:,} duplicates. "
        "Use /collectionvalue for the full breakdown."
    )
    return await query.answer(tr(quick_summary, lang), show_alert=True)

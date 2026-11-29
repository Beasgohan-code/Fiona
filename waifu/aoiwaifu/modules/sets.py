"""Collection sets — per-anime completion progress and one-time rewards."""

from html import escape

from pyrogram import filters
from pyrogram.types import InlineKeyboardMarkup

from aoiwaifu import app, user_collection
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.anime_sets import (
    SET_COMPLETE_REWARD,
    closest_incomplete,
    completed_titles,
    fetch_catalog_counts,
    owned_anime_ids,
    set_progress,
)
from aoiwaifu.unit.rich_ui import (
    premium_button,
    premium_text,
    reply_notice,
    reply_panel,
    rich_card,
    rich_progress_bar,
)


@app.on_message(filters.command(["sets", "setlist"]))
async def sets_command(client, message):
    """Show per-anime completion progress and earned set badges."""
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    user = await user_collection.find_one(
        {"id": uid}, {"characters": 1, "anime_sets_completed": 1}
    ) or {}
    characters = [c for c in user.get("characters") or [] if isinstance(c, dict)]
    if not characters:
        return await reply_notice(
            message, tr("You have no characters yet. Catch some with /hunt!", lang)
        )

    owned = owned_anime_ids(characters)
    catalog_counts = await fetch_catalog_counts(list(owned))
    rows = set_progress(characters, catalog_counts)
    if not rows:
        return await reply_notice(
            message,
            tr("No sets to track yet — none of your characters match the live catalog.", lang),
        )

    inc = closest_incomplete(rows, 5)
    done = completed_titles(rows)
    rewarded = set(user.get("anime_sets_completed") or [])

    lines = []
    if inc:
        lines.append("<b>CLOSEST TO COMPLETE</b>")
        for row in inc:
            lines.append(
                f"{rich_progress_bar(row['owned'], row['total'], width=8)} "
                f"<b>{escape(row['anime'])}</b> — <code>{row['owned']}/{row['total']}</code>"
            )
    if inc and done:
        lines.append("")
    if done:
        lines.append(f"<b>COMPLETED ({len(done)})</b>")
        preview = ", ".join(
            f"{escape(title)}{' 🏅' if title in rewarded else ''}" for title in done[:8]
        )
        more = f" · +{len(done) - 8} more" if len(done) > 8 else ""
        lines.append(f"✅ {preview}{more}")

    badges = sorted(rewarded)
    if badges:
        lines.append("")
        lines.append(f"<b>BADGES EARNED ({len(badges)})</b>")
        shown = " · ".join(f"🏅 {escape(b)}" for b in badges[:6])
        more = f" · +{len(badges) - 6} more" if len(badges) > 6 else ""
        lines.append(shown + more)

    body = (
        "\n".join(lines)
        + "\n\n<p><i>Finish every character of an anime for "
        + f"+{SET_COMPLETE_REWARD:,} coins &amp; a permanent badge.</i></p>"
    )
    caption = rich_card("Collection Sets", body, "🏅")
    keyboard = InlineKeyboardMarkup(
        [
            [
                premium_button(
                    "View harem",
                    emoji="USERS_GROUP",
                    style="PRIMARY",
                    switch_inline_query_current_chat=f"collection.{uid}",
                )
            ]
        ]
    )
    await reply_panel(
        message,
        premium_text(tr_panel(caption, lang)),
        reply_markup=keyboard,
    )

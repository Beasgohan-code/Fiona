"""Interactive collection-set progress dashboard."""

from html import escape

from pyrogram import filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup

from aoiwaifu import app, user_collection
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr_panel
from aoiwaifu.unit.anime_sets import (
    SET_COMPLETE_REWARD,
    completed_titles,
    fetch_catalog_counts,
    owned_anime_ids,
    set_progress,
)
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    premium_text,
    reply_notice,
    reply_panel,
    rich_card,
    rich_progress_bar,
)


_PAGE_SIZE = 4
_SET_VIEWS = {"progress", "completed", "all"}


def _filter_sets(rows: list[dict], view: str) -> list[dict]:
    """Return rows for the selected dashboard tab."""
    if view == "completed":
        return [row for row in rows if row["complete"]]
    if view == "progress":
        return [row for row in rows if not row["complete"]]
    return list(rows)


def _page_count(rows: list[dict]) -> int:
    return max(1, (len(rows) + _PAGE_SIZE - 1) // _PAGE_SIZE)


def _sets_keyboard(user_id: int, view: str, page: int, pages: int, row_counts: dict[str, int]):
    tabs = []
    for key, label in (("progress", "In progress"), ("completed", "Completed"), ("all", "All sets")):
        active = key == view
        tabs.append(
            premium_button(
                f"{'✓ ' if active else ''}{label} · {row_counts[key]}",
                emoji="TARGET" if key == "progress" else "TROPHY" if key == "completed" else "GRID",
                style="SUCCESS" if active else "PRIMARY",
                callback_data=f"sets:{user_id}:{key}:0",
            )
        )
    rows = [tabs]
    if pages > 1:
        navigation = []
        if page > 0:
            navigation.append(
                premium_button(
                    "Previous",
                    emoji="LEFT_CHEVRON",
                    style="PRIMARY",
                    callback_data=f"sets:{user_id}:{view}:{page - 1}",
                )
            )
        navigation.append(
            premium_button(
                f"Page {page + 1}/{pages}",
                emoji="GRID",
                style="PRIMARY",
                callback_data=f"sets:{user_id}:{view}:{page}",
            )
        )
        if page + 1 < pages:
            navigation.append(
                premium_button(
                    "Next",
                    emoji="RIGHT_CHEVRON",
                    style="PRIMARY",
                    callback_data=f"sets:{user_id}:{view}:{page + 1}",
                )
            )
        rows.append(navigation)
    rows.append(
        [
            premium_button(
                "Open collection",
                emoji="USERS_GROUP",
                style="PRIMARY",
                switch_inline_query_current_chat=f"collection.{user_id}",
            ),
            premium_button(
                "Refresh",
                emoji="REFRESH",
                style="SUCCESS",
                callback_data=f"sets:{user_id}:{view}:{page}",
            ),
        ]
    )
    return InlineKeyboardMarkup(rows)


async def _build_sets_dashboard(user_id: int, view: str = "progress", page: int = 0):
    """Load current collection state and render a bounded, paginated rich card."""
    user = await user_collection.find_one(
        {"id": int(user_id)}, {"characters": 1, "anime_sets_completed": 1}
    ) or {}
    characters = [item for item in user.get("characters") or [] if isinstance(item, dict)]
    if not characters:
        return (
            rich_card(
                "Collection Sets",
                "<blockquote><b>Your set journey starts with a catch.</b>\n"
                "Use <code>/hunt</code> to collect your first character. Your progress and one-time rewards will appear here.</blockquote>",
                "🏅",
            ),
            None,
        )

    owned = owned_anime_ids(characters)
    catalog_counts = await fetch_catalog_counts(list(owned))
    rows = set_progress(characters, catalog_counts)
    if not rows:
        return (
            rich_card(
                "Collection Sets",
                "<blockquote>No tracked sets match the live character catalog yet. Catch another character and check again later.</blockquote>",
                "🏅",
            ),
            None,
        )

    completed = completed_titles(rows)
    rewarded = {str(title).strip() for title in user.get("anime_sets_completed") or []}
    views = {
        "progress": _filter_sets(rows, "progress"),
        "completed": _filter_sets(rows, "completed"),
        "all": _filter_sets(rows, "all"),
    }
    counts = {key: len(value) for key, value in views.items()}
    view = view if view in _SET_VIEWS else "progress"
    selected = views[view]
    pages = _page_count(selected)
    page = min(max(0, int(page)), pages - 1)
    page_rows = selected[page * _PAGE_SIZE : (page + 1) * _PAGE_SIZE]

    owned_count = sum(row["owned"] for row in rows)
    catalog_count = sum(row["total"] for row in rows)
    completed_count = len(completed)
    earned_count = len(rewarded)
    summary = (
        "<blockquote><b>YOUR SET JOURNEY</b>\n"
        f"🏆 <b>Sets complete</b> · <code>{completed_count}/{len(rows)}</code>\n"
        f"{rich_progress_bar(completed_count, len(rows), width=10)}\n"
        f"📚 <b>Unique characters</b> · <code>{owned_count}/{catalog_count}</code>\n"
        f"🏅 <b>Permanent badges</b> · <code>{earned_count}</code></blockquote>"
    )

    if not selected:
        if view == "progress":
            listing = "<blockquote>Every tracked set is complete — amazing collecting! ✨</blockquote>"
        else:
            listing = "<blockquote>No completed sets here yet. Keep collecting and your closest goals will show up under <b>In progress</b>.</blockquote>"
    else:
        cards = []
        for row in page_rows:
            title = escape(str(row["anime"]))
            if row["complete"]:
                marker = "🏅" if row["anime"] in rewarded else "✅"
                state = "Complete"
            else:
                marker = "🎯"
                state = f"{row['percent']}%"
            cards.append(
                f"<b>{title}</b> {marker} · <code>{row['owned']}/{row['total']}</code> · {state}\n"
                f"{rich_progress_bar(row['owned'], row['total'], width=10)}"
            )
        listing = "\n\n".join(cards)

    page_label = f"<i>{view.title()} sets · page {page + 1}/{pages}</i>"
    reward_note = (
        f"<i>Collect every distinct character in an anime for a one-time "
        f"+{SET_COMPLETE_REWARD:,} coin reward and permanent badge.</i>"
    )
    caption = rich_card(
        "Collection Sets",
        f"{summary}\n\n{listing}\n\n{page_label}\n{reward_note}",
        "🏅",
    )
    keyboard = _sets_keyboard(user_id, view, page, pages, counts)
    return caption, keyboard


async def _show_sets(message, user_id: int, view: str = "progress", page: int = 0):
    lang = await get_effective_lang(message)
    caption, keyboard = await _build_sets_dashboard(user_id, view, page)
    await reply_panel(
        message,
        premium_text(tr_panel(caption, lang)),
        reply_markup=keyboard,
    )


@app.on_message(filters.command(["sets", "setlist"]))
async def sets_command(client, message):
    """Show a paginated, filterable set-progress dashboard."""
    user = getattr(message, "from_user", None)
    if user is None:
        return await reply_notice(message, "Open Nyxa from your own account to view collection sets.")
    args = list(getattr(message, "command", None) or ())[1:]
    raw_view = str(args[0]).casefold() if args else "progress"
    view = {
        "incomplete": "progress",
        "next": "progress",
        "done": "completed",
    }.get(raw_view, raw_view)
    if view not in _SET_VIEWS:
        view = "progress"
    try:
        page = max(0, int(args[1]) - 1) if len(args) > 1 else 0
    except (TypeError, ValueError):
        page = 0
    await _show_sets(message, int(user.id), view, page)


@app.on_callback_query(filters.regex(r"^sets:(\d+):(progress|completed|all):(\d+)$"))
async def sets_navigation_callback(client, query: CallbackQuery):
    """Keep dashboard controls scoped to the member who opened the card."""
    match = query.matches[0] if getattr(query, "matches", None) else None
    message = getattr(query, "message", None)
    if match is None or message is None:
        return await query.answer("This set page is no longer available.", show_alert=True)
    user_id, view, page = int(match.group(1)), match.group(2), int(match.group(3))
    if int(getattr(getattr(query, "from_user", None), "id", 0) or 0) != user_id:
        return await query.answer("Open your own /sets panel to use these controls.", show_alert=True)
    try:
        caption, keyboard = await _build_sets_dashboard(user_id, view, page)
        lang = await get_effective_lang(query)
        await edit_panel(message, premium_text(tr_panel(caption, lang)), reply_markup=keyboard)
    except Exception:
        return await query.answer("I couldn't refresh your sets right now. Try again shortly.", show_alert=True)
    await query.answer()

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
)


_PAGE_SIZE = 4
_SET_VIEWS = {"progress", "completed", "all"}


def _set_progress_bar(owned: int, total: int) -> str:
    """A quiet, fixed-width bar without decorative premium emoji."""
    filled = min(8, max(0, round(owned * 8 / total))) if total > 0 else 0
    return "▰" * filled + "▱" * (8 - filled)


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
                "<p><b>Your collection starts here.</b></p>"
                "<p>Use <code>/hunt</code> to catch your first character.</p>"
                "<p>Set progress and rewards will appear here.</p>",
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
                "<p>No tracked sets match the current catalog yet.</p>"
                "<p>Catch another character and check again later.</p>",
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
    # Telegram rich messages collapse bare newlines; each visible line must be
    # its own structural paragraph. The native HTML fallback converts these to
    # newline-separated lines as well.
    summary = (
        f"<p><b>Sets complete</b> · <code>{completed_count}/{len(rows)}</code></p>"
        f"<p><b>Characters</b> · <code>{owned_count}/{catalog_count}</code>"
        f"  ·  <b>Badges</b> · <code>{earned_count}</code></p>"
    )

    if not selected:
        if view == "progress":
            listing = "<p>All tracked sets are complete. Nice work!</p>"
        else:
            listing = "<p>No completed sets yet. Check <b>In progress</b> for your next goal.</p>"
    else:
        cards = []
        for row in page_rows:
            raw_title = str(row["anime"])
            title = escape(raw_title if len(raw_title) <= 80 else raw_title[:79] + "…")
            if row["complete"]:
                state = "Badge earned" if row["anime"] in rewarded else "Complete"
            else:
                state = f"{row['percent']}%"
            cards.append(
                f"<p><b>{title}</b></p>"
                f"<p><code>{_set_progress_bar(row['owned'], row['total'])}</code>  "
                f"<code>{row['owned']}/{row['total']}</code> · {state}</p>"
            )
        listing = "".join(cards)

    view_label = {"progress": "In progress", "completed": "Completed", "all": "All sets"}[view]
    page_label = f"<p><i>{view_label} · Page {page + 1}/{pages}</i></p>"
    reward_note = f"<p>Complete a set: <b>+{SET_COMPLETE_REWARD:,} coins</b> and a permanent badge.</p>"
    caption = rich_card("Collection Sets", f"{summary}{listing}{page_label}{reward_note}", "🏅")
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
        updated = await edit_panel(message, premium_text(tr_panel(caption, lang)), reply_markup=keyboard)
        if not updated:
            return await query.answer("I couldn't refresh your sets right now. Try again shortly.", show_alert=True)
    except Exception:
        return await query.answer("I couldn't refresh your sets right now. Try again shortly.", show_alert=True)
    await query.answer()

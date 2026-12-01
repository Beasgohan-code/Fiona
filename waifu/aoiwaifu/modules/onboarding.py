"""First-run guided tour — offered once, right after /waifu in DM.

Stateless by design: the step lives in the callback payload, so a redeploy
never strands someone mid-tour and no database flag is needed. Only brand-new
starters are offered the tour (see start.py's ``is_new_start``).
"""

import logging

from pyrogram import enums, filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup

from aoiwaifu import app
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    premium_text,
    reply_panel,
    rich_card,
    rich_quote,
)

LOGGER = logging.getLogger(__name__)

TOUR_STEPS = (
    {
        "icon": "🎴",
        "title": "Step 1 · Meet the cast",
        "body": (
            "Characters drop automatically as people chat in a group.\n"
            "When one appears, use /guess to claim it before anyone else.\n"
            "Prefer browsing? /shop shows rotating stock, and /sips searches the full catalog."
        ),
    },
    {
        "icon": "💰",
        "title": "Step 2 · Your wallet",
        "body": (
            "/balance shows your Coins and Stars.\n"
            "/dailygift pays a daily bonus and /streak tracks your streak.\n"
            "Stars come from referrals (/refer) — swap 1 ⭐ into 1,000 🪙 with /exchange."
        ),
    },
    {
        "icon": "🏆",
        "title": "Step 3 · Climb the ranks",
        "body": (
            "/rank shows your collector card and /top the leaderboard.\n"
            "/sets and /achievements track your collection milestones.\n"
            "/wishlist saves the characters you are hunting — I will ping you when one goes up for auction."
        ),
    },
)

_LAST_STEP = len(TOUR_STEPS) - 1


def tour_text(step: int) -> str:
    try:
        index = int(step)
    except (TypeError, ValueError):
        index = 0
    index = min(max(index, 0), _LAST_STEP)
    spec = TOUR_STEPS[index]
    return premium_text(rich_card(spec["title"], rich_quote(spec["body"]), spec["icon"]))


def _tour_keyboard(step: int) -> InlineKeyboardMarkup:
    index = min(max(int(step), 0), _LAST_STEP)
    nav = []
    if index > 0:
        nav.append(premium_button("Back", emoji="BACK_ARROW", style="PRIMARY", callback_data=f"tour:step:{index - 1}"))
    if index < _LAST_STEP:
        nav.append(premium_button("Next", emoji="FORWARD_ARROW", style="PRIMARY", callback_data=f"tour:step:{index + 1}"))
    else:
        nav.append(premium_button("Start collecting", emoji="GAMEPAD", style="SUCCESS", callback_data="tour:close"))
    return InlineKeyboardMarkup([
        nav,
        [premium_button("Close tour", emoji="CLOSE", style="PRIMARY", callback_data="tour:close")],
    ])


def _prompt_text() -> str:
    return premium_text(rich_card(
        "New around here?",
        rich_quote("Take the 30-second tour — catch your first character, check your wallet and climb the ranks."),
        "✨",
    ))


def _prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            premium_button("Show me the ropes", emoji="SPARKLES", style="PRIMARY", callback_data="tour:step:0"),
            premium_button("Skip", emoji="CLOSE", style="PRIMARY", callback_data="tour:close"),
        ]
    ])


async def maybe_send_tour_prompt(message, lang: str = "en") -> bool:
    """Offer the tour panel. Returns True when the prompt was sent."""
    try:
        await reply_panel(message, _prompt_text(), reply_markup=_prompt_keyboard(), parse_mode=enums.ParseMode.HTML)
        return True
    except Exception as exc:
        LOGGER.warning("tour prompt failed: %s", exc)
        return False


@app.on_callback_query(filters.regex(r"^tour:step:(\d+)$"))
async def tour_step_callback(client, query: CallbackQuery):
    try:
        raw = str((getattr(query, "data", "") or "").split(":")[-1])
        step = int(raw)
    except (TypeError, ValueError):
        step = 0
    try:
        await edit_panel(query.message, tour_text(step), reply_markup=_tour_keyboard(step))
    except Exception as exc:
        LOGGER.warning("tour step edit failed: %s", exc)
    await query.answer()


@app.on_callback_query(filters.regex(r"^tour:close$"))
async def tour_close_callback(client, query: CallbackQuery):
    try:
        await query.message.delete()
    except Exception:
        try:
            await edit_panel(
                query.message,
                premium_text(rich_card(
                    "Tour closed",
                    rich_quote("No problem — /waifu help is always there when you need it."),
                    "🌙",
                )),
            )
        except Exception as exc:
            LOGGER.warning("tour close fallback failed: %s", exc)
    await query.answer()

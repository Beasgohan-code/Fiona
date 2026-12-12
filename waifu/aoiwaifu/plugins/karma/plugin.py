"""Per-group karma voting, adapted to Nyxa's Mongo and Richgram helpers."""
from __future__ import annotations

import html
import logging
import re

from pyrogram import Client, filters
from pyrogram.types import Message

from aoiwaifu.unit import karma_store
from aoiwaifu.unit.rich_ui import reply_panel, rich_card, rich_table, user_mention
from fiona_shared.replies import fetch_replied_message

logger = logging.getLogger(__name__)

# Deliberately exact-match only: arbitrary sentences containing "thanks" or
# +/- should not turn into votes.
_VOTE_RE = re.compile(
    r"(?i)^\s*(\+\+|\+1|\+|👍|thanks|thank you|thx|tnx|ty|tq|--|-1|-|👎)\s*$"
)
_POSITIVE = {"++", "+1", "+", "👍", "thanks", "thank you", "thx", "tnx", "ty", "tq"}
_NEGATIVE = {"--", "-1", "-", "👎"}


def _vote_value(text: str | None) -> int | None:
    """Return +1/-1 only for the intentionally small exact-vote vocabulary."""
    if not text:
        return None
    normalized = text.strip().casefold()
    if not _VOTE_RE.fullmatch(normalized):
        return None
    if normalized in _POSITIVE:
        return 1
    if normalized in _NEGATIVE:
        return -1
    return None


def _group_id(message: Message) -> int | None:
    chat = getattr(message, "chat", None)
    chat_type = getattr(getattr(chat, "type", None), "value", getattr(chat, "type", None))
    if chat is None or str(chat_type).casefold() not in {"group", "supergroup"}:
        return None
    try:
        return int(chat.id)
    except (TypeError, ValueError):
        return None


def _name(user) -> str:
    return str(getattr(user, "first_name", None) or "User")[:64]


@Client.on_message(filters.command("karma") & filters.group)
async def karma_command(client, message: Message) -> None:
    """Show your karma, or reply with /karma to inspect another member."""
    chat_id = _group_id(message)
    if chat_id is None:
        return
    replied = await fetch_replied_message(client, message)
    target = getattr(replied, "from_user", None)
    target = target or getattr(message, "from_user", None)
    if target is None:
        await reply_panel(message, rich_card("Group karma", "I couldn't identify a member for this query.", "📊"))
        return
    if len(getattr(message, "command", []) or []) > 1:
        await reply_panel(
            message,
            rich_card("Group karma", "Use <code>/karma</code>, or reply to a member with <code>/karma</code>.", "📊"),
        )
        return
    try:
        score = await karma_store.get_karma(chat_id=chat_id, user_id=target.id)
    except Exception as exc:
        logger.warning("Karma lookup failed for chat %s (%s)", chat_id, type(exc).__name__)
        await reply_panel(message, rich_card("Group karma", "Karma is temporarily unavailable. Please try again later.", "⚠️"))
        return
    await reply_panel(
        message,
        rich_card("Group karma", f"{user_mention(target)} has <code>{score:+d}</code> karma in this group.\n\n<i>Reply to a member with +1 or -1 to vote. Your latest vote replaces your previous vote for them.</i>", "📊"),
    )


@Client.on_message(filters.command("topkarma") & filters.group)
async def top_karma_command(_, message: Message) -> None:
    """Show the top ten net karma scores for this group."""
    chat_id = _group_id(message)
    if chat_id is None:
        return
    try:
        scores = await karma_store.top_karma(chat_id=chat_id, limit=10)
    except Exception as exc:
        logger.warning("Karma leaderboard failed for chat %s (%s)", chat_id, type(exc).__name__)
        await reply_panel(message, rich_card("Group karma", "The leaderboard is temporarily unavailable.", "⚠️"))
        return
    if not scores:
        await reply_panel(message, rich_card("Group karma", "No karma votes have been recorded in this group yet.", "🏆"))
        return
    rows = [
        [
            f"<code>#{rank}</code>",
            f'<a href="tg://user?id={int(row["user_id"])}">{html.escape(str(row["name"]))}</a>',
            f"<code>{int(row['karma']):+d}</code>",
        ]
        for rank, row in enumerate(scores[:10], 1)
    ]
    await reply_panel(
        message,
        rich_card("Top group karma", rich_table(("Rank", "Member", "Karma"), rows), "🏆"),
    )


@Client.on_message(filters.regex(_VOTE_RE) & filters.group & filters.text)
async def karma_vote_handler(client, message: Message) -> None:
    """Apply a single replaceable vote to the user whose message was replied to."""
    chat_id = _group_id(message)
    if chat_id is None:
        return
    voter = getattr(message, "from_user", None)
    replied = await fetch_replied_message(client, message)
    target = getattr(replied, "from_user", None) if replied else None
    if voter is None or target is None or getattr(voter, "is_bot", False) or getattr(target, "is_bot", False):
        return
    vote = _vote_value(getattr(message, "text", None))
    if vote is None:
        return
    if int(voter.id) == int(target.id):
        await reply_panel(message, rich_card("Group karma", "You can't vote on your own karma.", "⚠️"))
        return
    try:
        result = await karma_store.apply_vote(
            chat_id=chat_id,
            voter_id=voter.id,
            target_id=target.id,
            target_name=_name(target),
            vote=vote,
        )
    except Exception as exc:
        logger.warning("Karma vote failed for chat %s (%s)", chat_id, type(exc).__name__)
        await reply_panel(message, rich_card("Group karma", "Your vote couldn't be saved. Please try again later.", "⚠️"))
        return
    if not result["changed"]:
        await reply_panel(message, rich_card("Group karma", "You already cast that vote for this member.", "ℹ️"))
        return
    direction = "+1" if vote > 0 else "−1"
    await reply_panel(
        message,
        rich_card("Group karma", f"Your vote for {user_mention(target)} is now <code>{direction}</code>.", "✨"),
    )

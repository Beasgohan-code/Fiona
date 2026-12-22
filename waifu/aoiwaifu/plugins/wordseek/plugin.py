"""Group WordSeek: dictionary-checked 4/5/6-letter shared puzzles and leaderboards."""
from __future__ import annotations

import asyncio
import html
import logging
import random
import re
import secrets
import time

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from aoiwaifu import OWNER_ID
from aoiwaifu.unit.rich_ui import premium_button, reply_panel, rich_card, rich_table, user_mention
from aoiwaifu.unit.word_game_logic import (
    WORDSEEK_ANSWER_BANKS,
    WORDSEEK_MAX_GUESSES,
    WORDSEEK_MAX_RECENT,
    is_wordseek_guess,
    wordseek_answer,
    wordseek_feedback,
    wordseek_level,
    wordseek_points,
)
from aoiwaifu.unit import word_game_store
from fiona_shared.plain_commands import is_plain_command

logger = logging.getLogger(__name__)

IDLE_RESET_SECONDS = 60 * 60
GAME_IDLE_TIMEOUT_SECONDS = IDLE_RESET_SECONDS
_SUGGESTION_COOLDOWN_SECONDS = 60 * 60
_MAX_TRACKED_CHATS = 4096
_LOCK_STRIPES = 512
PERIODS = {"today", "week", "month", "year", "all"}
# Bound idle chat/user state as well as the already capped local score journal.
_ACTIVE_GAMES: TTLCache[int, dict] = TTLCache(
    maxsize=_MAX_TRACKED_CHATS, ttl=GAME_IDLE_TIMEOUT_SECONDS + 60
)
_CHAT_PROGRESS: TTLCache[int, dict] = TTLCache(
    maxsize=_MAX_TRACKED_CHATS, ttl=2 * IDLE_RESET_SECONDS
)
_RECENT_WORDS: TTLCache[int, list[str]] = TTLCache(maxsize=_MAX_TRACKED_CHATS, ttl=24 * 60 * 60)
_LOCAL_SCORE_EVENTS: list[dict] = []
_INVALID_NOTICE_AT: TTLCache[int, float] = TTLCache(maxsize=_MAX_TRACKED_CHATS, ttl=30)
_SUGGESTION_LAST_SUBMITTED: TTLCache[int, float] = TTLCache(
    maxsize=8192, ttl=_SUGGESTION_COOLDOWN_SECONDS
)
_CHAT_LOCKS = tuple(asyncio.Lock() for _ in range(_LOCK_STRIPES))


def _lock_for(chat_id: int) -> asyncio.Lock:
    return _CHAT_LOCKS[int(chat_id) % _LOCK_STRIPES]


def _expire_idle_game(chat_id: int, game: dict, now: float | None = None) -> bool:
    """Remove a puzzle after an hour without a valid guess or hint."""
    if game.get("status") != "active":
        return False
    current = time.monotonic() if now is None else float(now)
    last_activity = float(game.get("last_activity", current))
    if current - last_activity < GAME_IDLE_TIMEOUT_SECONDS:
        return False
    game["status"] = "expired"
    if _ACTIVE_GAMES.get(int(chat_id)) is game:
        _ACTIVE_GAMES.pop(int(chat_id), None)
    return True


def _is_group(message: Message) -> bool:
    chat = getattr(message, "chat", None)
    if chat is None:
        return False
    chat_type = getattr(chat, "type", None)
    chat_type = getattr(chat_type, "value", chat_type)
    return str(chat_type).casefold() in {"group", "supergroup"}


def _name(user) -> str:
    return str(getattr(user, "first_name", None) or "Player")[:48]


def _owner_id() -> int:
    try:
        return int(OWNER_ID or 0)
    except (TypeError, ValueError):
        return 0


def _suggestion_keyboard(word: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("Approve", callback_data=f"wordseek:suggestion:approve:{word}"),
            InlineKeyboardButton("Reject", callback_data=f"wordseek:suggestion:reject:{word}"),
        ]]
    )


async def _submit_word_suggestion(client: Client, message: Message, args: list[str]) -> None:
    user = getattr(message, "from_user", None)
    if user is None or getattr(user, "is_bot", False):
        await reply_panel(message, rich_card("WordSeek", "Submit a suggestion from a user account.", "📝"))
        return
    if len(args) != 1:
        await reply_panel(message, rich_card("WordSeek", "Use <code>/suggestword &lt;word&gt;</code>.", "📝"))
        return
    owner_id = _owner_id()
    if owner_id <= 0:
        await reply_panel(message, rich_card("WordSeek", "Word suggestions are unavailable because no bot owner is configured.", "⚠️"))
        return

    word = str(args[0] or "").strip().casefold()
    if len(word) not in {4, 5, 6} or not word.isascii() or not word.isalpha():
        await reply_panel(message, rich_card("WordSeek", "Suggest one ASCII word of 4, 5, or 6 letters.", "⚠️"))
        return
    existing_answers = {
        answer
        for level_words in WORDSEEK_ANSWER_BANKS[len(word)].values()
        for answer in level_words
    }
    if word in existing_answers:
        await reply_panel(message, rich_card("WordSeek", "That word is already in the answer pool.", "ℹ️"))
        return

    now = time.monotonic()
    previous = _SUGGESTION_LAST_SUBMITTED.get(int(user.id))
    if previous is not None and now - previous < _SUGGESTION_COOLDOWN_SECONDS:
        remaining = max(1, int(_SUGGESTION_COOLDOWN_SECONDS - (now - previous)))
        minutes, seconds = divmod(remaining, 60)
        await reply_panel(
            message,
            rich_card("WordSeek", f"Please wait <code>{minutes}m {seconds}s</code> before suggesting another word.", "⏳"),
        )
        return

    try:
        result = await word_game_store.submit_wordseek_suggestion(word=word, user_id=user.id)
    except Exception as exc:
        logger.warning("WordSeek suggestion save failed (%s)", type(exc).__name__)
        await reply_panel(message, rich_card("WordSeek", "The suggestion couldn't be saved. Please try again later.", "⚠️"))
        return
    if not result.get("created"):
        await reply_panel(message, rich_card("WordSeek", "That word has already been suggested or reviewed.", "ℹ️"))
        return

    _SUGGESTION_LAST_SUBMITTED[int(user.id)] = now

    submitter_name = " ".join(str(getattr(user, "first_name", None) or "User").split())[:48]
    owner_notice = (
        f"WordSeek word suggestion: {word} ({len(word)} letters)\n"
        f"Suggested by: {submitter_name} (user ID {int(user.id)})\n"
        "Review it below or use /wordseek suggestions in a private chat."
    )
    notified = True
    try:
        await client.send_message(owner_id, owner_notice, reply_markup=_suggestion_keyboard(word))
    except Exception as exc:
        notified = False
        logger.warning("WordSeek owner notification failed (%s)", type(exc).__name__)
    detail = "Sent privately to the owner for review. Approved words may be used in future puzzles."
    if not notified:
        detail = "Saved for review, but the owner couldn't be notified. The owner can open /wordseek suggestions in a private chat."
    await reply_panel(message, rich_card("WordSeek suggestion saved", detail, "📝"))


async def _show_pending_suggestions(message: Message) -> None:
    user = getattr(message, "from_user", None)
    if user is None or int(getattr(user, "id", 0) or 0) != _owner_id():
        await reply_panel(message, rich_card("WordSeek", "Only the configured bot owner can review suggestions.", "🔒"))
        return
    chat_type = getattr(getattr(message, "chat", None), "type", None)
    chat_type = getattr(chat_type, "value", chat_type)
    if str(chat_type).casefold() != "private":
        await reply_panel(message, rich_card("WordSeek", "Open a private chat with the bot to review pending suggestions.", "🔒"))
        return
    try:
        pending = await word_game_store.pending_wordseek_suggestions(limit=10)
    except Exception as exc:
        logger.warning("WordSeek suggestion queue read failed (%s)", type(exc).__name__)
        await reply_panel(message, rich_card("WordSeek", "The suggestion queue is temporarily unavailable.", "⚠️"))
        return
    if not pending:
        await reply_panel(message, rich_card("WordSeek", "There are no pending word suggestions.", "📝"))
        return
    for item in pending:
        word = str(item.get("word") or "").casefold()
        if len(word) not in {4, 5, 6} or not word.isascii() or not word.isalpha():
            continue
        submitter_id = int(item.get("suggested_by") or 0)
        submitter = (
            f'<a href="tg://user?id={submitter_id}">user {submitter_id}</a>'
            if submitter_id > 0
            else "unknown user"
        )
        body = f"<b>Word:</b> <code>{html.escape(word)}</code> ({len(word)} letters)\n<b>Submitted by:</b> {submitter}"
        await reply_panel(
            message,
            rich_card("Pending WordSeek suggestion", body, "📝"),
            reply_markup=_suggestion_keyboard(word),
        )


@Client.on_callback_query(filters.regex(r"^wordseek:suggestion:(approve|reject):([a-z]{4,6})$"))
async def wordseek_suggestion_callback(_, query: CallbackQuery) -> None:
    user = getattr(query, "from_user", None)
    if user is None or int(getattr(user, "id", 0) or 0) != _owner_id() or _owner_id() <= 0:
        await query.answer("Only the configured bot owner can review suggestions.", show_alert=True)
        return
    match = (getattr(query, "matches", None) or [None])[0]
    if match is None:
        await query.answer("This suggestion button is invalid.", show_alert=True)
        return
    action, word = match.group(1), match.group(2)
    status = "approved" if action == "approve" else "rejected"
    try:
        changed = await word_game_store.review_wordseek_suggestion(
            word=word,
            status=status,
            reviewed_by=user.id,
        )
    except Exception as exc:
        logger.warning("WordSeek suggestion review failed (%s)", type(exc).__name__)
        await query.answer("The review couldn't be saved. Try again later.", show_alert=True)
        return
    if not changed:
        await query.answer("This suggestion has already been reviewed.", show_alert=True)
        return
    label = "Approved" if status == "approved" else "Rejected"
    try:
        if getattr(query, "message", None):
            await query.message.edit_text(f"{label}: {word}", reply_markup=InlineKeyboardMarkup([]))
    except Exception as exc:
        logger.info("WordSeek review message update failed (%s)", type(exc).__name__)
    await query.answer(f"{label}." )


def _usage() -> str:
    return (
        "🎯 <b>ᴛʜᴇ ᴜʟᴛɪᴍᴀᴛᴇ ᴡᴏʀᴅ ɢᴜᴇssɪɴɢ ᴄʜᴀʟʟᴇɴɢᴇ</b>\n\n"
        "🎮 <b>ʜᴏᴡ ᴛᴏ ᴘʟᴀʏ</b>\n"
        "• <code>/new</code> or <code>/new5</code> for five letters; <code>/new4</code> or <code>/new6</code> for other lengths.\n"
        "• Send a dictionary word as your guess. Up to <b>30</b> guesses.\n"
        "• 🟩 ʀɪɢʜᴛ ʟᴇᴛᴛᴇʀ &amp; sᴘᴏᴛ · 🟨 ʀɪɢʜᴛ ʟᴇᴛᴛᴇʀ, ᴡʀᴏɴɢ sᴘᴏᴛ · 🟥 ɴᴏᴛ ɪɴ ᴡᴏʀᴅ\n\n"
        "⚡ <b>ᴄᴏɴᴛʀᴏʟs</b>\n"
        "<code>/hint</code> — reveal one letter (−5 points)\n"
        "<code>/wordend</code> — end this game (<code>/end</code> stays reserved for music)\n"
        "<code>/leaderboard [today|week|month|year|all]</code> · <code>/myscore</code>\n"
        "<code>/suggestword &lt;word&gt;</code> — suggest a 4–6 letter word for owner review\n"
        "<i>Owner: /wordseek suggestions in private to review the queue.</i>"
    )


def _known_positions(game: dict) -> set[int]:
    """Only letters already earned by hints or green feedback are visible."""
    known = set(game.get("hints") or ())
    for previous in game["guesses"]:
        known.update(index for index, letter in enumerate(previous) if letter == game["word"][index])
    return known


def _game_keyboard(game: dict) -> InlineKeyboardMarkup:
    """Controls carry only a random round token, never the answer."""
    token = game["token"]
    return InlineKeyboardMarkup([[
        premium_button("Hint · −5", emoji="INFO", style="PRIMARY",
                       callback_data=f"wordseek:hint:{token}:{len(game['hints'])}"),
        premium_button("How to play", emoji="HELP_SUPPORT", style="PRIMARY",
                       callback_data="wordseek:rules"),
    ]])


def _reveal_hint(chat_id: int, game: dict) -> int | None:
    known = _known_positions(game)
    available = [index for index in range(game["length"]) if index not in known]
    if not available:
        return None
    index = random.SystemRandom().choice(available)
    game["hints"].add(index)
    game["last_activity"] = time.monotonic()
    _ACTIVE_GAMES[chat_id] = game
    return index


def _game_card(game: dict, footer: str | None = None) -> str:
    """Render a compact board without exposing the answer during play."""
    length = int(game["length"])
    level = int(game["level"])
    guesses = game["guesses"]
    status = game.get("status", "active")
    status_label = {"active": "In play", "solved": "Solved", "ended": "Ended"}.get(status, "Finished")
    remaining = max(0, WORDSEEK_MAX_GUESSES - len(guesses))
    visible = guesses[-10:]
    known = _known_positions(game)
    slots = " ".join(game["word"][index].upper() if index in known else "·" for index in range(length))
    colors = {"correct": "🟩", "present": "🟨", "absent": "🟥"}
    rows = []
    for number, guess in enumerate(visible, start=len(guesses) - len(visible) + 1):
        marks = wordseek_feedback(guess, game["word"])
        rows.append(f"<code>{number:02d}</code>  <code>{''.join(colors[mark] for mark in marks)}</code>  <code>{html.escape(guess.upper())}</code>")
    board = "\n".join(rows) if rows else "<i>Your board is empty — send a word to begin.</i>"
    body = (
        f"<blockquote><b>{length}-letter mode</b>  ·  Level <b>{level}</b>  ·  {status_label}\n"
        f"<b>Guesses</b>  {len(guesses)}/{WORDSEEK_MAX_GUESSES}  ·  <b>Remaining</b>  {remaining}</blockquote>\n"
        f"<b>Known letters</b>  <code>{slots}</code>\n\n"
        f"<b>Guess board</b>\n{board}"
    )
    if len(guesses) > len(visible):
        body += f"\n<i>Showing the latest {len(visible)} guesses.</i>"
    body += "\n\n<code>🟩</code> Right spot  ·  <code>🟨</code> Wrong spot  ·  <code>🟥</code> Not used"
    if game.get("hints"):
        hints = " · ".join(
            f"#{index + 1} <b>{html.escape(game['word'][index].upper())}</b>"
            for index in sorted(game["hints"])
        )
        body += f"\n\n💡 <b>Clues</b>  {hints} <i>(−5 points each)</i>"
    if status == "active":
        next_points = wordseek_points(len(guesses) + 1, len(game.get("hints") or ()))
        body += f"\n\n<b>Next solve</b>  <code>{next_points}</code> points"
    if footer:
        body += f"\n\n{footer}"
    elif status == "active":
        body += "\n<i>Send a word to guess · /hint for a clue</i>"
    return rich_card("WordSeek", body, "🔍")


def _local_user_score(chat_id: int, user_id: int, length: int | None = None) -> int:
    return sum(
        int(event["points"])
        for event in _LOCAL_SCORE_EVENTS
        if int(event["chat_id"]) == int(chat_id)
        and int(event["user_id"]) == int(user_id)
        and (length is None or int(event["length"]) == int(length))
    )


def _local_user_stats(chat_id: int, user_id: int, length: int | None = None) -> dict:
    events = [
        event
        for event in _LOCAL_SCORE_EVENTS
        if int(event["chat_id"]) == int(chat_id)
        and int(event["user_id"]) == int(user_id)
        and (length is None or int(event["length"]) == int(length))
    ]
    points = sum(int(event["points"]) for event in events)
    solves = len(events)
    return {
        "points": points,
        "solves": solves,
        "average": points / solves if solves else 0.0,
        "best": max((int(event["points"]) for event in events), default=0),
    }


def _scores_card(scores: list[dict], title: str) -> str:
    rows = [
        [
            f"<code>#{rank}</code>",
            f"<b>{html.escape(str(score['name']))}</b>",
            f"<code>{int(score['points']):,}</code>",
        ]
        for rank, score in enumerate(scores[:10], 1)
    ]
    return rich_card(title, "<b>Top players</b>\n" + rich_table(("Rank", "Player", "Points"), rows), "🏆")


def _local_scores(
    chat_id: int,
    scope: str,
    period: str = "all",
    length: int | None = None,
) -> list[dict]:
    now = time.time()
    cutoff = None
    if period == "today":
        from datetime import datetime, timezone

        cutoff = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).timestamp()
    elif period in {"week", "month", "year"}:
        from datetime import timedelta

        cutoff = now - {
            "week": 7 * 24 * 60 * 60,
            "month": 30 * 24 * 60 * 60,
            "year": 365 * 24 * 60 * 60,
        }[period]
    combined: dict[int, dict] = {}
    for event in _LOCAL_SCORE_EVENTS:
        if scope == "chat" and int(event["chat_id"]) != int(chat_id):
            continue
        if length is not None and int(event["length"]) != int(length):
            continue
        if cutoff is not None and float(event["ts"]) < cutoff:
            continue
        user_id = int(event["user_id"])
        row = combined.setdefault(user_id, {"user_id": user_id, "name": event["name"], "points": 0})
        row["name"] = event["name"]
        row["points"] += int(event["points"])
    return sorted(combined.values(), key=lambda row: (-int(row["points"]), str(row["name"]).casefold()))[:10]


async def _show_leaderboard(message: Message, args: list[str]) -> None:
    period = "all"
    scope = "chat"
    length = None
    for token in args:
        token = token.casefold()
        if token in PERIODS:
            period = token
        elif token in {"global", "all-chats"}:
            scope = "global"
        elif token in {"chat", "group"}:
            scope = "chat"
        elif token in {"4", "5", "6"}:
            length = int(token)
        else:
            await reply_panel(message, rich_card("WordSeek", _usage(), "🔍"))
            return
    try:
        scores = await word_game_store.leaderboard(
            chat_id=message.chat.id,
            game="wordseek",
            period=period,
            scope=scope,
            length=length,
            limit=10,
        )
    except Exception as exc:
        logger.warning("WordSeek leaderboard read failed: %s", exc)
        scores = []
    if not scores:
        scores = _local_scores(message.chat.id, scope, period, length)
    if not scores:
        await reply_panel(
            message,
            rich_card("WordSeek leaderboard", "No scores yet. Start a puzzle and solve it to claim the first place!", "🏆"),
        )
        return
    title = f"WORDSEEK · {scope.upper()} · {period.upper()}"
    if length:
        title += f" · {length} LETTERS"
    await reply_panel(message, _scores_card(scores, title))


async def _start_game(message: Message, length: int) -> None:
    chat_id = int(message.chat.id)
    now = time.time()
    progress = _CHAT_PROGRESS.setdefault(chat_id, {"wins": 0, "last_played": now})
    if now - float(progress.get("last_played", now)) >= IDLE_RESET_SECONDS:
        progress["wins"] = 0
    _CHAT_PROGRESS[chat_id] = progress  # Refresh the bounded progression cache.
    level = wordseek_level(progress.get("wins", 0))
    try:
        recent = await word_game_store.wordseek_get_history(chat_id)
    except Exception as exc:
        logger.warning("WordSeek history read failed: %s", exc)
        recent = list(_RECENT_WORDS.get(chat_id, []))
    try:
        approved_words = await word_game_store.approved_wordseek_suggestions(length)
        approved_words = [word for word in approved_words
                          if isinstance(word, str) and len(word) == length and word.isascii() and word.isalpha()]
    except Exception as exc:
        logger.warning("WordSeek approved-word read failed: %s", type(exc).__name__)
        approved_words = []
    answer = wordseek_answer(
        length,
        level,
        recent,
        random.SystemRandom(),
        extra_words=approved_words,
    )
    game = {
        "word": answer,
        "token": secrets.token_hex(6),
        "length": length,
        "level": level,
        "guesses": [],
        "hints": set(),
        "status": "active",
        "started_at": now,
        "last_activity": time.monotonic(),
    }
    _ACTIVE_GAMES[chat_id] = game
    latest = (list(recent) + [answer])[-WORDSEEK_MAX_RECENT:]
    _RECENT_WORDS[chat_id] = latest
    try:
        await word_game_store.wordseek_add_history(chat_id, answer)
    except Exception as exc:
        logger.warning("WordSeek history write failed: %s", exc)
    await reply_panel(message, _game_card(game, "Send a single word as your guess. Use <code>/hint</code> for a clue."), reply_markup=_game_keyboard(game))


@Client.on_message(filters.command(["wordseek", "new", "new4", "new5", "new6", "hint", "wordend", "leaderboard", "myscore", "suggestword"]) & (filters.group | filters.private))
async def wordseek_command(client: Client, message: Message):
    """Play WordSeek, submit a word for review, or browse score tables."""
    command = list(getattr(message, "command", []) or [])
    name = str(command[0]).lstrip("/").split("@", 1)[0].casefold() if command else "wordseek"
    args = command[1:]
    aliases = {"new": "new", "new4": "new4", "new5": "new5", "new6": "new6",
               "hint": "hint", "wordend": "end", "leaderboard": "leaderboard",
               "myscore": "myscore", "suggestword": "suggest"}
    if name in aliases:
        args = [aliases[name], *args]
    action = str(args[0]).casefold() if args else "start"
    if action in {"suggest", "suggestword"}:
        await _submit_word_suggestion(client, message, args[1:])
        return
    if action == "suggestions":
        await _show_pending_suggestions(message)
        return
    if not _is_group(message):
        if name == "wordseek" and action in {"start", "help"}:
            await reply_panel(message, rich_card("𝙒𝙤𝙧𝙙𝙎𝙚𝙚𝙠", _usage(), "🔍"))
        return
    chat_id = int(message.chat.id)

    if action in {"leaderboard", "top", "scores"}:
        await _show_leaderboard(message, args[1:])
        return
    if action in {"myscore", "me"}:
        user = getattr(message, "from_user", None)
        if user is None:
            return
        length = None
        if len(args) > 2 or (len(args) == 2 and args[1] not in {"4", "5", "6"}):
            await reply_panel(message, rich_card("WordSeek", _usage(), "🔍"))
            return
        if len(args) == 2:
            length = int(args[1])
        try:
            points = await word_game_store.user_score(
                chat_id=chat_id,
                user_id=user.id,
                game="wordseek",
                length=length,
            )
        except Exception as exc:
            logger.warning("WordSeek personal score read failed: %s", exc)
            points = _local_user_score(chat_id, user.id, length)
        if not points:
            points = _local_user_score(chat_id, user.id, length)
        label = f"{length}-letter " if length else ""
        await reply_panel(
            message,
            rich_card("Your WordSeek score", f"<b>{label.title()}all-time score:</b> <code>{points:,}</code>", "🏆"),
        )
        return
    if action == "stats":
        user = getattr(message, "from_user", None)
        if user is None:
            return
        length = None
        if len(args) > 2 or (len(args) == 2 and args[1] not in {"4", "5", "6"}):
            await reply_panel(message, rich_card("WordSeek", _usage(), "🔍"))
            return
        if len(args) == 2:
            length = int(args[1])
        try:
            stats = await word_game_store.user_stats(
                chat_id=chat_id,
                user_id=user.id,
                game="wordseek",
                length=length,
            )
        except Exception as exc:
            logger.warning("WordSeek personal stats read failed: %s", exc)
            stats = _local_user_stats(chat_id, user.id, length)
        if not stats or not int(stats.get("solves", 0)):
            stats = _local_user_stats(chat_id, user.id, length)
        solves = int(stats.get("solves", 0))
        if not solves:
            await reply_panel(
                message,
                rich_card("Your WordSeek stats", "No solved puzzles yet. Solve one to start your stats!", "📊"),
            )
            return
        label = f"{length}-letter " if length else ""
        await reply_panel(
            message,
            rich_card(
                "Your WordSeek stats",
                f"<b>{label.title()}puzzles solved:</b> <code>{solves:,}</code>\n"
                f"<b>Total points:</b> <code>{int(stats.get('points', 0)):,}</code>\n"
                f"<b>Average:</b> <code>{float(stats.get('average', 0.0)):.1f}</code> points per solve\n"
                f"<b>Best solve:</b> <code>{int(stats.get('best', 0))}</code> points",
                "📊",
            ),
        )
        return

    async with _lock_for(chat_id):
        game = _ACTIVE_GAMES.get(chat_id)
        expired = game is not None and _expire_idle_game(chat_id, game)
        if expired:
            game = None
            await reply_panel(
                message,
                rich_card(
                    "WordSeek",
                    "The previous puzzle expired after an hour without activity. Start a new one with <code>/wordseek</code>.",
                    "⏱️",
                ),
            )
            if action in {"hint", "end"}:
                return
        if action == "hint":
            if game is None or game.get("status") != "active":
                await reply_panel(message, rich_card("WordSeek", "Start a puzzle first with <code>/wordseek</code>.", "💡"))
                return
            index = _reveal_hint(chat_id, game)
            if index is None:
                await reply_panel(message, rich_card("WordSeek", "No more hints are available for this puzzle.", "💡"))
                return
            await reply_panel(
                message,
                _game_card(game, f"💡 <b>Hint:</b> Position <code>{index + 1}</code> is <code>{game['word'][index].upper()}</code> · −5 points."),
                reply_markup=_game_keyboard(game),
            )
            return
        if action == "end":
            if game is None:
                await reply_panel(message, rich_card("WordSeek", "There is no active WordSeek puzzle in this group.", "🔍"))
                return
            game["status"] = "ended"
            _ACTIVE_GAMES.pop(chat_id, None)
            await reply_panel(
                message,
                _game_card(game, f"Puzzle ended. The word was <b>{game['word'].upper()}</b>."),
            )
            return
        if action not in {"start", "4", "5", "6", "new", "new4", "new5", "new6"}:
            await reply_panel(message, rich_card("WordSeek", _usage(), "🔍"))
            return
        if game is not None:
            await reply_panel(
                message,
                rich_card("WordSeek", "A puzzle is already active here. Guess the word, or use <code>/wordend</code>.", "⚠️"),
            )
            return
        if len(args) > 1:
            await reply_panel(message, rich_card("WordSeek", _usage(), "🔍"))
            return
        if action in {"new4", "new5", "new6"}:
            length = int(action[-1])
        elif action in {"4", "5", "6"}:
            length = int(action)
        else:
            length = 5
        await _start_game(message, length)


@Client.on_callback_query(filters.regex(r"^wordseek:(?:rules|hint:[a-f0-9]{12}:[0-6])$"))
async def wordseek_controls_callback(_, query: CallbackQuery) -> None:
    data = getattr(query, "data", None)
    if isinstance(data, bytes):
        try:
            data = data.decode("ascii")
        except UnicodeDecodeError:
            data = ""
    if data == "wordseek:rules":
        return await query.answer("Guess a word in chat. 🟩 right spot · 🟨 wrong spot · 🟥 absent. Up to 30 guesses. A hint costs 5 points.", show_alert=True)
    match = re.fullmatch(r"wordseek:hint:([a-f0-9]{12}):([0-6])", data or "")
    message = getattr(query, "message", None)
    user = getattr(query, "from_user", None)
    if not match or not message or not _is_group(message) or not user or getattr(user, "is_bot", False):
        return await query.answer("This control is unavailable.", show_alert=True)
    chat_id = int(message.chat.id)
    async with _lock_for(chat_id):
        game = _ACTIVE_GAMES.get(chat_id)
        if not game or game.get("status") != "active" or _expire_idle_game(chat_id, game) or game.get("token") != match.group(1):
            return await query.answer("This puzzle has ended. Start another with /new.", show_alert=True)
        if len(game["hints"]) != int(match.group(2)):
            return await query.answer("A hint was already used. Use the latest board.", show_alert=True)
        index = _reveal_hint(chat_id, game)
        if index is None:
            return await query.answer("No more hints are available.", show_alert=True)
        await query.answer("Hint revealed · −5 points")
        await reply_panel(message, _game_card(game, f"💡 <b>Hint:</b> Position <code>{index + 1}</code> is <code>{game['word'][index].upper()}</code> · −5 points."),
                          reply_markup=_game_keyboard(game))


@Client.on_message(filters.group & filters.text, group=3)
async def handle_wordseek_guess(_, message: Message):
    """Accept one dictionary guess from a group message while a puzzle is active."""
    if not _is_group(message):
        return
    user = getattr(message, "from_user", None)
    if user is None or getattr(user, "is_bot", False):
        return
    text = getattr(message, "text", None)
    if not text or text.startswith("/") or is_plain_command(text):
        return
    if (
        getattr(message, "forward_origin", None)
        or getattr(message, "forward_date", None)
        or getattr(message, "via_bot", None)
    ):
        return
    replied_to = getattr(message, "reply_to_message", None)
    replied_user = getattr(replied_to, "from_user", None) if replied_to else None
    if replied_user is not None and not getattr(replied_user, "is_bot", False):
        if getattr(replied_to, "forum_topic_created", None) is None:
            return

    guess = text.strip().casefold()
    chat_id = int(message.chat.id)
    async with _lock_for(chat_id):
        game = _ACTIVE_GAMES.get(chat_id)
        if game is None or game.get("status") != "active":
            return
        if _expire_idle_game(chat_id, game):
            await reply_panel(
                message,
                rich_card(
                    "WordSeek",
                    "This puzzle expired after an hour without activity. Start a new one with <code>/wordseek</code>.",
                    "⏱️",
                ),
            )
            return
        if len(guess) != int(game["length"]) or not guess.isascii() or not guess.isalpha():
            return
        # An owner-approved word can be an answer even when absent from the
        # bundled dictionary; the actual answer must always be guessable.
        if guess != game["word"] and not is_wordseek_guess(guess, game["length"]):
            now = time.monotonic()
            if now - _INVALID_NOTICE_AT.get(chat_id, 0) >= 15:
                _INVALID_NOTICE_AT[chat_id] = now
                await reply_panel(
                    message,
                    rich_card(
                        "WordSeek",
                        f"<code>{html.escape(guess)}</code> is not in the {game['length']}-letter dictionary.",
                        "ℹ️",
                    ),
                )
            return
        if guess in game["guesses"]:
            await reply_panel(message, rich_card("WordSeek", "That word was already guessed. Try a different one.", "🔁"))
            return

        game["last_activity"] = time.monotonic()
        game["guesses"].append(guess)
        _ACTIVE_GAMES[chat_id] = game  # Refresh the bounded idle cache after a valid guess.
        if guess == game["word"]:
            game["status"] = "solved"
            _ACTIVE_GAMES.pop(chat_id, None)
            points = wordseek_points(len(game["guesses"]), len(game["hints"]))
            name = _name(user)
            progress = _CHAT_PROGRESS.setdefault(chat_id, {"wins": 0, "last_played": time.time()})
            progress["wins"] = int(progress.get("wins", 0)) + 1
            progress["last_played"] = time.time()
            _CHAT_PROGRESS[chat_id] = progress  # Refresh progression expiry after a solve.
            _LOCAL_SCORE_EVENTS.append(
                {
                    "chat_id": chat_id,
                    "user_id": int(user.id),
                    "name": name,
                    "points": points,
                    "length": int(game["length"]),
                    "ts": time.time(),
                }
            )
            if len(_LOCAL_SCORE_EVENTS) > 5000:
                del _LOCAL_SCORE_EVENTS[:1000]
            try:
                await word_game_store.record_score_event(
                    chat_id=chat_id,
                    user_id=user.id,
                    name=name,
                    points=points,
                    game="wordseek",
                    length=game["length"],
                )
            except Exception as exc:
                logger.warning("WordSeek score write failed: %s", exc)
            await reply_panel(
                message,
                _game_card(
                    game,
                    f"<b>{html.escape(name)}</b> found <b>{game['word'].upper()}</b> in "
                    f"{len(game['guesses'])} guess{'es' if len(game['guesses']) != 1 else ''} and earned "
                    f"<b>{points} points</b>. The next puzzle advances the group's difficulty after 3 and 7 solves.",
                ),
            )
            return

        if len(game["guesses"]) >= WORDSEEK_MAX_GUESSES:
            game["status"] = "ended"
            _ACTIVE_GAMES.pop(chat_id, None)
            await reply_panel(
                message,
                _game_card(game, f"No guesses left. The word was <b>{game['word'].upper()}</b>. Start again with <code>/wordseek</code>."),
            )
            return
        await reply_panel(message, _game_card(game), reply_markup=_game_keyboard(game))



async def shutdown(_client=None) -> None:
    """Discard active puzzles when the plugin is stopped; persisted scores remain intact."""
    _ACTIVE_GAMES.clear()

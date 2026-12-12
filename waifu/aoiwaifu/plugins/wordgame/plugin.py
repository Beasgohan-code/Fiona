"""Group word scramble and XO games for Nyxa."""
from __future__ import annotations

import asyncio
import html
import random
import secrets
import time

from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from aoiwaifu.unit.rich_ui import (
    edit_panel,
    pe,
    premium_button,
    reply_panel,
    rich_card,
    rich_table,
    sans_bold,
)
from aoiwaifu.unit.word_game_logic import (
    WORDGAME_ROUND_SECONDS,
    is_reserved_answer,
    new_round,
    normalize_guess,
    round_expired,
    xo_result,
)

# Rounds and scoreboards are intentionally in-memory; they reset when the bot
# restarts. Locks serialize all game actions within each chat.
XO_IDLE_SECONDS = 15 * 60
_MAX_TRACKED_CHATS = 2048
_LOCK_STRIPES = 512
_ACTIVE_ROUNDS: TTLCache[int, dict] = TTLCache(
    maxsize=_MAX_TRACKED_CHATS, ttl=WORDGAME_ROUND_SECONDS + 60
)
_MAX_SCORE_ROWS = 50_000
_SCORES: TTLCache[tuple[int, int], dict[str, object]] = TTLCache(
    maxsize=_MAX_SCORE_ROWS, ttl=30 * 24 * 60 * 60
)
_XO_GAMES: TTLCache[int, dict] = TTLCache(
    maxsize=_MAX_TRACKED_CHATS, ttl=XO_IDLE_SECONDS + 60
)
# Fixed lock striping prevents arbitrary chat IDs from growing an unbounded map.
_CHAT_LOCKS = tuple(asyncio.Lock() for _ in range(_LOCK_STRIPES))


def _chat_lock(chat_id: int) -> asyncio.Lock:
    return _CHAT_LOCKS[int(chat_id) % _LOCK_STRIPES]


def _is_group(message: Message) -> bool:
    chat = getattr(message, "chat", None)
    if chat is None:
        return False
    chat_type = getattr(chat, "type", None)
    chat_type = getattr(chat_type, "value", chat_type)
    return str(chat_type).casefold() in {"group", "supergroup"}


def _user_name(user) -> str:
    return str(getattr(user, "first_name", None) or "Player")[:48]


def _display_name(message: Message) -> str:
    user = getattr(message, "from_user", None)
    return _user_name(user) if user is not None else "Someone"


def _notice_card(text: str, emoji: str = "INFO") -> str:
    body = f"{pe(emoji)} {text}"
    return rich_card(sans_bold("WORD GAMES"), body, pe("GAMEPAD"))


def _scramble_card(round_state: dict) -> str:
    body = "\n\n".join(
        (
            f"{pe('GRID')} <b>Unscramble</b> · <code>{round_state['scrambled'].upper()}</code>",
            f"{pe('INFO')} <b>Clue</b> · {html.escape(str(round_state['clue']))}",
            f"{pe('TIMER_COOLDOWN')} <b>{WORDGAME_ROUND_SECONDS} seconds</b> · Send your answer as a normal message.",
        )
    )
    return rich_card(sans_bold("WORD SCRAMBLE"), body, pe("GAMEPAD"))


def _scores_card(scores: list[dict]) -> str:
    rows = [
        [
            f"<code>#{index}</code>",
            f"<b>{html.escape(str(score['name']))}</b>",
            f"<code>{int(score['points'])}</code>",
        ]
        for index, score in enumerate(scores[:10], 1)
    ]
    body = rich_table(("Rank", "Player", "Points"), rows)
    return rich_card(sans_bold("WORD GAME SCORES"), body, pe("TROPHY"))


def _usage() -> str:
    return (
        "Use <code>/wordgame</code> for a scramble, <code>/wordgame hint</code>, "
        "<code>/wordgame scores</code>, or <code>/wordgame xo</code> for Tic-Tac-Toe."
    )


def _new_xo_game(user) -> dict:
    return {
        "id": secrets.token_hex(4),
        "x_id": int(user.id),
        "x_name": _user_name(user),
        "o_id": None,
        "o_name": None,
        "board": [None] * 9,
        "turn": "X",
        "status": "waiting",
        "winner": None,
        "result": None,
        "updated_at": time.monotonic(),
    }


def _xo_board_html(board: list[str | None]) -> str:
    cells = []
    for index, mark in enumerate(board):
        if mark == "X":
            cells.append(pe("CROSS_BADGE", "❌"))
        elif mark == "O":
            cells.append(pe("WHITE_CIRCLE", "⭕"))
        else:
            cells.append(f"<code>{index + 1}</code>")
    return "\n".join("　".join(cells[start : start + 3]) for start in (0, 3, 6))


def _xo_card(game: dict) -> str:
    x_name = html.escape(str(game["x_name"]))
    o_name = html.escape(str(game.get("o_name") or "Open seat"))
    players = (
        f"{pe('CROSS_BADGE', '❌')} <b>{x_name}</b>"
        f"　vs　{pe('WHITE_CIRCLE', '⭕')} <b>{o_name}</b>"
    )
    board = _xo_board_html(game["board"])

    if game["status"] == "waiting":
        detail = f"{pe('USERS_GROUP')} Waiting for another player to join as O."
    elif game["status"] == "playing":
        turn_name = html.escape(str(game["x_name"] if game["turn"] == "X" else game["o_name"]))
        turn_emoji = "CROSS_BADGE" if game["turn"] == "X" else "WHITE_CIRCLE"
        detail = f"{pe('BOLT_FAST')} {pe(turn_emoji)} <b>{turn_name}'s turn</b> — tap a numbered square."
    elif game["status"] == "finished":
        if game["winner"] is None:
            detail = f"{pe('CHECK_CIRCLE')} <b>It's a draw!</b> Tap Rematch for another game."
        else:
            winner_name = html.escape(str(game["x_name"] if game["winner"] == "X" else game["o_name"]))
            detail = f"{pe('TROPHY')} <b>{winner_name} wins!</b> Tap Rematch to play again."
            if game.get("result") == "forfeit":
                detail += "\nThe other player forfeited."
    elif game["status"] == "expired":
        detail = f"{pe('TIMER_COOLDOWN')} This XO game expired after 15 minutes without activity."
    else:
        detail = f"{pe('CLOSE')} This XO game was cancelled."

    body = "\n\n".join((players, board, detail))
    return rich_card(sans_bold("XO · TIC-TAC-TOE"), body, pe("GAMEPAD"))


def _xo_keyboard(game: dict) -> InlineKeyboardMarkup | None:
    game_id = game["id"]
    if game["status"] == "waiting":
        return InlineKeyboardMarkup(
            [
                [
                    premium_button(
                        "Join as O",
                        emoji="WHITE_CIRCLE",
                        style="SUCCESS",
                        callback_data=f"wordgame:xo:{game_id}:join",
                    )
                ],
                [
                    premium_button(
                        "Cancel challenge",
                        emoji="CLOSE",
                        style="DANGER",
                        callback_data=f"wordgame:xo:{game_id}:cancel",
                    )
                ],
            ]
        )

    if game["status"] == "playing":
        buttons = []
        for start in (0, 3, 6):
            row = []
            for index in range(start, start + 3):
                mark = game["board"][index]
                row.append(
                    premium_button(
                        mark or str(index + 1),
                        emoji="CROSS_BADGE" if mark == "X" else "WHITE_CIRCLE" if mark == "O" else None,
                        style="SUCCESS" if mark else "PRIMARY",
                        callback_data=f"wordgame:xo:{game_id}:move:{index}",
                    )
                )
            buttons.append(row)
        buttons.append(
            [
                premium_button(
                    "Forfeit",
                    emoji="CLOSE",
                    style="DANGER",
                    callback_data=f"wordgame:xo:{game_id}:forfeit",
                ),
                premium_button(
                    "Stop game",
                    emoji="STOP",
                    style="PRIMARY",
                    callback_data=f"wordgame:xo:{game_id}:cancel",
                ),
            ]
        )
        return InlineKeyboardMarkup(buttons)

    if game["status"] == "finished":
        return InlineKeyboardMarkup(
            [
                [
                    premium_button(
                        "Rematch",
                        emoji="REFRESH",
                        style="SUCCESS",
                        callback_data=f"wordgame:xo:{game_id}:new",
                    )
                ]
            ]
        )
    return None


async def _xo_command(message: Message, action: str) -> None:
    user = getattr(message, "from_user", None)
    if user is None:
        await reply_panel(message, _notice_card("Start an XO game from your own group account."))
        return

    chat_id = message.chat.id
    async with _chat_lock(chat_id):
        game = _XO_GAMES.get(chat_id)
        if game and time.monotonic() - game["updated_at"] >= XO_IDLE_SECONDS:
            _XO_GAMES.pop(chat_id, None)
            game = None

        if action == "stop":
            if game is None:
                await reply_panel(message, _notice_card("There is no active XO game in this chat."))
                return
            if user.id != game["x_id"]:
                await reply_panel(message, _notice_card("Only the player who opened the XO game can stop it.", "WARNING"))
                return
            _XO_GAMES.pop(chat_id, None)
            cancelled = dict(game, status="cancelled")
            await reply_panel(message, _xo_card(cancelled))
            return

        if action != "start":
            await reply_panel(message, _notice_card("Use <code>/wordgame xo</code> or <code>/wordgame xo stop</code>."))
            return

        if game is None:
            game = _new_xo_game(user)
            _XO_GAMES[chat_id] = game
        else:
            _XO_GAMES[chat_id] = game  # Refresh the bounded idle cache.
        await reply_panel(message, _xo_card(game), reply_markup=_xo_keyboard(game))


@Client.on_message(filters.command(["wordgame"]) & filters.group)
async def wordgame_command(_, message: Message):
    """Start a scramble or XO game; guesses are normal group messages."""
    if not _is_group(message):
        return

    args = list(getattr(message, "command", []) or [])[1:]
    if args and args[0].casefold() == "xo":
        if len(args) > 2:
            await reply_panel(message, _notice_card(_usage(), "INFO"))
            return
        action = args[1].casefold() if len(args) == 2 else "start"
        await _xo_command(message, action)
        return

    chat_id = message.chat.id
    if len(args) > 1:
        await reply_panel(message, _notice_card(_usage(), "INFO"))
        return
    action = args[0].casefold() if args else "start"
    lock = _chat_lock(chat_id)

    if action == "help":
        await reply_panel(
            message,
            _notice_card(
                "Use <code>/wordgame</code> to start a scramble; send guesses as normal messages. "
                "Try <code>/wordgame hint</code> or <code>/wordgame scores</code>. "
                "For Tic-Tac-Toe, use <code>/wordgame xo</code> and tap the board.",
                "INFO",
            ),
        )
        return

    async with lock:
        now = time.monotonic()
        round_state = _ACTIVE_ROUNDS.get(chat_id)
        if round_state and round_expired(round_state, now):
            _ACTIVE_ROUNDS.pop(chat_id, None)
            round_state = None

        if action == "stop":
            if round_state is None:
                await reply_panel(message, _notice_card("There isn't an active word scramble in this chat."))
                return
            _ACTIVE_ROUNDS.pop(chat_id, None)
            await reply_panel(
                message,
                _notice_card(f"Round ended. The word was <b>{round_state['answer'].upper()}</b>.", "CLOSE"),
            )
            return

        if action == "hint":
            if round_state is None:
                await reply_panel(message, _notice_card("Start a round first with <code>/wordgame</code>.", "INFO"))
                return
            if round_state["hint_used"]:
                await reply_panel(message, _notice_card("The hint has already been revealed for this round."))
                return
            round_state["hint_used"] = True
            await reply_panel(
                message,
                _notice_card(f"First letter: <b>{round_state['answer'][0].upper()}</b>", "SEARCH"),
            )
            return

        if action == "scores":
            scores = sorted(
                (
                    score
                    for (score_chat_id, _user_id), score in _SCORES.items()
                    if score_chat_id == int(chat_id)
                ),
                key=lambda score: (
                    -int(score["points"]),
                    str(score["name"]).casefold(),
                    int(score["user_id"]),
                ),
            )
            if not scores:
                await reply_panel(message, _notice_card("No word-game scores yet in this chat. Win a round to get on the board!"))
                return
            await reply_panel(message, _scores_card(scores))
            return

        if action != "start":
            await reply_panel(message, _notice_card(_usage(), "INFO"))
            return

        if round_state is not None:
            await reply_panel(
                message,
                _notice_card("A round is already running here. Send your answer or use <code>/wordgame stop</code>.", "WARNING"),
            )
            return

        round_state = new_round(random.SystemRandom(), now)
        _ACTIVE_ROUNDS[chat_id] = round_state
        await reply_panel(message, _scramble_card(round_state))


@Client.on_message(filters.group & filters.text, group=2)
async def handle_wordgame_guess(_, message: Message):
    """Consume ordinary text guesses only while a group scramble is active."""
    if not _is_group(message):
        return
    user = getattr(message, "from_user", None)
    if user is None or getattr(user, "is_bot", False):
        return
    text = getattr(message, "text", None)
    if not text or text.startswith("/"):
        return

    guess = normalize_guess(text)
    if not guess or is_reserved_answer(guess):
        return

    chat_id = message.chat.id
    async with _chat_lock(chat_id):
        round_state = _ACTIVE_ROUNDS.get(chat_id)
        if round_state is None:
            return
        if round_expired(round_state):
            _ACTIVE_ROUNDS.pop(chat_id, None)
            await reply_panel(
                message,
                _notice_card(f"Time's up! The word was <b>{round_state['answer'].upper()}</b>. Start again with <code>/wordgame</code>.", "TIMER_COOLDOWN"),
            )
            return
        if guess != normalize_guess(round_state["answer"]):
            return

        name = _display_name(message)
        score_key = (int(chat_id), int(user.id))
        current_score = _SCORES.get(score_key, {"points": 0})
        _SCORES[score_key] = {
            "user_id": int(user.id),
            "name": name,
            "points": int(current_score.get("points", 0)) + 1,
        }
        _ACTIVE_ROUNDS.pop(chat_id, None)
        await reply_panel(
            message,
            _notice_card(
                f"<b>{html.escape(name)}</b> solved <b>{round_state['answer'].upper()}</b> and earns 1 point. "
                "Use <code>/wordgame</code> for another round.",
                "TROPHY",
            ),
        )


@Client.on_callback_query(filters.regex(r"^wordgame:xo:[a-f0-9]{8}:(join|cancel|new|forfeit|move:[0-8])$"))
async def handle_xo_callback(_, query: CallbackQuery):
    """Join and play an XO match from its inline premium-emoji board."""
    message = getattr(query, "message", None)
    user = getattr(query, "from_user", None)
    if message is None or not _is_group(message) or user is None:
        await query.answer("This XO game is only available in a group.", show_alert=True)
        return

    parts = str(query.data or "").split(":")
    if len(parts) not in {4, 5}:
        await query.answer("This game button is invalid. Start another with /wordgame xo.", show_alert=True)
        return
    chat_id = message.chat.id
    game_id = parts[2]
    action = parts[3] if len(parts) == 4 else f"{parts[3]}:{parts[4]}"

    async with _chat_lock(chat_id):
        game = _XO_GAMES.get(chat_id)
        if game is None or game["id"] != game_id:
            await query.answer("This XO game has ended. Start another with /wordgame xo.", show_alert=True)
            return
        if time.monotonic() - game["updated_at"] >= XO_IDLE_SECONDS:
            _XO_GAMES.pop(chat_id, None)
            expired = dict(game, status="expired")
            await edit_panel(message, _xo_card(expired), reply_markup=None)
            await query.answer("This XO game expired after 15 minutes without activity.", show_alert=True)
            return

        user_id = int(user.id)
        if action == "join":
            if game["status"] != "waiting":
                await query.answer("This XO game already has two players.", show_alert=True)
                return
            if user_id == game["x_id"]:
                await query.answer("Invite another player to join as O.", show_alert=True)
                return
            game["o_id"] = user_id
            game["o_name"] = _user_name(user)
            game["status"] = "playing"
            game["turn"] = "X"
            game["updated_at"] = time.monotonic()

        elif action == "cancel":
            if user_id != game["x_id"]:
                await query.answer("Only the player who opened this game can stop it.", show_alert=True)
                return
            _XO_GAMES.pop(chat_id, None)
            cancelled = dict(game, status="cancelled")
            await edit_panel(message, _xo_card(cancelled), reply_markup=None)
            await query.answer("XO game stopped.")
            return

        elif action == "new":
            if game["status"] != "finished":
                await query.answer("Finish the current game before starting a rematch.", show_alert=True)
                return
            if user_id not in {game["x_id"], game["o_id"]}:
                await query.answer("Only the two players can start a rematch.", show_alert=True)
                return
            game = _new_xo_game(user)
            _XO_GAMES[chat_id] = game

        elif action == "forfeit":
            if game["status"] != "playing":
                await query.answer("There is no active XO match to forfeit.", show_alert=True)
                return
            mark = "X" if user_id == game["x_id"] else "O" if user_id == game["o_id"] else None
            if mark is None:
                await query.answer("Only a player in this match can forfeit.", show_alert=True)
                return
            game["status"] = "finished"
            game["winner"] = "O" if mark == "X" else "X"
            game["result"] = "forfeit"
            game["updated_at"] = time.monotonic()

        elif action.startswith("move:"):
            if game["status"] != "playing":
                await query.answer("The XO board is not accepting moves right now.", show_alert=True)
                return
            mark = "X" if user_id == game["x_id"] else "O" if user_id == game["o_id"] else None
            if mark is None:
                await query.answer("Only the two players can make a move.", show_alert=True)
                return
            if mark != game["turn"]:
                await query.answer("It's the other player's turn.", show_alert=True)
                return
            cell = int(action.split(":", 1)[1])
            if game["board"][cell] is not None:
                await query.answer("That square is already taken.", show_alert=True)
                return
            game["board"][cell] = mark
            outcome = xo_result(game["board"])
            game["updated_at"] = time.monotonic()
            if outcome is not None:
                game["status"] = "finished"
                game["winner"] = None if outcome == "draw" else outcome
                game["result"] = outcome
            else:
                game["turn"] = "O" if mark == "X" else "X"

        await edit_panel(message, _xo_card(game), reply_markup=_xo_keyboard(game))
        if _XO_GAMES.get(chat_id) is game:
            _XO_GAMES[chat_id] = game  # Refresh the bounded idle cache.
        await query.answer()



async def shutdown(_client=None) -> None:
    """Drop active rounds and boards while retaining in-memory score rows if re-enabled."""
    _ACTIVE_ROUNDS.clear()
    _XO_GAMES.clear()

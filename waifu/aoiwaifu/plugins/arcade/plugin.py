"""Trivia, fair-stake mini-games, and a coin-balance leaderboard."""
from __future__ import annotations

import asyncio
import html
import logging
import secrets
import time
from cachetools import TTLCache
from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from pymongo import ReturnDocument

from aoiwaifu import user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.owner_alert import notify_owner_alert
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    reply_notice,
    reply_panel,
    rich_card,
    rich_table,
    sans_bold,
)
from aoiwaifu.unit.word_game_logic import DICE_GAME_SPECS, dice_game_success, trivia_question

logger = logging.getLogger(__name__)

TRIVIA_COOLDOWN_SECONDS = 10 * 60
TRIVIA_ROUND_SECONDS = 20
TRIVIA_REWARD = 500
MAX_BET = 100_000
COINFLIP_COOLDOWN_SECONDS = 12
DICE_COOLDOWN_SECONDS = 20
_MAX_ACTIVE_TRIVIA_GAMES = 4096
_LOCK_STRIPES = 256

# TTL and size limits bound transient state even when chat IDs/users rotate
# faster than their next command. Fixed lock stripes avoid a lock per user/game.
_TRIVIA_GAMES: TTLCache[str, dict] = TTLCache(
    maxsize=_MAX_ACTIVE_TRIVIA_GAMES, ttl=TRIVIA_ROUND_SECONDS + 60
)
_TRIVIA_RECENT: TTLCache[int, list[int]] = TTLCache(maxsize=4096, ttl=24 * 60 * 60)
_TRIVIA_TIMEOUTS: TTLCache[str, asyncio.Task] = TTLCache(
    maxsize=_MAX_ACTIVE_TRIVIA_GAMES, ttl=TRIVIA_ROUND_SECONDS + 60
)
_USER_LOCKS = tuple(asyncio.Lock() for _ in range(_LOCK_STRIPES))
_TRIVIA_LOCKS = tuple(asyncio.Lock() for _ in range(_LOCK_STRIPES))
_GAME_COOLDOWNS: TTLCache[tuple[int, str], float] = TTLCache(maxsize=50_000, ttl=60)
_RNG = secrets.SystemRandom()


def _user_lock(user_id: int) -> asyncio.Lock:
    return _USER_LOCKS[int(user_id) % _LOCK_STRIPES]


def _trivia_lock(game_id: str) -> asyncio.Lock:
    return _TRIVIA_LOCKS[int(game_id, 16) % _LOCK_STRIPES]


def _name(user) -> str:
    return str(getattr(user, "first_name", None) or "Player")[:48]


def _trivia_card(question: str, footer: str = "") -> str:
    body = f"<blockquote><b>{html.escape(question)}</b></blockquote>\n\nOnly the player who started this round can answer. Tap an option within {TRIVIA_ROUND_SECONDS} seconds."
    if footer:
        body += f"\n\n{footer}"
    return rich_card(sans_bold("TRIVIA"), body, "🧠")


def _trivia_keyboard(game_id: str, options: tuple[str, ...]) -> InlineKeyboardMarkup:
    rows = []
    for index in range(0, len(options), 2):
        row = [
            premium_button(
                options[item],
                style="PRIMARY",
                callback_data=f"arcade:trivia:{game_id}:{item}",
            )
            for item in range(index, min(index + 2, len(options)))
        ]
        rows.append(row)
    return InlineKeyboardMarkup(rows)


async def _claim_trivia_cooldown(user_id: int) -> tuple[bool, int | None]:
    """Atomically reserve a trivia attempt; return (allowed, retry seconds)."""
    now = time.time()
    cutoff = now - TRIVIA_COOLDOWN_SECONDS
    await user_collection.update_one(
        {"id": int(user_id)},
        {"$setOnInsert": {"id": int(user_id), "balance": 0}},
        upsert=True,
    )
    reserved = await user_collection.find_one_and_update(
        {
            "id": int(user_id),
            "$or": [
                {"last_trivia": {"$lte": cutoff}},
                {"last_trivia": {"$exists": False}},
            ],
        },
        {"$set": {"last_trivia": now}},
        return_document=ReturnDocument.AFTER,
    )
    if reserved:
        return True, 0
    stored = await user_collection.find_one({"id": int(user_id)}, {"last_trivia": 1}) or {}
    try:
        remaining = max(1, int(TRIVIA_COOLDOWN_SECONDS - (now - float(stored["last_trivia"]))))
    except (KeyError, TypeError, ValueError):
        # An inconsistent legacy value should not permanently lock the account.
        return True, 0
    return False, remaining


def _format_duration(seconds: int) -> str:
    minutes, remainder = divmod(max(0, int(seconds)), 60)
    return f"{minutes}m {remainder}s" if minutes else f"{remainder}s"


async def _eligible(user_id: int, message: Message) -> bool:
    try:
        blocked = await is_user_blocklisted(int(user_id))
    except Exception as exc:
        logger.warning("Arcade blocklist check failed: %s", exc)
        await reply_notice(message, "⚠️ Nyxa can't verify economy eligibility right now. Please try again shortly.")
        return False
    if blocked:
        await reply_notice(message, "🚫 Your account is not eligible for arcade rewards.")
        return False
    return True


def _clean_trivia_games(now: float) -> None:
    for game_id, game in list(_TRIVIA_GAMES.items()):
        if float(game.get("expires_at", 0)) < now - 60:
            _TRIVIA_GAMES.pop(game_id, None)
            task = _TRIVIA_TIMEOUTS.pop(game_id, None)
            if task is not None and not task.done():
                task.cancel()


async def _expire_trivia_game(game_id: str) -> None:
    try:
        await asyncio.sleep(TRIVIA_ROUND_SECONDS)
        game = _TRIVIA_GAMES.get(game_id)
        if game is None or game.get("status") != "active":
            return
        game["status"] = "expired"
        message = game.get("message")
        if message is not None:
            try:
                await edit_panel(
                    message,
                    _trivia_card(
                        game["question"],
                        f"⏰ Time is up. The correct answer was <b>{html.escape(game['options'][game['answer_index']])}</b>.",
                    ),
                    reply_markup=None,
                )
            except Exception as exc:
                logger.warning("Trivia timeout panel edit failed: %s", exc)
    except asyncio.CancelledError:
        raise
    finally:
        _TRIVIA_TIMEOUTS.pop(game_id, None)


@Client.on_message(filters.command(["trivia"]))
async def trivia_command(_, message: Message):
    """Post a private-to-the-caller 20-second inline trivia round."""
    user = getattr(message, "from_user", None)
    if user is None:
        return
    user_id = int(user.id)
    if not await _eligible(user_id, message):
        return
    try:
        allowed, remaining = await _claim_trivia_cooldown(user_id)
    except Exception as exc:
        logger.warning("Trivia cooldown store failed: %s", exc)
        await reply_notice(message, "⚠️ The trivia game is temporarily unavailable. Please try again shortly.")
        return
    if not allowed:
        await reply_panel(
            message,
            rich_card("Trivia cooldown", f"Your next question is ready in <b>{_format_duration(remaining or 0)}</b>.", "⏳"),
        )
        return

    chat_id = int(message.chat.id)
    recent = _TRIVIA_RECENT.get(chat_id, [])
    question_id, (question, options, answer_index) = trivia_question(_RNG, recent)
    _TRIVIA_RECENT[chat_id] = (recent + [question_id])[-8:]
    now = time.monotonic()
    _clean_trivia_games(now)
    game_id = secrets.token_hex(4)
    _TRIVIA_GAMES[game_id] = {
        "chat_id": chat_id,
        "user_id": user_id,
        "name": _name(user),
        "question_id": question_id,
        "question": question,
        "options": options,
        "answer_index": int(answer_index),
        "expires_at": now + TRIVIA_ROUND_SECONDS,
        "status": "active",
    }
    try:
        sent_message = await reply_panel(
            message,
            _trivia_card(question),
            reply_markup=_trivia_keyboard(game_id, options),
        )
        _TRIVIA_GAMES[game_id]["message"] = sent_message
        _TRIVIA_TIMEOUTS[game_id] = asyncio.create_task(_expire_trivia_game(game_id))
    except Exception:
        # A failed send should not burn the cooldown.
        try:
            await user_collection.update_one(
                {"id": user_id, "last_trivia": {"$gte": time.time() - 5}},
                {"$unset": {"last_trivia": ""}},
            )
        except Exception:
            logger.exception("Unable to release trivia cooldown after send failure")
        _TRIVIA_GAMES.pop(game_id, None)
        raise


@Client.on_callback_query(filters.regex(r"^arcade:trivia:[a-f0-9]{8}:[0-3]$"))
async def trivia_callback(_, query: CallbackQuery):
    """Resolve a single-answer trivia round for its owner only."""
    message = getattr(query, "message", None)
    user = getattr(query, "from_user", None)
    parts = str(getattr(query, "data", "")).split(":")
    if message is None or user is None or len(parts) != 4:
        await query.answer("This trivia button is invalid.", show_alert=True)
        return
    game_id = parts[2]
    choice = int(parts[3])
    game = _TRIVIA_GAMES.get(game_id)
    if game is None or int(message.chat.id) != int(game["chat_id"]):
        await query.answer("This trivia round has ended. Start another with /trivia.", show_alert=True)
        return
    if int(user.id) != int(game["user_id"]):
        await query.answer("This question belongs to another player.", show_alert=True)
        return

    async with _trivia_lock(game_id):
        if game.get("status") == "expired":
            await query.answer("Time is up.", show_alert=True)
            return
        if game.get("status") != "active":
            await query.answer("This question has already been answered.", show_alert=True)
            return
        if time.monotonic() >= float(game["expires_at"]):
            game["status"] = "expired"
            task = _TRIVIA_TIMEOUTS.pop(game_id, None)
            if task is not None and not task.done():
                task.cancel()
            await edit_panel(
                message,
                _trivia_card(
                    game["question"],
                    f"⏰ Time is up. The correct answer was <b>{html.escape(game['options'][game['answer_index']])}</b>.",
                ),
                reply_markup=None,
            )
            await query.answer("Time is up.", show_alert=True)
            return
        game["status"] = "answered"
        task = _TRIVIA_TIMEOUTS.pop(game_id, None)
        if task is not None and not task.done():
            task.cancel()

    correct = choice == int(game["answer_index"])
    answer = html.escape(str(game["options"][game["answer_index"]]))
    if correct:
        try:
            updated = await user_collection.find_one_and_update(
                {"id": int(user.id)},
                {"$inc": {"balance": TRIVIA_REWARD}},
                return_document=ReturnDocument.AFTER,
            )
        except Exception as exc:
            logger.warning("Trivia reward credit failed: %s", exc)
            updated = None
        if updated is None:
            try:
                await user_collection.update_one(
                    {"id": int(user.id), "last_trivia": {"$gte": time.time() - TRIVIA_COOLDOWN_SECONDS}},
                    {"$unset": {"last_trivia": ""}},
                )
            except Exception:
                logger.exception("Unable to restore trivia cooldown after credit failure")
            footer = "✅ Correct answer, but the wallet is unavailable; the reward was not credited. Your cooldown has been released."
        else:
            balance = int(updated.get("balance", 0) or 0)
            footer = (
                f"✅ Correct, <b>{html.escape(_name(user))}</b>! You earned "
                f"<b>+{TRIVIA_REWARD:,} coins</b>. Wallet: <code>{balance:,}</code>."
            )
    else:
        footer = f"❌ Not quite. The correct answer was <b>{answer}</b>."
    try:
        await edit_panel(message, _trivia_card(game["question"], footer), reply_markup=None)
    finally:
        await query.answer("Correct!" if correct else "Wrong answer.")


async def _refund_stake(user_id: int, amount: int) -> None:
    try:
        await user_collection.update_one(
            {"id": int(user_id)},
            {"$inc": {"balance": int(amount)}},
        )
    except Exception as exc:
        logger.exception("Arcade bet refund failed: user=%s amount=%s", user_id, amount)
        await notify_owner_alert(
            "arcade-refund-failed",
            "Arcade wager refund failed",
            f"user={int(user_id)} stake={int(amount)} error={type(exc).__name__}: {exc}",
        )


def _parse_stake(raw: str, balance: int | None = None) -> int | None:
    raw = str(raw or "").strip().replace(",", "")
    if raw == "*":
        if balance is None:
            return None
        return min(max(0, int(balance)), MAX_BET)
    if not raw.isascii() or not raw.isdigit() or len(raw) > 12:
        return None
    amount = int(raw)
    if amount < 1 or amount > MAX_BET:
        return None
    return amount


def _wager_usage(game: str) -> str:
    if game == "bet":
        return "Usage: <code>/bet &lt;amount|*&gt; &lt;heads|tails&gt;</code>"
    spec = DICE_GAME_SPECS[game]
    return f"Usage: <code>/{game} &lt;amount|*&gt;</code> · {spec['label']}"


async def _play_wager(client, message: Message, game: str, args: list[str]) -> None:
    user = getattr(message, "from_user", None)
    if user is None:
        return
    user_id = int(user.id)
    if not await _eligible(user_id, message):
        return
    is_coinflip = game == "bet"
    if (is_coinflip and len(args) != 2) or (not is_coinflip and len(args) != 1):
        await reply_panel(message, rich_card("Arcade wager", _wager_usage(game), "🎲"))
        return
    choice = None
    if is_coinflip:
        choice = {
            "h": "heads",
            "head": "heads",
            "heads": "heads",
            "t": "tails",
            "tail": "tails",
            "tails": "tails",
        }.get(args[1].casefold())
        if choice is None:
            await reply_panel(message, rich_card("Coin flip", "Choose <code>heads</code> or <code>tails</code>.", "🪙"))
            return
    key = (user_id, game)
    async with _user_lock(user_id):
        now = time.monotonic()
        cooldown = _GAME_COOLDOWNS.get(key, 0.0)
        cooldown_seconds = COINFLIP_COOLDOWN_SECONDS if is_coinflip else DICE_COOLDOWN_SECONDS
        if now < cooldown + cooldown_seconds:
            remaining = int(cooldown + cooldown_seconds - now + 0.999)
            await reply_notice(message, f"⏳ Try this game again in {_format_duration(remaining)}.")
            return
        try:
            await user_collection.update_one(
                {"id": user_id},
                {"$setOnInsert": {"id": user_id, "balance": 0}},
                upsert=True,
            )
            current = await user_collection.find_one({"id": user_id}, {"balance": 1}) or {}
        except Exception as exc:
            logger.warning("Arcade wallet read failed: %s", exc)
            await reply_notice(message, "⚠️ Nyxa's wallet is unavailable right now. Please try again shortly.")
            return
        amount = _parse_stake(args[0], int(current.get("balance", 0) or 0))
        if amount is None or amount <= 0:
            await reply_panel(
                message,
                rich_card(
                    "Arcade wager",
                    f"Enter a positive stake up to <code>{MAX_BET:,}</code> coins. "
                    "Use <code>*</code> to bet your balance (capped at the table limit).",
                    "⚠️",
                ),
            )
            return
        try:
            debited = await user_collection.find_one_and_update(
                {"id": user_id, "balance": {"$gte": amount}},
                {"$inc": {"balance": -amount}},
                return_document=ReturnDocument.AFTER,
            )
        except Exception as exc:
            logger.warning("Arcade stake debit failed: %s", exc)
            await reply_notice(message, "⚠️ The wager could not be placed. No coins were taken.")
            return
        if not debited:
            await reply_panel(
                message,
                rich_card("Insufficient coins", f"You need <b>{amount:,} coins</b> to place this wager.", "💰"),
            )
            return

        try:
            if is_coinflip:
                result = _RNG.choice(("heads", "tails"))
                won = result == choice
                detail = f"The coin landed on <b>{result.title()}</b>; you chose <b>{choice.title()}</b>."
            else:
                spec = DICE_GAME_SPECS[game]
                roll_message = await client.send_dice(int(message.chat.id), spec["emoji"])
                dice = getattr(roll_message, "dice", None)
                value = int(getattr(dice, "value", 0) or 0)
                if value <= 0:
                    raise RuntimeError("Telegram did not return a valid dice result")
                won = dice_game_success(game, value)
                detail = f"{spec['emoji']} <b>{spec['label']}</b> roll: <code>{value}</code>. "
                detail += f"A win requires {int(spec['hit_at'])}+ on this game."
        except Exception as exc:
            logger.warning("Arcade roll failed; refunding stake: %s", exc)
            await _refund_stake(user_id, amount)
            await reply_notice(message, "⚠️ The roll failed, so your stake was refunded. Please try again.")
            return

        payout = amount * 2 if won else 0
        if won:
            try:
                updated = await user_collection.find_one_and_update(
                    {"id": user_id},
                    {"$inc": {"balance": payout}},
                    return_document=ReturnDocument.AFTER,
                )
                if updated is None:
                    raise RuntimeError("wallet record disappeared before payout")
            except Exception as exc:
                logger.warning("Arcade payout failed; refunding stake: %s", exc)
                await _refund_stake(user_id, amount)
                await reply_notice(message, "⚠️ The payout could not be recorded. Your original stake was refunded.")
                return
            balance = int(updated.get("balance", 0) or 0)
            result_line = f"🏆 <b>You win!</b> Payout: <code>+{payout:,} coins</code> (2× stake)."
        else:
            balance = int(debited.get("balance", 0) or 0)
            result_line = f"🎲 <b>Not this time.</b> You lost <code>{amount:,} coins</code>."
        _GAME_COOLDOWNS[key] = time.monotonic()
        body = "\n\n".join(
            (
                detail,
                result_line,
                f"💰 Stake: <code>{amount:,}</code> · Wallet: <code>{balance:,}</code>",
            )
        )
        await reply_panel(message, rich_card(f"{game.title()} game", body, "🪙" if is_coinflip else "🎲"))


@Client.on_message(filters.command(["bet"]))
async def coinflip_command(client, message: Message):
    """Fair heads-or-tails wager; the chosen side is validated before debit."""
    args = list(getattr(message, "command", []) or [])[1:]
    await _play_wager(client, message, "bet", args)


@Client.on_message(filters.command(["dart", "bowl", "basket", "football"]))
async def dice_wager_command(client, message: Message):
    """Wager coins on Telegram's native darts, bowling, basketball, or football dice."""
    command = list(getattr(message, "command", []) or [])
    game = command[0].casefold() if command else ""
    if game not in DICE_GAME_SPECS:
        return
    await _play_wager(client, message, game, command[1:])


@Client.on_message(filters.command(["gametop"]))
async def game_coin_leaderboard(_, message: Message):
    """Show the top ten collectors by current coin balance."""
    try:
        cursor = user_collection.find(
            {"balance": {"$gt": 0}},
            {"id": 1, "first_name": 1, "username": 1, "balance": 1},
        ).sort("balance", -1).limit(10)
        docs = await cursor.to_list(length=10)
    except Exception as exc:
        logger.warning("Coin leaderboard read failed: %s", exc)
        await reply_notice(message, "⚠️ The coin leaderboard is unavailable right now.")
        return
    if not docs:
        await reply_panel(message, rich_card("Coin leaderboard", "No coin balances have been recorded yet.", "🏆"))
        return
    rows = []
    for rank, user in enumerate(docs, 1):
        name = html.escape(str(user.get("first_name") or user.get("username") or "Collector"))
        user_id = user.get("id")
        if user_id is not None:
            name = f'<a href="tg://user?id={int(user_id)}">{name}</a>'
        rows.append([f"<code>#{rank}</code>", name, f"<code>{int(user.get('balance', 0) or 0):,}</code>"])
    await reply_panel(message, rich_card(sans_bold("TOP COIN BALANCES"), rich_table(("Rank", "Collector", "Coins"), rows), "🏆"))


async def shutdown(_client=None) -> None:
    """Cancel trivia timers and clear transient game state during plugin shutdown."""
    tasks = list(_TRIVIA_TIMEOUTS.values())
    for task in tasks:
        if task is not None and not task.done():
            task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _TRIVIA_TIMEOUTS.clear()
    _TRIVIA_GAMES.clear()
    _TRIVIA_RECENT.clear()
    _GAME_COOLDOWNS.clear()

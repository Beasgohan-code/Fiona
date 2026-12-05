"""/flip — bet coins on a coin toss against the house.

Win pays 1.8× your bet (0.8× profit); lose and the bet is gone. The
balance check and net payout happen in one write, so a win never depends
on a second write succeeding after a debit.
"""
from __future__ import annotations

import html
import random

from pyrogram import Client, enums, filters
from pyrogram.types import Message
from pymongo import ReturnDocument

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.config import WAIFU_JACKPOT_IMAGE
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.rich_ui import (
    premium_text,
    reply_notice,
    reply_panel,
    reply_photo_panel,
    rich_card,
    rich_quote,
    sans_bold,
)

FLIP_MIN_BET = 10
FLIP_PAYOUT_PERCENT = 180  # total return on a win (0.8x profit)
_MAX_BET = (2**63 - 1) * 100 // FLIP_PAYOUT_PERCENT  # BSON int64 limit on payout

_rng = random.SystemRandom()
DUEL_IMAGE_URL = WAIFU_JACKPOT_IMAGE


async def _send_card(message, card: str, lang: str) -> None:
    """Photo-banner card with a text-panel fallback."""
    text = premium_text(tr_panel(card, lang))
    if DUEL_IMAGE_URL:
        try:
            await reply_photo_panel(
                message,
                photo=DUEL_IMAGE_URL,
                caption=text,
                parse_mode=enums.ParseMode.HTML,
            )
            return
        except Exception:
            pass
    await reply_panel(message, text, parse_mode=enums.ParseMode.HTML)


@app.on_message(filters.command(["flip"]))
async def flip_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    if await is_user_blocklisted(uid):
        return await reply_notice(message, tr("🚫 Your account is not eligible for economy rewards.", lang))

    parts = message.command or []
    try:
        bet = int(parts[1].replace(",", "")) if len(parts) == 2 else 0
    except ValueError:
        bet = 0
    multiplier = f"{FLIP_PAYOUT_PERCENT / 100:g}×"
    if not FLIP_MIN_BET <= bet <= _MAX_BET:
        body = (f"Use <code>/flip &lt;amount&gt;</code> to bet at least {FLIP_MIN_BET:,} coins on heads. "
                f"A win returns {multiplier} your bet (rounded down).")
        return await reply_panel(message, premium_text(tr_panel(rich_card("Coin flip", body, "🪙"), lang)),
                                 parse_mode=enums.ParseMode.HTML)

    win = _rng.random() < 0.5
    payout = bet * FLIP_PAYOUT_PERCENT // 100 if win else 0
    updated = await user_collection.find_one_and_update(
        {"id": uid, "balance": {"$gte": bet}},
        {"$inc": {"balance": payout - bet}},
        projection={"balance": 1}, return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        return await reply_notice(message, tr("💸 Not enough wallet coins for that bet.", lang))
    first_name = html.escape(message.from_user.first_name or "Collector")
    face = "Heads" if win else "Tails"
    balance = int(updated.get("balance") or 0)

    if win:
        outcome = (
            f"🎉 <b>{first_name}, you called it!</b>\n"
            f"🏆 <b>Payout:</b> <code>{payout:,} coins</code> <i>({multiplier}; +{payout - bet:,} net)</i>"
        )
    else:
        outcome = (
            f"💫 <b>{first_name}, so close!</b>\n"
            f"💸 <b>Lost:</b> <code>-{bet:,} coins</code>"
        )
    body = "\n\n".join((
        rich_quote(f"🪙 The coin landed on <b>{face}</b>!"),
        f"<b>{sans_bold('BET')}</b>  <code>{bet:,}</code>",
        outcome,
        f"💰 Wallet: <code>{balance:,}</code>",
        f"<i>Win pays {multiplier} your bet · min bet {FLIP_MIN_BET:,} coins</i>",
    ))
    await _send_card(message, rich_card(sans_bold("COIN FLIP"), body, "🪙"), lang)

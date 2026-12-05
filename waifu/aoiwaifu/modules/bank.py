"""/bank — 5% simple interest per UTC day on banked coins."""
from __future__ import annotations

from datetime import date, datetime, timezone

from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardMarkup, Message
from pymongo import ReturnDocument

from aoiwaifu import app, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.rich_ui import edit_panel, premium_button, premium_text, reply_notice, reply_panel, rich_card

BANK_DAILY_PERCENT = 5
BANK_AMOUNTS = (100, 500)
_BANK_FIELDS = ("bank_balance", "bank_accrual_date", "bank_interest_units", "bank_last_interest")
_BANK_PROJECTION = {"balance": 1, **dict.fromkeys(_BANK_FIELDS, 1)}


def _bank_today() -> date:
    return datetime.now(timezone.utc).date()


def _interest_units(user: dict, today: date) -> int:
    """Accrue in hundredths of a coin so small deposits don't lose fractions."""
    units = int(user.get("bank_interest_units") or 0)
    try:
        accrued_through = date.fromisoformat(user.get("bank_accrual_date"))
    except (TypeError, ValueError):
        return units  # New account: nothing earned for previous days.
    days = max(0, (today - accrued_through).days)
    return units + days * int(user.get("bank_balance") or 0) * BANK_DAILY_PERCENT


def _claimable(user: dict, today: date, units: int) -> int:
    last_claim = user.get("bank_last_interest")
    return 0 if last_claim and last_claim >= today.isoformat() else units // 100


def _bank_keyboard(uid: int, claimable: int):
    rows = []
    for action, title in (("dep", "Deposit"), ("wd", "Withdraw")):
        rows.append([
            premium_button(f"{title} {amount:,}", emoji="COIN", style="PRIMARY", callback_data=f"bank:{uid}:{action}:{amount}")
            for amount in BANK_AMOUNTS
        ])
        rows.append([premium_button(f"{title} all", emoji="COIN", style="PRIMARY", callback_data=f"bank:{uid}:{action}:all")])
    if claimable:
        rows.append([premium_button(f"Claim +{claimable:,} interest", emoji="GIFT", style="SUCCESS", callback_data=f"bank:{uid}:claim:now")])
    return InlineKeyboardMarkup(rows)


def _bank_panel(user: dict, uid: int, today: date, lang: str):
    wallet = int(user.get("balance") or 0)
    bank = int(user.get("bank_balance") or 0)
    claimable = _claimable(user, today, _interest_units(user, today))
    if claimable:
        interest = f"📈 Claimable interest: <b>+{claimable:,} coins</b>"
    elif user.get("bank_last_interest") == today.isoformat():
        interest = "✅ Interest already claimed today."
    else:
        interest = "📈 No whole coins of interest to claim yet."
    body = (
        f"👛 Wallet: <code>{wallet:,}</code>\n🏦 Banked: <code>{bank:,}</code>\n\n{interest}\n"
        f"<i>Earn {BANK_DAILY_PERCENT}% on banked coins at UTC midnight. Interest can be claimed once per day.</i>"
    )
    return premium_text(tr_panel(rich_card("Nyxa Bank", body, "🏦"), lang)), _bank_keyboard(uid, claimable)


@app.on_message(filters.command("bank"))
async def bank_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    if await is_user_blocklisted(uid):
        return await reply_notice(message, tr("🚫 Your account cannot use the bank.", lang))
    user = await user_collection.find_one({"id": uid}, _BANK_PROJECTION) or {}
    card, keyboard = _bank_panel(user, uid, _bank_today(), lang)
    await reply_panel(message, card, reply_markup=keyboard, parse_mode=enums.ParseMode.HTML)


@app.on_callback_query(filters.regex(r"^bank:([0-9]+):(dep|wd|claim):(100|500|all|now)$"))
async def bank_callback(client: Client, callback_query):
    if not callback_query.from_user or not callback_query.message:
        return
    owner, action, arg = callback_query.matches[0].groups()
    lang = await get_effective_lang(callback_query)
    uid = int(callback_query.from_user.id)
    if str(uid) != owner:
        return await callback_query.answer(tr("This bank card belongs to someone else. Open /bank to use your own.", lang), show_alert=True)
    if await is_user_blocklisted(uid):
        return await callback_query.answer(tr("Your account cannot use the bank.", lang), show_alert=True)
    if (action == "claim") != (arg == "now"):
        return await callback_query.answer(tr("Invalid bank action.", lang), show_alert=True)

    user = await user_collection.find_one({"id": uid}, _BANK_PROJECTION)
    if not user:
        return await callback_query.answer(tr("No coins available to move or claim.", lang), show_alert=True)
    today = _bank_today()
    today_str = today.isoformat()
    old_bank = int(user.get("bank_balance") or 0)
    units = _interest_units(user, today)
    # Settle interest on the OLD balance before moving coins. Compare the
    # bank snapshot so overlapping deposits, withdrawals or claims can't use
    # the same accrual twice. Wallet debits also require sufficient funds.
    gate = {"_id": user["_id"], **{field: user.get(field) for field in _BANK_FIELDS}}
    changes = {"bank_accrual_date": today_str, "bank_interest_units": units}
    if action == "claim":
        amount = _claimable(user, today, units)
        if not amount:
            return await callback_query.answer(tr("No interest to claim yet.", lang), show_alert=True)
        changes.update(bank_interest_units=units - amount * 100, bank_last_interest=today_str)
        wallet_change = amount
        outcome = f"+{amount:,} interest claimed."
    else:
        available = int(user.get("balance") or 0) if action == "dep" else old_bank
        amount = available if arg == "all" else int(arg)
        if not 0 < amount <= available:
            source = "wallet" if action == "dep" else "bank"
            return await callback_query.answer(tr(f"Not enough coins in your {source}.", lang), show_alert=True)
        if action == "dep":
            gate["balance"] = {"$gte": amount}
            wallet_change = -amount
            outcome = f"Deposited {amount:,} coins."
        else:
            wallet_change = amount
            outcome = f"Withdrew {amount:,} coins."
        changes["bank_balance"] = old_bank - wallet_change

    updated = await user_collection.find_one_and_update(
        gate, {"$set": changes, "$inc": {"balance": wallet_change}},
        projection=_BANK_PROJECTION, return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        return await callback_query.answer(tr("Your balance changed. Try again or reopen /bank.", lang), show_alert=True)
    await callback_query.answer(tr(outcome, lang))
    card, keyboard = _bank_panel(updated, uid, today, lang)
    await edit_panel(callback_query.message, card, reply_markup=keyboard)

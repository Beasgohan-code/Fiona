"""Telegram Stars (⭐ / XTR) purchase flow for Nyxa Premium.

Nyxa is a Pyrogram-native bot — pyrogram is the single MTProto receiver, so
the whole flow lives here:

- ``/buypremium`` — opens a tier-picker card.
- ``premium_buy:<tier>`` callback — sends a real Telegram Stars invoice
  (``send_invoice`` with currency ``XTR`` and payload ``nyxa_premium:<tier>``).
- ``on_pre_checkout_query`` — validates the payload, the currency and the
  exact tier price, then approves (or declines) the checkout.
- ``filters.successful_payment`` — a payment message lands, we stack
  ``premium_tiers.PURCHASE_DAYS`` onto the member's term (keeping the higher
  tier) and confirm with a panel card.

Terms stack: buying while active extends the current membership instead of
replacing it, and a cheaper purchase never demotes a higher active tier.
"""

from datetime import timedelta
import html
import logging

from pyrogram import enums, filters
from pyrogram.types import InlineKeyboardMarkup, LabeledPrice, Message

from aoiwaifu import app
from aoiwaifu.unit import premium_tiers, store_db
from aoiwaifu.unit.rich_ui import (
    premium_button,
    reply_panel,
    rich_card,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr_panel
from aoiwaifu.unit.owner_alert import notify_owner_alert

logger = logging.getLogger(__name__)


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _picker_card() -> str:
    lines = [
        "Pick a tier — Telegram opens its ⭐ payment sheet for you. "
        f"Every tier runs {premium_tiers.PURCHASE_DAYS} days and extends your active term.",
        "Higher tier is kept; you never get demoted.",
        "",
        premium_tiers.price_lines(),
        "",
        "<b>Included in every tier</b>",
        "🎁 <b>Free store items</b> — market purchases cost 0 coins",
        "",
        "<i>Payments are processed by Telegram in ⭐ Stars. "
        "Ask the owner for owner-granted time instead, or use /pinfo to view your membership.</i>",
    ]
    return rich_card("Nyxa Premium", "\n".join(lines), "👑")


def _picker_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for key in premium_tiers.TIER_ORDER:
        spec = premium_tiers.TIERS[key]
        rows.append([
            premium_button(
                f"{spec['glyph']} {spec['label']} · {spec['stars']} ⭐",
                emoji="STAR",
                style="PRIMARY",
                callback_data=f"premium_buy:{key}",
            )
        ])
    return InlineKeyboardMarkup(rows)


@app.on_message(filters.command("buypremium"))
async def buy_premium_command(client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    await reply_panel(
        message,
        tr_panel(_picker_card(), lang),
        reply_markup=_picker_keyboard(),
        parse_mode=enums.ParseMode.HTML,
    )


@app.on_callback_query(filters.regex(r"^premium_buy:([a-z]+)$"))
async def premium_buy_callback(client, callback_query):
    tier = premium_tiers.normalize_tier(callback_query.matches[0].group(1)) if callback_query.matches else None
    if not tier:
        await callback_query.answer("❌ Unknown tier", show_alert=True)
        return
    spec = premium_tiers.TIERS[tier]
    boost = int(spec["coin_boost"] * 100)
    description = (
        f"{premium_tiers.PURCHASE_DAYS} days of {spec['label']} Premium: "
        f"{spec['claims']}× daily claims, high-rarity claims only with a {spec['odds']:g}× "
        f"extra weight inside that pool, free store items, +{boost}% spin & weekly coins."
    )
    try:
        await client.send_invoice(
            chat_id=callback_query.message.chat.id,
            title=f"{spec['label']} Nyxa Premium",
            description=description,
            payload=f"{premium_tiers.PAYLOAD_PREFIX}{tier}",
            currency="XTR",
            prices=[
                LabeledPrice(
                    f"{spec['label']} Premium · {premium_tiers.PURCHASE_DAYS} days",
                    int(spec["stars"]),
                )
            ],
            provider_token="",
        )
    except Exception as exc:
        logger.warning("buypremium send_invoice failed (%s): %s", tier, exc)
        await callback_query.answer("❌ Couldn't open the payment sheet. Try again later.", show_alert=True)
        return
    await callback_query.answer(f"Opening checkout for {spec['label']}…", show_alert=False)


@app.on_pre_checkout_query()
async def premium_pre_checkout(client, query):
    """Approve only our own invoices, at the exact tier price, in XTR."""
    try:
        tier = premium_tiers.parse_payload(getattr(query, "invoice_payload", ""))
        currency = getattr(query, "currency", None)
        amount = int(getattr(query, "total_amount", 0) or 0)
        expected = premium_tiers.tier_price(tier) if tier else None
        if tier and currency == "XTR" and amount == expected:
            await client.answer_pre_checkout_query(query.id, ok=True)
            return
        reason = "Unknown premium invoice."
        if tier and currency != "XTR":
            reason = "This invoice is not payable in Telegram Stars."
        elif tier:
            reason = "Invoice amount did not match the tier price."
        logger.warning(
            "buypremium pre-checkout declined: tier=%s currency=%s amount=%s (payload=%r)",
            tier, currency, amount, getattr(query, "invoice_payload", None),
        )
        await client.answer_pre_checkout_query(query.id, ok=False, error_message=reason)
    except Exception as exc:  # never leave a checkout hanging open
        logger.warning("buypremium pre-checkout error: %s", exc)
        try:
            await client.answer_pre_checkout_query(
                query.id, ok=False, error_message="Something went wrong — please try again."
            )
        except Exception:
            pass


@app.on_message(filters.successful_payment)
async def premium_payment_received(client, message: Message):
    payment = getattr(message, "successful_payment", None)
    if not payment:
        return
    tier = premium_tiers.parse_payload(getattr(payment, "invoice_payload", ""))
    if not tier:
        return  # not ours (e.g. some other XTR purchase on this bot)
    if not message.from_user:
        logger.warning("buypremium successful_payment without payer (payload=%r)", payment.invoice_payload)
        return

    payer_id = int(message.from_user.id)
    charge_id = str(getattr(payment, "telegram_payment_charge_id", "") or "").strip()
    currency = str(getattr(payment, "currency", "") or "")
    amount = int(getattr(payment, "total_amount", 0) or 0)
    expected_amount = premium_tiers.tier_price(tier)
    if currency != "XTR" or amount != expected_amount:
        logger.critical(
            "buypremium paid update failed validation: user=%s tier=%s currency=%s amount=%s",
            payer_id,
            tier,
            currency,
            amount,
        )
        try:
            await notify_owner_alert(
                f"premium_payment_invalid:{charge_id or message.id}",
                "⭐ Premium payment needs review",
                f"User <code>{payer_id}</code> sent a successful-payment update that did not match "
                f"the {premium_tiers.tier_label(tier)} price ({amount} { _esc(currency) }).",
            )
        except Exception:
            pass
        return
    # Telegram supplies a unique Stars charge ID. A message identity is a
    # deterministic retry key for older client payloads that omit it.
    payment_id = charge_id or f"telegram-message:{message.chat.id}:{message.id}"
    try:
        new_until = await store_db.grant_premium(
            payer_id,
            timedelta(days=premium_tiers.PURCHASE_DAYS),
            tier=tier,
            payment_id=payment_id,
            payment_metadata={
                "telegram_payment_charge_id": charge_id or None,
                "provider_payment_charge_id": getattr(payment, "provider_payment_charge_id", None),
                "currency": currency,
                "total_amount": amount,
                "invoice_payload": str(getattr(payment, "invoice_payload", "") or ""),
            },
        )
    except Exception as exc:
        # Never swallow a paid receipt — alert the owner to grant by hand.
        logger.critical("buypremium PAID but grant failed: user=%s tier=%s err=%s", payer_id, tier, exc)
        try:
            await notify_owner_alert(
                f"premium_grant_failed:{getattr(payment, 'telegram_payment_charge_id', None) or payer_id}",
                "⭐ Premium grant FAILED",
                f"User <code>{payer_id}</code> paid for {tier} but the grant errored: {_esc(exc)}",
            )
        except Exception:
            pass
        return

    active_tier = await store_db.get_premium_tier(payer_id) or tier
    logger.info("buypremium granted: user=%s tier=%s charge=%s until=%s", payer_id, active_tier, charge_id, new_until)

    spec = premium_tiers.TIERS[active_tier]
    card = rich_card(
        "Premium activated",
        (
            f"👑 <b>{premium_tiers.full_name(active_tier)}</b> is live!\n\n"
            f"📅 <b>Valid until</b> · <code>{new_until:%Y-%m-%d %H:%M} UTC</code>\n"
            f"🧾 <b>Charge</b> · <code>{_esc(charge_id or 'n/a')}</code>\n\n"
            f"💎 <b>Your perks</b>\n{premium_tiers.perk_lines(active_tier)}\n\n"
            "Use <code>/pinfo</code> any time to check your membership."
        ),
        "👑",
    )
    try:
        lang = await get_effective_lang(message)
        await reply_panel(message, tr_panel(card, lang), parse_mode=enums.ParseMode.HTML)
    except Exception:
        try:
            await client.send_message(
                message.chat.id,
                premium_tiers.full_name(active_tier) + " activated! /pinfo for details.",
            )
        except Exception:
            pass

    try:
        await notify_owner_alert(
            f"premium_purchase:{charge_id or payer_id}",
            f"⭐ {premium_tiers.tier_label(tier)} purchased",
            f"User <code>{payer_id}</code> bought {premium_tiers.full_name(tier)} "
            f"for <b>{amount} ⭐</b>.\nExpires: <code>{new_until:%Y-%m-%d %H:%M} UTC</code>",
        )
    except Exception:
        pass

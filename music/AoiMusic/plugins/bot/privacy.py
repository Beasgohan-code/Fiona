"""Privacy information and owner-controlled deletion of personal Nyxa data."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from pyrogram import filters
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

import config
from AoiMusic import app
from AoiMusic.core.mongo import mongodb as music_db
from aoiwaifu import (
    db as collection_db,
    user_collection,
    user_inventory_collection,
    premium_users_collection,
    premium_payments_collection,
    store_cooldowns_collection,
)
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.rich_ui import (
    edit_panel,
    premium_button,
    premium_text,
    reply_panel,
    rich_card,
)

logger = logging.getLogger(__name__)


def _private_owner(query: CallbackQuery, expected_id: int | None = None) -> bool:
    message = getattr(query, "message", None)
    chat = getattr(message, "chat", None)
    user = getattr(query, "from_user", None)
    if not (chat and user and int(chat.id) == int(user.id) and str(chat.type).lower().endswith("private")):
        return False
    return expected_id is None or int(user.id) == int(expected_id)


def _privacy_text(lang: str) -> str:
    return rich_card(
        "Nyxa privacy & your data",
        "Nyxa stores the account profile, collection and wallet, premium status and Stars receipt reference, referrals and completed trades, language preferences, and personal music statistics needed to provide its features. Group playback totals and group settings are separate.\n\n"
        "The private deletion control removes your Nyxa profile, wallet, collection, premium/inventory and stored Stars receipt references, referral and trade history, language preferences, and personal music statistics. This cannot be undone. Telegram retains its own payment records.\n\n"
        "Pending payments and character swaps are recovered, settled, or cancelled before deletion. Group-level moderation/security records and messages already delivered to Telegram groups or support channels are not removed here.",
        "🔒",
    )


def _privacy_keyboard(user_id: int | None = None) -> InlineKeyboardMarkup | None:
    rows = []
    policy_url = str(getattr(config, "PRIVACY_LINK", "") or "").strip()
    support_url = str(getattr(config, "SUPPORT_GROUP", "") or "").strip()
    if policy_url:
        rows.append([premium_button("Privacy policy", emoji="LOCK", style="PRIMARY", url=policy_url)])
    if support_url:
        rows.append([premium_button("Privacy support", emoji="CHAT_BUBBLE", style="PRIMARY", url=support_url)])
    if user_id is not None:
        rows.append([
            premium_button(
                "Delete my Nyxa data",
                emoji="TRASH_DELETE",
                style="DANGER",
                callback_data=f"privacy:delete:start:{int(user_id)}",
            )
        ])
        rows.append([
            premium_button("Nyxa home", emoji="BACK_ARROW", style="PRIMARY", callback_data="nyxa:home:home")
        ])
    return InlineKeyboardMarkup(rows) if rows else None


async def render_privacy_controls(message, user_id: int, lang: str) -> bool:
    return await edit_panel(
        message,
        premium_text(tr(_privacy_text(lang), lang)),
        reply_markup=_privacy_keyboard(user_id),
    )


@app.on_message(filters.command("privacy"))
async def privacy(client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message, user_id=message.from_user.id)
    is_private = bool(
        getattr(message.chat, "type", None)
        and str(message.chat.type).lower().endswith("private")
    )
    await reply_panel(
        message,
        premium_text(tr(_privacy_text(lang), lang)),
        reply_markup=_privacy_keyboard(int(message.from_user.id) if is_private else None),
    )


async def _prepare_personal_deletion(user_id: int) -> None:
    """Finish/cancel durable operations before removing account data."""
    from aoiwaifu.unit.economy import recover_wallet_operations, wallet_transfers
    from aoiwaifu.unit.store_db import recover_premium_payments
    from aoiwaifu.modules import trade as trade_module
    from aoiwaifu.modules.referral import recover_pending_referral_rewards

    await recover_wallet_operations()
    await recover_premium_payments()
    await recover_pending_referral_rewards()
    pending_transfers = await wallet_transfers.find(
        {
            "status": "pending",
            "$or": [{"sender_id": int(user_id)}, {"recipient_id": int(user_id)}],
        }
    ).to_list(length=100)
    for transfer in pending_transfers:
        await asyncio.sleep(0)  # yield between recovery records
        from aoiwaifu.unit.economy import settle_wallet_transfer

        await settle_wallet_transfer(str(transfer["_id"]))
    pending_transfers = await wallet_transfers.find(
        {
            "status": "pending",
            "$or": [{"sender_id": int(user_id)}, {"recipient_id": int(user_id)}],
        }
    ).to_list(length=100)
    if pending_transfers:
        raise RuntimeError("wallet_transfer_pending")

    await trade_module.recover_trade_operations()
    active = await trade_module.trade_operations.find(
        {
            "status": {"$in": ["pending", "settling"]},
            "$or": [{"sender_id": int(user_id)}, {"receiver_id": int(user_id)}],
        }
    ).to_list(length=100)
    for operation in active:
        if operation.get("status") == "pending":
            now = datetime.now(timezone.utc)
            cancelled = await trade_module.trade_operations.update_one(
                {"_id": operation["_id"], "status": "pending"},
                {
                    "$set": {
                        "status": "cancelled",
                        "reason": "privacy_deletion",
                        "completed_at": now,
                        "purge_at": now + timedelta(days=30),
                    },
                    "$unset": {
                        "sender_before": "",
                        "sender_after": "",
                        "receiver_before": "",
                        "receiver_after": "",
                        "offered_character": "",
                        "requested_character": "",
                        "settlement_started_at": "",
                    },
                },
            )
            if cancelled.matched_count:
                await trade_module._clear_trade_markers(
                    str(operation["_id"]),
                    int(operation["sender_id"]),
                    int(operation["receiver_id"]),
                )
                trade_module._release_local_trade(str(operation["_id"]), operation)
        else:
            try:
                await trade_module._settle_trade(str(operation["_id"]))
            except Exception:
                logger.warning("Trade %s could not settle before privacy deletion.", operation.get("_id"), exc_info=True)
    active = await trade_module.trade_operations.find(
        {
            "status": "settling",
            "$or": [{"sender_id": int(user_id)}, {"receiver_id": int(user_id)}],
        }
    ).to_list(length=100)
    if active:
        raise RuntimeError("trade_settlement_pending")

    pending_payments = await premium_payments_collection.find(
        {"status": "pending", "user_id": int(user_id)}
    ).to_list(length=100)
    if pending_payments:
        raise RuntimeError("premium_payment_pending")

    wallet_operations = await collection_db["wallet_operations"].find(
        {"status": "pending", "user_id": int(user_id)}
    ).to_list(length=100)
    if wallet_operations:
        raise RuntimeError("wallet_reward_pending")


async def delete_user_data(user_id: int) -> None:
    """Idempotently delete personal records across Nyxa's music and collection DBs."""
    uid = int(user_id)
    await _prepare_personal_deletion(uid)

    # Collection wallet/profile, store and premium state.
    await user_collection.update_many(
        {"referral_history.user_id": uid},
        {"$pull": {"referral_history": {"user_id": uid}}},
    )
    await user_collection.update_many(
        {"referred_by": uid},
        {"$unset": {"referred_by": "", "referred_by_name": "", "referred_at": ""}},
    )
    await user_collection.delete_one({"id": uid})
    await user_inventory_collection.delete_many({"user_id": uid})
    await premium_users_collection.delete_one({"user_id": uid})
    await premium_payments_collection.delete_many({"user_id": uid})
    await store_cooldowns_collection.delete_many({"user_id": uid})
    await collection_db["referrals"].delete_many(
        {"$or": [{"referrer_id": uid}, {"referred_id": uid}]}
    )
    await collection_db["trade_log"].delete_many(
        {"$or": [{"sender_id": uid}, {"receiver_id": uid}]}
    )
    await collection_db["trade_operations"].delete_many(
        {"$or": [{"sender_id": uid}, {"receiver_id": uid}]}
    )
    await collection_db["wallet_operations"].delete_many({"user_id": uid})
    await collection_db["wallet_transfers"].delete_many(
        {"$or": [{"sender_id": uid}, {"recipient_id": uid}]}
    )

    # Personal music account registry, language, and per-user top-track stats.
    await music_db.tgusersdb.delete_one({"user_id": uid})
    await music_db.userstats.delete_one({"chat_id": uid})
    await music_db.language.delete_one({"chat_id": uid})
    try:
        from AoiMusic.utils.database import mongodatabase

        mongodatabase._served_users_cache.discard(uid)
    except Exception:
        pass
    try:
        music_config = __import__("config")
        for name in ("userstats",):
            stats = getattr(music_config, name, None)
            if isinstance(stats, dict):
                stats.pop(uid, None)
                stats.pop(str(uid), None)
    except Exception:
        pass

    # Remove user-specific group moderation references. Group settings remain.
    await music_db.mgmt_warns.delete_many({"user_id": uid})
    await music_db.mgmt_approve.update_many(
        {"users": uid}, {"$pull": {"users": uid}}
    )
    try:
        from AoiMusic.utils.manage_db import _APPROVED_CACHE

        for users in _APPROVED_CACHE.values():
            users.discard(uid)
    except Exception:
        pass

    # Ephemeral caches contain only local copies of the removed profile.
    try:
        import aoiwaifu.unit.aoi_inline as inline_store

        cache = getattr(inline_store, "user_collection_cache", None)
        if isinstance(cache, dict):
            cache.pop(uid, None)
            cache.pop(str(uid), None)
    except Exception:
        pass


@app.on_callback_query(filters.regex(r"^privacy:delete:(start|confirm|cancel):(\d+)$"))
async def privacy_delete_callback(client, query: CallbackQuery):
    action, raw_uid = query.matches[0].groups()
    uid = int(raw_uid)
    lang = await get_effective_lang(query, user_id=uid)
    if not _private_owner(query, uid):
        return await query.answer(tr("Only the account owner can use this privacy control.", lang), show_alert=True)

    if action == "cancel":
        await render_privacy_controls(query.message, uid, lang)
        return await query.answer(tr("Deletion cancelled. No data was removed.", lang))
    if action == "start":
        keyboard = InlineKeyboardMarkup(
            [[
                premium_button(
                    "Permanently delete my data",
                    emoji="TRASH_DELETE",
                    style="DANGER",
                    callback_data=f"privacy:delete:confirm:{uid}",
                ),
                premium_button("Cancel", emoji="CLOSE", style="PRIMARY", callback_data=f"privacy:delete:cancel:{uid}"),
            ]]
        )
        await edit_panel(
            query.message,
            premium_text(rich_card(
                "Confirm permanent deletion",
                "This removes your Nyxa collection profile, wallet and personal preferences, plus personal music, referral and trade records. Completed payments, swaps or other in-flight operations are handled first. This action cannot be undone.",
                "⚠️",
            )),
            reply_markup=keyboard,
        )
        return await query.answer(tr("Please confirm to continue.", lang), show_alert=True)

    try:
        await delete_user_data(uid)
    except RuntimeError as exc:
        reason = str(exc)
        if reason == "trade_settlement_pending":
            note = "A character trade is still settling. Your data was not deleted; wait briefly and try again."
        elif reason == "premium_payment_pending":
            note = "A Premium payment is still being applied. Your data was not deleted; wait briefly and try again."
        elif reason == "wallet_transfer_pending":
            note = "A wallet payment is still settling. Your data was not deleted; wait briefly and try again."
        else:
            note = "A reward is still being secured. Your data was not deleted; wait briefly and try again."
        await query.answer(tr(note, lang), show_alert=True)
        return
    except Exception as exc:
        logger.warning("Privacy deletion for user %s was incomplete (%s).", uid, type(exc).__name__, exc_info=True)
        return await query.answer(
            tr("Deletion was interrupted because storage is unavailable. Some records may already have been removed; retry from /privacy to finish the idempotent cleanup.", lang),
            show_alert=True,
        )

    await query.answer(tr("Your personal Nyxa data was deleted.", lang), show_alert=True)
    await edit_panel(
        query.message,
        premium_text(rich_card(
            "Personal data deleted",
            "Your Nyxa profile, wallet, collection, personal music statistics, language preference, referral records, and completed-trade history have been removed. You can use /start again to begin with a new profile.",
            "✅",
        )),
        reply_markup=InlineKeyboardMarkup([[
            premium_button("Open Nyxa home", emoji="BOT", style="PRIMARY", callback_data="nyxa:home:home")
        ]]),
    )

"""Bio bonus (/bio): one-time +8 Stars and +20,000 coins for adding @<bot> to your Telegram bio.

The bot can read the bio of the user it serves via get_chat (the same call this
codebase uses for its Bio-Link Guard). The reward is claimed atomically — the
``bio_bonus_claimed`` flag is set in the same write that credits the Stars, so
re-running /bio or racing taps can never pay twice.
"""

import logging
from datetime import datetime

from pyrogram import filters, enums

from aoiwaifu import app, user_collection
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr
from aoiwaifu.unit.rich_ui import premium_text, reply_notice, reply_panel, rich_card, rich_quote

logger = logging.getLogger(__name__)

BIO_BONUS_STARS = 8
BIO_BONUS_COINS = 20_000


def _mentions_bot(bio: str, username: str) -> bool:
    """True when the bio links the bot: @handle, t.me/handle or telegram.me/handle."""
    if not bio or not username:
        return False
    bio_l = bio.lower()
    handle = username.lower().lstrip("@")
    return any(
        needle in bio_l
        for needle in (f"@{handle}", f"t.me/{handle}", f"telegram.me/{handle}")
    )


def bio_bonus_card(username: str) -> str:
    """Shared card for the /bio bonus, used by /bio and the wallet button.

    Plain Telegram HTML only — a normal <blockquote> with no escaping, so
    the steps render exactly as written.
    """
    steps = (
        "<b>1.</b>  Open Telegram → Settings → Edit Profile → Bio\n"
        f"<b>2.</b>  Add @{username} and save it\n"
        "<b>3.</b>  Run /bio to claim your reward"
    )
    return (
        "<b>💫 BIO BONUS</b>\n"
        "<i>Shout out Nyxa in your bio and grab a one-time reward.</i>\n"
        f"<blockquote>{steps}</blockquote>\n"
        f"🎁 <b>Reward</b> — <code>+{BIO_BONUS_STARS} ⭐ Stars</code> + <code>+{BIO_BONUS_COINS:,}</code> coins\n"
        "<i>One claim per account — we verify your bio automatically.</i>"
    )


async def _get_bot_username(client) -> str:
    me = getattr(client, "me", None)
    if me and getattr(me, "username", None):
        return me.username
    try:
        me = await client.get_me()
        return getattr(me, "username", "") or ""
    except Exception as exc:
        logger.warning("Could not resolve bot username: %s", exc)
        return ""


async def _fetch_bio(client, user_id: int):
    """Return the user's bio, or None when it cannot be read."""
    try:
        chat = await client.get_chat(user_id)
        return getattr(chat, "bio", "") or ""
    except Exception as exc:
        logger.warning("Bio fetch failed for %s: %s", user_id, exc)
        return None


@app.on_message(filters.command(["bio", "biobonus"]))
async def bio_bonus_command(client, message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    user_id = message.from_user.id
    username = await _get_bot_username(client)
    if not username:
        return await reply_notice(message, tr("The bio bonus is unavailable until the bot username is configured.", lang))
    bio = await _fetch_bio(client, user_id)
    if bio is None:
        return await reply_notice(message, tr("⚠️ Couldn't read your Telegram bio right now. Please try again in a moment.", lang))

    if not _mentions_bot(bio, username):
        return await reply_panel(
            message,
            premium_text(tr(bio_bonus_card(username), lang)),
            parse_mode=enums.ParseMode.HTML,
        )

    now = datetime.utcnow()
    claim = await user_collection.update_one(
        {"id": user_id, "bio_bonus_claimed": {"$ne": True}},
        {"$set": {"bio_bonus_claimed": True, "bio_bonus_at": now},
         "$inc": {"tokens": BIO_BONUS_STARS, "balance": BIO_BONUS_COINS}},
    )
    granted = bool(claim.matched_count)
    if not granted:
        existing = await user_collection.find_one({"id": user_id}, {"id": 1})
        if existing:
            granted = None  # already claimed
        else:
            upsert = await user_collection.update_one(
                {"id": user_id},
                {
                    "$setOnInsert": {
                        "id": user_id,
                        "username": message.from_user.username,
                        "first_name": message.from_user.first_name,
                        "bio_bonus_claimed": True,
                        "bio_bonus_at": now,
                    },
                    "$inc": {"tokens": BIO_BONUS_STARS, "balance": BIO_BONUS_COINS},
                },
                upsert=True,
            )
            # Only our own insert counts; matching a concurrent creator does not.
            granted = upsert.upserted_id is not None

    if granted:
        body = (
            f"🎉 <b>Thanks for the shout-out!</b>\n\n"
            f"⭐ <b>+{BIO_BONUS_STARS} Stars</b>\n"
            f"💰 <b>+{BIO_BONUS_COINS:,} Coins</b>\n"
            f"added to your wallet.\n"
            f"<i>Check it with /balance — Stars convert to coins with /exchange (minimum 100 ⭐).</i>"
        )
        card = rich_card("Bio bonus claimed", rich_quote(tr(body, lang)), "💫")
    else:
        body = (
            f"Your <b>+{BIO_BONUS_STARS} ⭐ Stars and +{BIO_BONUS_COINS:,} coins</b> bio bonus is already active — "
            f"thanks for keeping <code>@{username}</code> in your bio!"
        )
        card = rich_card("Bio bonus", rich_quote(tr(body, lang)), "✅")
    return await reply_panel(
        message,
        premium_text(card),
        parse_mode=enums.ParseMode.HTML,
    )

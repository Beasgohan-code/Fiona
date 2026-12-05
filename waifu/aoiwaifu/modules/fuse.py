"""/fuse — exchange three copies for a real catalog character one tier up."""
from __future__ import annotations

import html
import logging

from pyrogram import Client, enums, filters
from pyrogram.types import Message

from aoiwaifu import app, collection, rarity_map, user_collection
from aoiwaifu.admin.blocklist import is_user_blocklisted
from aoiwaifu.unit.anime_sets import apply_set_completion
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr, tr_panel
from aoiwaifu.unit.rich_ui import (
    character_info_card,
    premium_text,
    reply_notice,
    reply_panel,
    reply_photo_panel,
    rich_card,
)

logger = logging.getLogger(__name__)
FUSION_LADDER = (1, 2, 4, 5, 16, 17, 18)  # rarity IDs in ascending order
FUSION_COPIES = 3
_NEXT_RARITY = {rarity_map[a]: rarity_map[b] for a, b in zip(FUSION_LADDER, FUSION_LADDER[1:])}


def _copy_indices(characters: list, target_id: str) -> list[int]:
    return [i for i, char in enumerate(characters) if isinstance(char, dict) and str(char.get("id")) == target_id]


@app.on_message(filters.command("fuse"))
async def fuse_command(client: Client, message: Message):
    if not message.from_user:
        return
    lang = await get_effective_lang(message)
    uid = int(message.from_user.id)
    if await is_user_blocklisted(uid):
        return await reply_notice(message, tr("🚫 Your account cannot use character fusion.", lang))

    args = message.command or []
    confirm = len(args) == 3 and args[2].casefold() == "confirm"
    if (len(args) != 2 and not confirm) or not args[1].isascii() or not args[1].isdigit():
        return await reply_panel(message, premium_text(tr_panel(rich_card(
            "Character fusion",
            f"Use <code>/fuse &lt;character_id&gt;</code> to review a fusion. "
            f"Trade in {FUSION_COPIES} copies for one random character from the next rarity tier.",
            "🔀",
        ), lang)), parse_mode=enums.ParseMode.HTML)

    target_id = args[1]
    user = await user_collection.find_one({"id": uid}, {"characters": 1}) or {}
    characters = user.get("characters") or []
    if not isinstance(characters, list):
        return await reply_notice(message, tr("⚠️ Your collection data is invalid. Please contact support.", lang))

    matching = _copy_indices(characters, target_id)
    if len(matching) < FUSION_COPIES:
        return await reply_notice(message, tr(
            f"You need {FUSION_COPIES} copies of that character to fuse. You have {len(matching)}.", lang,
        ))

    source = characters[matching[0]]
    old_rarity = str(source.get("rarity") or "Unknown")
    new_rarity = _NEXT_RARITY.get(old_rarity)
    if new_rarity is None:
        return await reply_notice(message, tr("This character's rarity has no higher fusion tier.", lang))

    name = html.escape(str(source.get("name") or "Unknown")[:64])
    if not confirm:
        left = len(matching) - FUSION_COPIES
        remaining_note = f"You keep {left} copies." if left else "This uses all copies of this character."
        body = (
            f"Spend <b>{FUSION_COPIES}× {name}</b> ({html.escape(old_rarity)}).\n"
            f"Receive one random <b>{html.escape(new_rarity)}</b> catalog character.\n"
            f"{remaining_note}\n\nConfirm with <code>/fuse {target_id} confirm</code>."
        )
        return await reply_panel(message, premium_text(tr_panel(rich_card("Review fusion", body, "🔀"), lang)),
                                 parse_mode=enums.ParseMode.HTML)

    rewards = await collection.aggregate([
        {"$match": {"rarity": new_rarity, "id": {"$ne": None}}},
        {"$sample": {"size": 1}},
    ]).to_list(length=1)
    if not rewards:
        return await reply_notice(message, tr("No characters are available in the next rarity. No copies were removed.", lang))

    # Keep real catalog IDs and rarities so sales, trades, filters and sets
    # continue to work. Remove only the selected copies in the atomic swap.
    reward = rewards[0]
    spent = set(matching[-FUSION_COPIES:])
    after = [char for i, char in enumerate(characters) if i not in spent] + [reward]
    result = await user_collection.update_one(
        {"_id": user["_id"], "characters": characters},
        {"$set": {"characters": after}},
    )
    if not result.modified_count:
        return await reply_notice(message, tr("Your collection changed. Review the fusion again; no copies were removed.", lang))

    extra_lines = [f"🔀 Fused <b>{FUSION_COPIES}× {name}</b>"]
    try:
        set_line = await apply_set_completion(uid, after, reward.get("anime"))
        if set_line:
            extra_lines.append(set_line)
    except Exception as exc:
        logger.warning("Fusion set completion check failed: %s", exc)

    card = premium_text(tr_panel(character_info_card(
        reward.get("name") or "Unknown", reward.get("anime") or "Unknown", new_rarity, reward["id"],
        heading="Fusion complete", heading_icon="🔀", extra_lines=extra_lines,
    ), lang))
    media_url = reward.get("vid_url") or reward.get("img_url")
    if media_url:
        try:
            await reply_photo_panel(message, photo=media_url, caption=card, parse_mode=enums.ParseMode.HTML)
            return
        except Exception:
            pass
    await reply_panel(message, card, parse_mode=enums.ParseMode.HTML)

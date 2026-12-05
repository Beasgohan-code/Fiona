"""Admin redeem code generator (/cgen)."""

from aoiwaifu.unit.rich_ui import (
    character_info_card,
    reply_notice,
    reply_panel,
    premium_text,
)
import random
import string
from pyrogram import enums, filters

from aoiwaifu import ZYRO as app, collection, db, require_power
from aoiwaifu.unit.aoi_lang import get_effective_lang, tr

redeem_collection = db["redeem_codes"]


@app.on_message(filters.command("cgen"))
@require_power("VIP")
async def generate_redeem_code(client, message):
    lang = await get_effective_lang(message)
    args = message.command
    if len(args) < 3:
        await reply_notice(message,
            tr("Usage: <code>/cgen &lt;character_id&gt; &lt;redeem_limit&gt;</code>", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    character_id = args[1]
    try:
        redeem_limit = int(args[2])
        if redeem_limit <= 0:
            raise ValueError
    except ValueError:
        await reply_notice(message,
            tr("❌ Invalid redeem limit. It must be a positive number.", lang),
            parse_mode=enums.ParseMode.HTML,
        )
        return

    character = await collection.find_one({"id": character_id})
    if not character:
        await reply_notice(message, tr("❌ Character not found.", lang), parse_mode=enums.ParseMode.HTML)
        return

    redeem_code = "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
    await redeem_collection.insert_one(
        {
            "code": redeem_code,
            "character_id": character_id,
            "character_name": character.get("name", "Unknown"),
            "redeem_limit": redeem_limit,
            "redeemed_by": [],
        }
    )

    image_url = character.get('img_url') or character.get('vid_url') or '#'
    char_info = character_info_card(
        character.get('name', 'Unknown'),
        character.get('anime', 'Unknown'),
        character.get('rarity', 'Unknown'),
        character.get('id', character_id),
        heading="Redeem code generated",
        heading_icon="🎟",
        extra_lines=[
            f"🖼 <b>Image</b> · <a href=\"{image_url}\">View media</a>",
            f"🔢 <b>Redeem Limit</b> · <code>{redeem_limit}</code>",
            f"🎟 <b>Redeem Code</b> · <code>{redeem_code}</code>",
        ],
    )
    await reply_panel(message,
        premium_text(tr(char_info, lang)),
        parse_mode=enums.ParseMode.HTML,
    )

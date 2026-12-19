"""Canonical rarity options aligned with Summon-bot's display names."""

import html

rarity_map = {
    1: "⚪ Common",
    2: "🔵 Rare",
    3: "💮 Special Edition",
    4: "⭐ Legendary",
    5: "🛸 Mythic Edition",
    6: "💝 Valentine Edition",
    7: "🏖️ Summer Edition",
    8: "🌧️ Rainy Edition",
    9: "🎃 Halloween Edition",
    10: "🎄 Christmas Edition",
    11: "❄️ Winter Edition",
    12: "⚜️ Divine Edition",
    13: "💠 Prismatic Edition",
    14: "🎥 AMV Edition",
    15: "🔞 Ecchi",
    16: "🌌 Celestial Edition",
    17: "💎 Luxury Edition",
    18: "🔮 Limited Edition",
    19: "🎬 Cinematic Edition",
}

# Each rarity has its own Telegram custom emoji ID. For glyphs missing from
# supplied packs, use distinct close matches (blue heart, sun, crown, and
# prohibition sign); fallbacks match those pack entries. Prismatic uses the
# custom diamond-shape ID provided for it.
RARITY_CUSTOM_EMOJI = {
    "⚪ Common": ("5085049546828940221", "⚪"),
    "🔵 Rare": ("5039560388555834382", "💙"),
    "💮 Special Edition": ("5389041512359145990", "💮"),
    "⭐ Legendary": ("6212881347141181453", "⭐"),
    "🛸 Mythic Edition": ("5319139188744936824", "🛸"),
    "💝 Valentine Edition": ("5042148626042717135", "💝"),
    "🏖️ Summer Edition": ("5402477260982731644", "☀️"),
    "🌧️ Rainy Edition": ("6212824769536992332", "🌧️"),
    "🎃 Halloween Edition": ("6213078314341375822", "🎃"),
    "🎄 Christmas Edition": ("6213268830500693640", "🎄"),
    "❄️ Winter Edition": ("6213147188436934178", "❄️"),
    "⚜️ Divine Edition": ("5217822164362739968", "👑"),
    "💠 Prismatic Edition": ("6143380675983580579", "💠"),
    "🎥 AMV Edition": ("5118744200921219799", "🎥"),
    "🔞 Ecchi": ("6215437965078831526", "🚫"),
    "🌌 Celestial Edition": ("5319290706601204434", "🌌"),
    "💎 Luxury Edition": ("6215348101478097302", "💎"),
    "🔮 Limited Edition": ("6213160567260061243", "🔮"),
    "🎬 Cinematic Edition": ("6066909517717709517", "🎬"),
}


def rarity_emoji_id(rarity: str) -> str | None:
    """Get the unique premium ID, or None for an unknown/legacy rarity."""
    item = RARITY_CUSTOM_EMOJI.get(str(rarity or ""))
    return item[0] if item else None


def rarity_premium_icon(rarity: str) -> str:
    """Render the configured custom icon, falling back safely for old rarities."""
    value = str(rarity or "")
    item = RARITY_CUSTOM_EMOJI.get(value)
    if item is None:
        return html.escape(value.split(maxsplit=1)[0] if value else "❔")
    emoji_id, fallback = item
    return f'<tg-emoji emoji-id="{emoji_id}">{html.escape(fallback)}</tg-emoji>'


def rarity_premium_html(rarity: str) -> str:
    """Render a safe rarity label with its own custom emoji when configured."""
    value = str(rarity or "")
    if value not in RARITY_CUSTOM_EMOJI:
        return html.escape(value)
    label = value.split(maxsplit=1)[1] if " " in value else value
    return f'{rarity_premium_icon(value)} {html.escape(label)}'


# Retired names identify legacy records and stale owner-configured weights.
# No database records are changed at startup.
REPLACED_RARITIES = {
    "🎇 New Year Edition": "⚜️ Divine Edition",
    "🎍 Festival Edition": "💠 Prismatic Edition",
}

# Names and emoji lookup are derived from the single canonical map.
RARITY_NAMES = list(rarity_map.values())
rarity_map2 = {name: name.split(maxsplit=1)[0] for name in RARITY_NAMES}

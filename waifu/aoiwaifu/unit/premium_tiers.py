"""Nyxa Premium tiers — single source of truth.

Three tiers: ``silver`` < ``gold`` < ``diamond``. Everything tier-related
(pricing in Telegram Stars, daily-claim quota, high-rarity-only claims,
daily/weekly/spin coin boosts, panel copy) is defined here so handlers, the
owner panel and the purchase flow agree on the numbers.

Premium members draw /hclaim characters from high-rarity rarities only
(see ``high_only`` in modules/hclaim.py); the odds boost applies inside
that high-rarity pool.

Legacy premium documents with no ``tier`` are treated as ``gold``: their
2 claims/day + high-rarity-only claims sit between Silver and Diamond, and
updating them to Gold can never reduce what they already had.

Tunables are constants — adjust prices/quotas here, never inline.
"""

TIER_ORDER = ("silver", "gold", "diamond")

TIERS = {
    "silver": {
        "rank": 1,
        "label": "Silver",
        "glyph": "🥈",
        "stars": 60,          # 30-day price in Telegram Stars
        "claims": 2,          # daily /hclaim quota
        "odds": 2.0,          # high-rarity claim weight multiplier
        "coin_boost": 0.10,   # +10% coins on daily, weekly and spin payouts
    },
    "gold": {
        "rank": 2,
        "label": "Gold",
        "glyph": "🥇",
        "stars": 120,
        "claims": 3,
        "odds": 3.0,
        "coin_boost": 0.25,
    },
    "diamond": {
        "rank": 3,
        "label": "Diamond",
        "glyph": "💎",
        "stars": 240,
        "claims": 4,
        "odds": 4.0,
        "coin_boost": 0.50,
    },
}

PURCHASE_DAYS = 30
DEFAULT_TIER = "gold"          # legacy mapping + owner /premium default
PAYLOAD_PREFIX = "nyxa_premium:"


def normalize_tier(value):
    """Accepts 'silver'/'gold'/'diamond' (case/space tolerant) or None."""
    text = str(value or "").strip().lower()
    return text if text in TIERS else None


def is_tier(value) -> bool:
    return normalize_tier(value) is not None


def tier_rank(tier) -> int:
    spec = TIERS.get(normalize_tier(tier) or "")
    return int(spec["rank"]) if spec else 0


def tier_label(tier) -> str:
    spec = TIERS.get(normalize_tier(tier) or "")
    return spec["label"] if spec else "Premium"


def tier_glyph(tier) -> str:
    spec = TIERS.get(normalize_tier(tier) or "")
    return spec["glyph"] if spec else "👑"


def full_name(tier) -> str:
    return f"{tier_label(tier)} Nyxa Premium"


def tier_price(tier) -> int:
    spec = TIERS.get(normalize_tier(tier) or "")
    return int(spec["stars"]) if spec else 0


def claim_allowance(tier) -> int:
    spec = TIERS.get(normalize_tier(tier) or "")
    return int(spec["claims"]) if spec else 1


def odds_boost(tier) -> float:
    spec = TIERS.get(normalize_tier(tier) or "")
    return float(spec["odds"]) if spec else 1.0


def coin_multiplier(tier) -> float:
    spec = TIERS.get(normalize_tier(tier) or "")
    return 1.0 + float(spec["coin_boost"]) if spec else 1.0


def better_tier(a, b):
    """Higher-ranked of two tiers; falls back to DEFAULT_TIER when both invalid."""
    a_n, b_n = normalize_tier(a), normalize_tier(b)
    if not a_n:
        return b_n or DEFAULT_TIER
    if not b_n:
        return a_n
    return a_n if tier_rank(a_n) >= tier_rank(b_n) else b_n


def perk_lines(tier) -> str:
    spec = TIERS[normalize_tier(tier) or DEFAULT_TIER]
    claims = spec["claims"]
    odds = spec["odds"]
    boost = int(spec["coin_boost"] * 100)
    return (
        "🎁 <b>Free store items</b> — market purchases cost 0 coins\n"
        f"🎲 <b>{claims}× daily claims</b> — /hclaim up to {claims} times per day\n"
        "🌟 <b>High rarity claims only</b> — /hclaim draws from Legendary, Mythic, Celestial, Luxury, Limited & Special rarities\n"
        f"🍀 <b>{odds:g}× high-rarity odds</b> — boosted weighting inside the high-rarity pool\n"
        f"💰 <b>+{boost}% coins</b> — boosted daily, weekly and spin payouts"
    )


def price_lines() -> str:
    return "\n".join(
        f"{TIERS[t]['glyph']} <b>{TIERS[t]['label']}</b> — <code>{TIERS[t]['stars']} ⭐</code> / {PURCHASE_DAYS} days"
        for t in TIER_ORDER
    )


def parse_payload(payload: str):
    """Return the tier from a successful-payment payload, or None if not ours."""
    text = str(payload or "")
    if not text.startswith(PAYLOAD_PREFIX):
        return None
    return normalize_tier(text[len(PAYLOAD_PREFIX):])

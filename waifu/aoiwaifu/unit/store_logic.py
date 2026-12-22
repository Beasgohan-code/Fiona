"""Pure helpers for Nyxa's item store (ported from Summon-bot, Mongo edition).

No I/O and no third-party imports — everything here is unit-testable and safe
to import from anywhere. Mongo/asyncio plumbing lives in ``unit/store_db.py``;
the Telegram handlers live in ``modules/market.py``.
"""

from datetime import datetime, timedelta

# --------------------------------------------------------------------------
# Item catalog (Summon-bot parity: costs, caps and per-purchase uses match).
# --------------------------------------------------------------------------
ITEMS = {
    "bomb": {
        "name": "💣 Bomb",
        "cost": 100_000,
        "max": 1,
        "uses": 1,
        "desc": "Steal a random character from someone's collection",
    },
    "lucky": {
        "name": "🎟️ Lucky Ticket",
        "cost": 15_000,
        "max": 5,
        "uses": 5,
        "desc": "Double the copies caught with /guess (+50 coins each)",
    },
    "skip": {
        "name": "⏰ Skip Ticket",
        "cost": 25_000,
        "max": 10,
        "uses": 10,
        "desc": "Refresh /daily cooldown or load a shield",
    },
    "magnet": {
        "name": "💰 Coin Magnet",
        "cost": 10_000,
        "max": 5,
        "uses": 5,
        "desc": "+2,000 bonus coins on your next /daily",
    },
    "sshield": {
        "name": "🔒 Steal Shield",
        "cost": 8_000,
        "max": 5,
        "uses": 1,
        "desc": "Blocks an incoming /steal",
    },
    "bshield": {
        "name": "🛡️ Bomb Shield",
        "cost": 9_000,
        "max": 3,
        "uses": 1,
        "desc": "Blocks an incoming /bomb",
    },
    "xp": {
        "name": "⚡ XP Boost",
        "cost": 12_000,
        "max": 5,
        "uses": 5,
        "desc": "2× coin reward on your next catches",
    },
}

ITEM_ORDER = ("bomb", "lucky", "skip", "magnet", "sshield", "bshield", "xp")

# Rarities that the premium claim boost applies to (Summon-bot HIGH_RARITIES
# mapped onto Nyxa's canonical rarity names).
HIGH_RARITY_HINTS = ("legendary", "mythic", "celestial", "luxury", "limited", "special", "divine", "prismatic")

COOLDOWN_BOMB = 24 * 3600
COOLDOWN_STEAL = 3600

MAGNET_BONUS = 2_000
LUCKY_BONUS_COINS = 50
XP_MULTIPLIER = 2
# Legacy flat-premium tunables (kept for backwards compatibility; the live
# system is tiered in unit/premium_tiers.py — these match the Gold tier).
PREMIUM_CLAIM_MAX = 3
PREMIUM_CLAIM_BOOST = 3.0

INVENTORY_TTL_HOURS = 24


def is_high_rarity(name) -> bool:
    text = str(name or "").lower()
    return any(hint in text for hint in HIGH_RARITY_HINTS)


def _utcnow() -> datetime:
    return datetime.utcnow()


def _as_dt(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def prune_expired(inventory, now: datetime | None = None):
    """Split an inventory array into (live rows, expired row count)."""
    now = now or _utcnow()
    live = []
    expired = 0
    for row in inventory or []:
        if not isinstance(row, dict):
            expired += 1
            continue
        expires_at = _as_dt(row.get("expires_at"))
        uses = int(row.get("uses_remaining", 0) or 0)
        if expires_at is None or expires_at > now:
            if uses > 0:
                live.append(row)
            else:
                expired += 1
        else:
            expired += 1
    return live, expired


def owned_uses(inventory, item_id: str, now: datetime | None = None) -> int:
    live, _ = prune_expired(inventory, now)
    return sum(int(row.get("uses_remaining", 0) or 0) for row in live if row.get("item_id") == item_id)


def inventory_capacity_reached(inventory, item_id: str, now: datetime | None = None) -> bool:
    item = ITEMS.get(item_id)
    if not item:
        return True
    return owned_uses(inventory, item_id, now) >= int(item["max"])


def make_inventory_row(item_id: str, now: datetime | None = None) -> dict:
    item = ITEMS[item_id]
    now = now or _utcnow()
    return {
        "item_id": item_id,
        "uses_remaining": int(item.get("uses", item.get("max", 1))),
        "purchased_at": now,
        "expires_at": now + timedelta(hours=INVENTORY_TTL_HOURS),
    }


def add_item(inventory, item_id: str, now: datetime | None = None):
    """Return a NEW inventory list with one purchase appended."""
    live, _ = prune_expired(inventory, now)
    return list(live) + [make_inventory_row(item_id, now)]


def consume_item(inventory, item_id: str, qty: int = 1, now: datetime | None = None):
    """Return (NEW inventory list, consumed_qty). Consumes earliest-expiry rows first."""
    now = now or _utcnow()
    live, _ = prune_expired(inventory, now)
    qty = int(qty or 1)
    if qty <= 0:
        return list(live), 0
    rows = sorted(
        enumerate(live),
        key=lambda pair: (_as_dt(pair[1].get("expires_at")) or datetime.max, pair[0]),
    )
    taken = 0
    decrement = {}
    for index, row in rows:
        if taken >= qty:
            break
        if row.get("item_id") != item_id:
            continue
        available = int(row.get("uses_remaining", 0) or 0)
        if available <= 0:
            continue
        take = min(available, qty - taken)
        decrement[index] = take
        taken += take
    if taken == 0:
        return list(live), 0
    new_rows = []
    for index, row in enumerate(live):
        left = int(row.get("uses_remaining", 0) or 0) - decrement.get(index, 0)
        if left > 0:
            row = dict(row)
            row["uses_remaining"] = left
            new_rows.append(row)
    return new_rows, taken


def steal_range(balance: int):
    """(min, max) coins to steal for a given target balance (Summon-bot tiers)."""
    balance = int(balance or 0)
    if balance < 1000:
        return int(balance * 0.20), int(balance * 0.70)
    if balance < 100_000:
        return int(balance * 0.10), int(balance * 0.30)
    if balance < 1_000_000:
        return int(balance * 0.05), int(balance * 0.20)
    return 1000, 50000


def parse_premium_duration(text):
    """Parse '4h' / '4d' / '4w' into a timedelta, else None."""
    import re

    match = re.match(r"^(\d+)([hdw])$", str(text or "").strip().lower())
    if not match:
        return None
    num = int(match.group(1))
    if num <= 0:
        return None
    unit = match.group(2)
    if unit == "h":
        return timedelta(hours=num)
    if unit == "d":
        return timedelta(days=num)
    return timedelta(weeks=num)


def format_duration(delta: timedelta) -> str:
    total = int(delta.total_seconds())
    if total <= 0:
        return "expired"
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, _ = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"

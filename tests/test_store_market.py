import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "store_logic", ROOT / "waifu" / "aoiwaifu" / "unit" / "store_logic.py"
)
store_logic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(store_logic)  # pure stdlib module — no aoiwaifu imports


def dt(hours_from_now=0, days_ago=0):
    base = datetime(2026, 11, 26, 12, 0, 0)
    return base + timedelta(hours=hours_from_now) - timedelta(days=days_ago)


class StoreLogicCatalogTests(unittest.TestCase):
    def test_items_match_summon_bot_catalog(self):
        expected = {
            "bomb": (100_000, 1),
            "lucky": (15_000, 5),
            "skip": (25_000, 10),
            "magnet": (10_000, 5),
            "sshield": (8_000, 5),
            "bshield": (9_000, 3),
            "xp": (12_000, 5),
        }
        self.assertEqual(set(store_logic.ITEMS), set(expected))
        for item_id, (cost, cap) in expected.items():
            self.assertEqual(store_logic.ITEMS[item_id]["cost"], cost)
            self.assertEqual(store_logic.ITEMS[item_id]["max"], cap)
            self.assertGreaterEqual(store_logic.ITEMS[item_id]["uses"], 1)
        self.assertEqual(list(store_logic.ITEM_ORDER), [
            "bomb", "lucky", "skip", "magnet", "sshield", "bshield", "xp",
        ])

    def test_high_rarity_hints(self):
        self.assertTrue(store_logic.is_high_rarity("⭐ Legendary"))
        self.assertTrue(store_logic.is_high_rarity("🛸 Mythic Edition"))
        self.assertTrue(store_logic.is_high_rarity("💮 Special Edition"))
        self.assertTrue(store_logic.is_high_rarity("🌌 Celestial Edition"))
        self.assertTrue(store_logic.is_high_rarity("💎 Luxury Edition"))
        self.assertTrue(store_logic.is_high_rarity("🔮 Limited Edition"))
        self.assertTrue(store_logic.is_high_rarity("⚜️ Divine Edition"))
        self.assertTrue(store_logic.is_high_rarity("💠 Prismatic Edition"))
        self.assertFalse(store_logic.is_high_rarity("⚪ Common"))
        self.assertFalse(store_logic.is_high_rarity(""))


class StealRangeTests(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual(store_logic.steal_range(500), (100, 350))
        self.assertEqual(store_logic.steal_range(999), (199, 699))
        self.assertEqual(store_logic.steal_range(1000), (100, 300))
        self.assertEqual(store_logic.steal_range(50_000), (5_000, 15_000))
        self.assertEqual(store_logic.steal_range(99_999), (9_999, 29_999))
        self.assertEqual(store_logic.steal_range(100_000), (5_000, 20_000))
        self.assertEqual(store_logic.steal_range(500_000), (25_000, 100_000))
        self.assertEqual(store_logic.steal_range(999_999), (49_999, 199_999))
        self.assertEqual(store_logic.steal_range(1_000_000), (1000, 50_000))
        self.assertEqual(store_logic.steal_range(50_000_000), (1000, 50_000))


class InventoryTests(unittest.TestCase):
    def test_prune_expired_drops_stale_rows(self):
        now = datetime(2026, 11, 26, 12, 0, 0)
        inv = [
            {"item_id": "bomb", "uses_remaining": 1, "expires_at": now + timedelta(hours=1)},
            {"item_id": "xp", "uses_remaining": 5, "expires_at": now - timedelta(hours=1)},
            {"item_id": "skip", "uses_remaining": 0, "expires_at": now + timedelta(hours=1)},
        ]
        live, expired = store_logic.prune_expired(inv, now)
        self.assertEqual([row["item_id"] for row in live], ["bomb"])
        self.assertEqual(expired, 2)

    def test_owned_uses_sums_live_rows(self):
        now = datetime(2026, 11, 26, 12, 0, 0)
        inv = [
            {"item_id": "skip", "uses_remaining": 3, "expires_at": now + timedelta(hours=1)},
            {"item_id": "skip", "uses_remaining": 2, "expires_at": now + timedelta(hours=2)},
            {"item_id": "xp", "uses_remaining": 5, "expires_at": now - timedelta(hours=1)},
        ]
        self.assertEqual(store_logic.owned_uses(inv, "skip", now), 5)
        self.assertEqual(store_logic.owned_uses(inv, "xp", now), 0)
        self.assertFalse(store_logic.inventory_capacity_reached(inv, "skip", now))
        self.assertFalse(store_logic.inventory_capacity_reached(inv, "bomb", now))
        full = [{"item_id": "bomb", "uses_remaining": 1, "expires_at": now + timedelta(hours=1)}]
        self.assertTrue(store_logic.inventory_capacity_reached(full, "bomb", now))

    def test_add_item_grants_purchase_uses(self):
        now = datetime(2026, 11, 26, 12, 0, 0)
        inv = store_logic.add_item([], "lucky", now)
        self.assertEqual(len(inv), 1)
        self.assertEqual(inv[0]["uses_remaining"], 5)
        self.assertGreater(inv[0]["expires_at"], now)

    def test_consume_item_uses_earliest_expiry_first(self):
        now = datetime(2026, 11, 26, 12, 0, 0)
        inv = [
            {"item_id": "magnet", "uses_remaining": 1, "expires_at": now + timedelta(hours=5)},
            {"item_id": "magnet", "uses_remaining": 2, "expires_at": now + timedelta(hours=1)},
        ]
        new_inv, taken = store_logic.consume_item(inv, "magnet", 2, now)
        self.assertEqual(taken, 2)
        remaining = store_logic.owned_uses(new_inv, "magnet", now)
        self.assertEqual(remaining, 1)

    def test_consume_item_no_uses_returns_zero(self):
        now = datetime(2026, 11, 26, 12, 0, 0)
        new_inv, taken = store_logic.consume_item([], "bomb", 1, now)
        self.assertEqual(taken, 0)
        self.assertEqual(new_inv, [])


class PremiumDurationTests(unittest.TestCase):
    def test_parse_valid(self):
        self.assertEqual(store_logic.parse_premium_duration("4h"), timedelta(hours=4))
        self.assertEqual(store_logic.parse_premium_duration("3d"), timedelta(days=3))
        self.assertEqual(store_logic.parse_premium_duration("2w"), timedelta(weeks=2))
        self.assertEqual(store_logic.parse_premium_duration("1D"), timedelta(days=1))

    def test_parse_invalid(self):
        self.assertIsNone(store_logic.parse_premium_duration("0d"))
        self.assertIsNone(store_logic.parse_premium_duration("abc"))
        self.assertIsNone(store_logic.parse_premium_duration("4x"))
        self.assertIsNone(store_logic.parse_premium_duration(""))

    def test_format_duration(self):
        self.assertEqual(store_logic.format_duration(timedelta(minutes=45)), "45m")
        self.assertEqual(store_logic.format_duration(timedelta(hours=5, minutes=10)), "5h 10m")
        self.assertEqual(store_logic.format_duration(timedelta(days=3, hours=4, minutes=30)), "3d 4h 30m")
        self.assertEqual(store_logic.format_duration(timedelta(seconds=-5)), "expired")


class MarketContractTests(unittest.TestCase):
    def test_market_module_registers_expected_commands(self):
        source = (ROOT / "waifu/aoiwaifu/modules/market.py").read_text(encoding="utf-8")
        for command in ('"market"', '["inv", "inventory"]', '"bomb"', '"steal"', '"skipticket"',
                        '"premium"', '"unpremium"', '"pinfo"'):
            self.assertIn(f"filters.command({command})", source)
        self.assertIn("mkt:buy:", source)
        self.assertIn("mkt:inv", source)
        self.assertIn("mkt:back", source)

    def test_market_wires_items_into_daily_guess_and_claim(self):
        balance = (ROOT / "waifu/aoiwaifu/modules/balance.py").read_text(encoding="utf-8")
        guess = (ROOT / "waifu/aoiwaifu/modules/guess.py").read_text(encoding="utf-8")
        hclaim = (ROOT / "waifu/aoiwaifu/modules/hclaim.py").read_text(encoding="utf-8")
        self.assertIn('consume_item(user_id, "magnet", 1)', balance)
        self.assertIn('consume_item(user_id, "xp", 1)', guess)
        self.assertIn('consume_item(user_id, "lucky", 1)', guess)
        self.assertIn("get_premium_tier", hclaim)
        self.assertIn("claim_allowance", hclaim)
        self.assertIn("odds_boost", hclaim)
        self.assertIn("daily_claim_count", hclaim)
        # Premium members draw from high rarities only (unowned first,
        # high-rarity dupes after) with a normal-pool fallback when no
        # high-rarity character is drawable at all.
        self.assertIn("high_only: bool = False", hclaim)
        self.assertIn("high_only=bool(tier)", hclaim)
        self.assertIn("high_enabled", hclaim)
        self.assertIn("is_high_rarity(rarity_map.get(rarity_id, \"\"))", hclaim)

    def test_help_advertises_store_commands(self):
        help_source = (ROOT / "waifu/aoiwaifu/unit/aoi_help.py").read_text(encoding="utf-8")
        for command in ("/market", "/inv", "/bomb", "/steal", "/skipticket", "/pinfo"):
            self.assertIn(command, help_source)

    def test_premium_and_admin_guards(self):
        source = (ROOT / "waifu/aoiwaifu/modules/market.py").read_text(encoding="utf-8")
        self.assertIn("int(message.from_user.id) != int(OWNER_ID)", source)
        self.assertIn("store_logic.COOLDOWN_BOMB", source)
        self.assertIn("store_logic.COOLDOWN_STEAL", source)


if __name__ == "__main__":
    unittest.main()

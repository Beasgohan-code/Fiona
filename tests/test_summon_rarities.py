import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WAIFU = ROOT / "waifu" / "aoiwaifu"


def assigned_literal(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} assignment not found in {path}")


class SummonRarityAlignmentTests(unittest.TestCase):
    def test_canonical_rarities_match_spawn_weights_and_shop_prices(self):
        rarity_map = assigned_literal(WAIFU / "unit" / "aoi_rarity.py", "rarity_map")
        spawn_weights = assigned_literal(
            WAIFU / "unit" / "aoi_send_img.py", "RARITY_WEIGHTS"
        )
        shop_prices = assigned_literal(WAIFU / "modules" / "shop.py", "RARITY_PRICE")

        self.assertEqual(len(rarity_map), 19)
        self.assertEqual(rarity_map[19], "🎬 Cinematic Edition")
        self.assertEqual(rarity_map[15], "🔞 Ecchi")
        self.assertEqual(rarity_map[12], "⚜️ Divine Edition")
        self.assertEqual(rarity_map[13], "💠 Prismatic Edition")
        self.assertNotIn("🎇 New Year Edition", rarity_map.values())
        self.assertNotIn("🎍 Festival Edition", rarity_map.values())
        canonical_names = list(rarity_map.values())
        self.assertEqual(list(spawn_weights), canonical_names)
        self.assertEqual(set(shop_prices), set(canonical_names))

    def test_rebalanced_prices_have_ordered_tiers_and_equal_seasonal_values(self):
        prices = assigned_literal(WAIFU / "modules" / "shop.py", "RARITY_PRICE")
        tiers = ["⚪ Common", "🔵 Rare", "💮 Special Edition", "⭐ Legendary", "🛸 Mythic Edition",
                 "💝 Valentine Edition", "🔞 Ecchi", "🌌 Celestial Edition", "💎 Luxury Edition",
                 "⚜️ Divine Edition", "💠 Prismatic Edition", "🔮 Limited Edition", "🎬 Cinematic Edition", "🎥 AMV Edition"]
        self.assertEqual([prices[rarity] for rarity in tiers],
                         [20_000, 40_000, 75_000, 150_000, 250_000, 600_000, 900_000,
                          1_400_000, 2_200_000, 2_500_000, 3_000_000, 3_500_000, 4_000_000, 5_000_000])
        for rarity in ("💝 Valentine Edition", "🏖️ Summer Edition", "🌧️ Rainy Edition",
                       "🎃 Halloween Edition", "🎄 Christmas Edition", "❄️ Winter Edition"):
            self.assertEqual(prices[rarity], 600_000)

    def test_amv_reference_value_is_highest_but_remains_spawn_only(self):
        shop_path = WAIFU / "modules" / "shop.py"
        prices = assigned_literal(shop_path, "RARITY_PRICE")
        hidden_ids = assigned_literal(shop_path, "_HIDDEN_SHOP_RARITY_IDS")
        self.assertEqual(prices["🎥 AMV Edition"], 5_000_000)
        self.assertGreater(prices["🎥 AMV Edition"], max(value for rarity, value in prices.items() if rarity != "🎥 AMV Edition"))
        self.assertIn(14, hidden_ids)

    def test_special_rarity_rank_uses_summon_amv_not_removed_diwali(self):
        rank_source = (WAIFU / "modules" / "rank.py").read_text(encoding="utf-8")
        self.assertIn("('amv', 'AMV', 'STAR')", rank_source)
        self.assertIn("'🎥 AMV Edition'", rank_source)
        self.assertNotIn("Diwali", rank_source)


if __name__ == "__main__":
    unittest.main()

"""Pin the shop hide of AMV and Cinematic: never offered, never sold."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RARITY_SPEC = importlib.util.spec_from_file_location(
    "aoi_rarity", ROOT / "waifu" / "aoiwaifu" / "unit" / "aoi_rarity.py"
)
rarity_mod = importlib.util.module_from_spec(RARITY_SPEC)
RARITY_SPEC.loader.exec_module(rarity_mod)

SHOP_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "shop.py").read_text(encoding="utf-8")


class ShopHiddenRarityTests(unittest.TestCase):
    def test_amv_hidden_from_shop_grid(self):
        # Exec just the derivation slice so we exercise the real filter, not a copy.
        start = SHOP_SRC.index("_HIDDEN_SHOP_RARITY_IDS = {14, 19}")
        end = SHOP_SRC.index("\n]\n", start) + 3
        ns = {"RARITY_NAMES": rarity_mod.RARITY_NAMES, "_RARITY_ID_MAP": rarity_mod.rarity_map}
        exec(SHOP_SRC[start:end], ns)
        names = [name for name, _ in ns["SHOP_RARITIES"]]
        self.assertNotIn("🎥 AMV Edition", names)
        self.assertNotIn("🎬 Cinematic Edition", names)
        # Everything else stays on sale.
        self.assertEqual(len(names), len(rarity_mod.RARITY_NAMES) - 2)
        self.assertIn("🔮 Limited Edition", names)
        self.assertIn("⚜️ Divine Edition", names)
        self.assertIn("💠 Prismatic Edition", names)

    def test_keyboard_indexes_match_filtered_list(self):
        # The grid and the xeno_<idx> callback both index SHOP_RARITIES, so the
        # filter must happen at definition time (it does — see the derivation).
        self.assertIn("for i, (rarity, _) in enumerate(SHOP_RARITIES)", SHOP_SRC)
        self.assertIn("rarity, _ = SHOP_RARITIES[idx]", SHOP_SRC)

    def test_amv_rarity_is_id_14_in_canonical_map(self):
        self.assertEqual(rarity_mod.rarity_map.get(14), "🎥 AMV Edition")

    def test_buy_path_refuses_hidden_rarity_from_stale_state(self):
        self.assertIn("if not _shop_character_is_current(state, char):", SHOP_SRC)
        self.assertIn("That rarity is not available in the shop.", SHOP_SRC)
        self.assertIn("current = await collection.find_one", SHOP_SRC)


if __name__ == "__main__":
    unittest.main()

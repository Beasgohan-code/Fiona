"""Pin the Mongo-backed shop browse state: button taps must keep working
across redeploys (the in-memory dict alone used to lose them)."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOP = ROOT / "waifu/aoiwaifu/modules/shop.py"


class ShopStatePersistTests(unittest.TestCase):
    def setUp(self):
        self.src = SHOP.read_text(encoding="utf-8")

    def test_persists_to_a_mongo_collection(self):
        self.assertIn("SHOP_STATE_COLLECTION = \"shop_browse_state\"", self.src)
        self.assertIn("db[SHOP_STATE_COLLECTION].update_one", self.src)
        self.assertIn("upsert=True", self.src)

    def test_slim_characters_never_persist_objectids(self):
        self.assertIn("def _slim_character(", self.src)
        block = self.src[self.src.index("def _slim_character"):self.src.index("async def _save_state")]
        self.assertNotIn("_id", block)

    def test_state_is_rehydrated_on_cold_cache(self):
        self.assertIn("async def _load_state(", self.src)
        self.assertIn("async def _get_state(", self.src)
        # every user-facing state read goes through the rehydrating getter
        self.assertIn("state = await _get_state(user_id)", self.src)
        self.assertIn("data = user_shop_state.get(int(user_id)) or await _load_state(user_id)", self.src)

    def test_state_saved_after_each_mutation(self):
        self.assertEqual(self.src.count("await _save_state(user_id, state)"), 3)
        self.assertEqual(self.src.count("await _save_state(user_id, user_shop_state[user_id])"), 1)

    def test_mongo_failures_degrade_to_in_memory(self):
        block = self.src[self.src.index("async def _save_state"):self.src.index("async def _load_state")]
        self.assertIn("except Exception", block)
        self.assertIn("keeping in-memory state", block)

    def test_claim_uses_rehydrated_state(self):
        claim = self.src[self.src.index("async def claim_character"):]
        self.assertIn("state = await _get_state(user_id)", claim)


if __name__ == "__main__":
    unittest.main()

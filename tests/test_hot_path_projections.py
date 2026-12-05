"""Pin the /start hot path: no full-document user reads, cached bot identity,
and lightweight projections on the high-traffic lookups."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "start.py").read_text(encoding="utf-8")
WISHLIST_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "wishlist.py").read_text(encoding="utf-8")
STATS_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "stats.py").read_text(encoding="utf-8")


class StartProjectionTests(unittest.TestCase):
    def test_start_private_projects_only_needed_fields(self):
        marker = "existing_user = await user_collection.find_one_and_update("
        _, found, rest = START_SRC.partition(marker)
        self.assertTrue(found)
        call = rest.split("upsert=True", 1)[0]
        self.assertIn('projection={"has_started_bot": 1, "lang": 1, "lang_set": 1}', call)
        self.assertIn("return_document=ReturnDocument.BEFORE", call)

    def test_get_me_is_cached_per_process(self):
        self.assertIn("_BOT_ME_CACHE", START_SRC)
        self.assertIn("async def _get_bot_me(client):", START_SRC)
        # Exactly the two call sites go through the cache; no raw get_me left.
        self.assertNotIn("bot_user = await client.get_me()", START_SRC)
        self.assertEqual(START_SRC.count("_get_bot_me(client)"), 3)  # def + 2 calls

    def test_no_full_document_read_on_start(self):
        # The regression this pins: find_one without projection on the hot DM path.
        dm_section = START_SRC[START_SRC.index("async def start_private_command"):START_SRC.index("async def start_group_command")]
        body = dm_section
        self.assertNotIn('find_one({"id": user.id})\n', body)


class WishlistProjectionTests(unittest.TestCase):
    def test_user_reads_project_wishlist_only(self):
        self.assertEqual(WISHLIST_SRC.count('find_one({"id": user_id}, {"wishlist": 1})'), 2)
        self.assertNotIn('user_collection.find_one({"id": user_id})\n', WISHLIST_SRC)


class StatsProjectionTests(unittest.TestCase):
    def test_target_lookup_projects_name_and_username(self):
        self.assertIn('{"id": uid}, {"username": 1, "first_name": 1}', STATS_SRC)
        self.assertIn('{"username": {"$regex": f"^{re.escape(clean_uname)}$", "$options": "i"}},\n                {"username": 1, "first_name": 1},', STATS_SRC)


if __name__ == "__main__":
    unittest.main()

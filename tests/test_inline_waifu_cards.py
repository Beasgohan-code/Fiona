"""Regression tests for the inline Waifu Character Card pipeline.

Covers the MTProto-first bridge pieces (query routing, pagination, collector
payloads), the raw-char_id contract with the whohaveit_ callback handler, and
the premium-emoji wiring of the card's Anime line — the three things that
silently broke before.
"""
import ast
import asyncio
import hashlib
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WAIFU = ROOT / "waifu" / "aoiwaifu"
MUSIC = ROOT / "music" / "AoiMusic"


def _load_fn(path, name, namespace):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


def _collection_helpers():
    path = WAIFU / "modules" / "inlinequery.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    namespace = {"re": re, "hashlib": hashlib}
    assignment = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_COLLECTION_QUERY_RE" for target in node.targets)
    )
    exec(compile(ast.Module(body=[assignment], type_ignores=[]), str(path), "exec"), namespace)
    for name in (
        "_parse_collection_query",
        "_collection_toggle_query",
        "_inline_media_field",
        "_filter_inline_media",
        "_matches_collection_search",
        "_inline_result_id",
    ):
        _load_fn(path, name, namespace)
    return namespace


class WaifuRouteTests(unittest.TestCase):
    def setUp(self):
        self.route = _load_fn(WAIFU / "modules" / "inlinequery.py", "_waifu_route", {})

    def test_waifu_prefixes_route_to_search(self):
        self.assertEqual(self.route("waifu rangiku"), "rangiku")
        self.assertEqual(self.route("Waifu  bleach"), "bleach")
        self.assertEqual(self.route("w goku"), "goku")

    def test_collection_and_see_queries_pass_through(self):
        self.assertEqual(self.route("collection.123"), "collection.123")
        self.assertEqual(self.route("see.bleach.2"), "see.bleach.2")

    def test_unprefixed_queries_are_not_ours(self):
        self.assertIsNone(self.route("rangiku"))
        self.assertIsNone(self.route(""))
        self.assertIsNone(self.route("WAIFU"))  # prefix without trailing space


class CollectionQueryTests(unittest.TestCase):
    def setUp(self):
        helpers = _collection_helpers()
        self.parse = helpers["_parse_collection_query"]
        self.toggle = helpers["_collection_toggle_query"]
        self.media_field = helpers["_inline_media_field"]
        self.filter_media = helpers["_filter_inline_media"]
        self.matches = helpers["_matches_collection_search"]
        self.result_id = helpers["_inline_result_id"]

    def test_collection_query_modes_search_and_see_page(self):
        self.assertEqual(
            self.parse("collection.123"),
            {"user_id": "123", "media_mode": "photo", "search": ""},
        )
        self.assertEqual(
            self.parse("collection.123.AMV bleach"),
            {"user_id": "123", "media_mode": "video", "search": "bleach"},
        )
        self.assertEqual(
            self.parse("see.collection.123.AMV.2"),
            {"user_id": "123", "media_mode": "video", "search": ""},
        )
        self.assertIsNone(self.parse("collection.not-a-user"))

    def test_mode_toggle_preserves_search_and_filters_by_selected_media(self):
        photo = {"user_id": "123", "media_mode": "photo", "search": "bleach"}
        video = {"user_id": "123", "media_mode": "video", "search": "bleach"}
        self.assertEqual(self.toggle(photo), "collection.123.AMV bleach")
        self.assertEqual(self.toggle(video), "collection.123 bleach")
        self.assertEqual(self.media_field("collection.123.AMV bleach"), "vid_url")
        self.assertEqual(self.media_field("collection.123 bleach"), "img_url")
        characters = [
            {"id": "image", "img_url": "https://img.example/a.jpg"},
            {"id": "video", "vid_url": "https://video.example/a.mp4"},
            {"id": "empty", "img_url": ""},
        ]
        self.assertEqual(
            [item["id"] for item in self.filter_media(characters, "collection.123.AMV")],
            ["video"],
        )

    def test_collection_search_matches_aliases_and_result_ids_are_bounded(self):
        character = {"name": "Rukia", "anime": "Bleach", "aliases": ["Death and Strawberry"]}
        self.assertTrue(self.matches(character, "strawberry"))
        self.assertTrue(self.matches(character, "BLEACH"))
        self.assertFalse(self.matches(character, "naruto"))
        result_id = self.result_id({"id": "x" * 200}, 49)
        self.assertLessEqual(len(result_id), 64)


class CollectionResolutionTests(unittest.TestCase):
    def test_collection_resolution_applies_search_rarity_media_and_pin_order(self):
        helpers = _collection_helpers()
        characters = [
            {
                "id": "one",
                "name": "Rukia Kuchiki",
                "anime": "Bleach",
                "rarity": "common",
                "img_url": "https://img.example/one.jpg",
                "vid_url": "https://video.example/one.mp4",
            },
            {
                "id": "two",
                "name": "Naruto Uzumaki",
                "anime": "Naruto",
                "rarity": "common",
                "img_url": "https://img.example/two.jpg",
                "vid_url": "https://video.example/two.mp4",
            },
            {
                "id": "three",
                "name": "Momo",
                "anime": "Bleach",
                "rarity": "common",
                "aliases": ["Peach Princess"],
                "vid_url": "https://video.example/three.mp4",
            },
            {"id": "four", "name": "Ichigo", "anime": "Bleach", "rarity": "rare", "img_url": "https://img.example/four.jpg"},
        ]
        user = {
            "id": 123,
            "characters": characters,
            "filter_rarity": "common",
            "pinned_characters": ["three"],
        }

        class UserCollection:
            async def find_one(self, query):
                return user if query == {"id": 123} else None

        namespace = dict(helpers)
        namespace.update(
            {
                "user_collection": UserCollection(),
                "user_collection_cache": {},
                "all_characters_cache": {},
                "search_characters": None,
                "get_all_characters": None,
            }
        )
        resolve = _load_fn(WAIFU / "modules" / "inlinequery.py", "_resolve_waifu_query", namespace)
        result, resolved_user, _page = asyncio.run(resolve("collection.123.AMV bleach"))

        self.assertIs(resolved_user, user)
        self.assertEqual([character["id"] for character in result], ["three", "one"])


class OffsetAndPaginationTests(unittest.TestCase):
    def setUp(self):
        self.parse = _load_fn(WAIFU / "modules" / "inlinequery.py", "_parse_inline_offset", {})
        self.paginate = _load_fn(WAIFU / "modules" / "inlinequery.py", "_paginate_waifu", {})

    def test_offset_parsing(self):
        self.assertEqual(self.parse("50"), 50)
        self.assertEqual(self.parse(""), 0)
        self.assertEqual(self.parse(None), 0)
        self.assertEqual(self.parse("bogus"), 0)
        self.assertEqual(self.parse("-12"), 0)
        self.assertEqual(self.parse("999999999"), 100000)

    def test_paginates_in_pages_of_fifty_with_next_offset(self):
        chars = [{"id": i} for i in range(120)]
        page, nxt = self.paginate(chars, None, 0)
        self.assertEqual(len(page), 50)
        self.assertEqual(nxt, "50")
        page, nxt = self.paginate(chars, None, 100)
        self.assertEqual(len(page), 20)
        self.assertEqual(nxt, "")

    def test_see_page_slices_ten(self):
        chars = [{"id": i} for i in range(30)]
        page, nxt = self.paginate(chars, 2, 0)
        self.assertEqual([c["id"] for c in page], list(range(10, 20)))
        self.assertEqual(nxt, "")


class CardPayloadTests(unittest.TestCase):
    def setUp(self):
        from collections import Counter
        ns = {
            "Counter": Counter,
            "premium_text": lambda html: html,
            "character_info_card": lambda *a, **kw: f"card::{a[0]}::{kw.get('heading')}",
        }
        self.payloads = _load_fn(
            WAIFU / "modules" / "inlinequery.py", "_waifu_card_payloads", ns
        )

    def test_char_id_is_raw_not_html_escaped(self):
        chars = [{"id": "a<b&c", "name": "N", "anime": "A", "rarity": "R"}]
        (_, _, char_id), = self.payloads(chars, None)
        self.assertEqual(char_id, "a<b&c")

    def test_collector_counts_are_pre_counted(self):
        chars = [{"id": "7", "name": "N", "anime": "A", "rarity": "R"}]
        user = {
            "id": 42,
            "first_name": "BEST.GOHAN",
            "characters": [{"id": "7"}, {"id": "7"}, {"id": "8"}, "junk"],
        }
        captured = {}

        def card(name, anime, rarity, character_id, **kwargs):
            captured["collector"] = kwargs.get("collector")
            return "caption"

        ns = {
            "Counter": __import__("collections").Counter,
            "premium_text": lambda html: html,
            "character_info_card": card,
        }
        payloads = _load_fn(
            WAIFU / "modules" / "inlinequery.py", "_waifu_card_payloads", ns
        )
        payloads(chars, user)
        owner_id, owner_name, count = captured["collector"]
        self.assertEqual((owner_id, owner_name, count), (42, "BEST.GOHAN", 2))


class InlineCollectorsContractTests(unittest.TestCase):
    def test_callback_prefix_is_shared_between_producer_and_handler(self):
        inline_src = (WAIFU / "modules" / "inlinequery.py").read_text(encoding="utf-8")
        check_src = (WAIFU / "modules" / "check.py").read_text(encoding="utf-8")
        self.assertIn('callback_data=f"whohaveit_{char_id}"', inline_src)
        self.assertIn("filters.regex('^whohaveit_')", check_src)

    def test_mtproto_card_uses_premium_button_path(self):
        src = (WAIFU / "modules" / "inlinequery.py").read_text(encoding="utf-8")
        self.assertIn("premium_button(", src)
        self.assertIn('emoji="USERS_GROUP"', src)
        self.assertIn("answer_inline_query", src)

    def test_who_have_it_edits_inline_messages_via_inline_api(self):
        src = (WAIFU / "modules" / "check.py").read_text(encoding="utf-8")
        self.assertIn("inline_message_id", src)
        self.assertIn("edit_inline_caption", src)
        self.assertIn("edit_inline_text", src)
        self.assertIn("rich_showcase_panel", src)
        self.assertIn("COLLECTOR OWNERS", src)

    def test_inline_collector_panel_uses_caption_safe_markup(self):
        src = (WAIFU / "modules" / "check.py").read_text(encoding="utf-8")
        self.assertIn("inline_caption", src)
        self.assertIn("<b>🏆 COLLECTOR OWNERS</b>", src)

    def test_anime_line_uses_shared_registry_key(self):
        rich_ui = (WAIFU / "unit" / "rich_ui.py").read_text(encoding="utf-8")
        registry = (MUSIC / "utils" / "premium_emoji.py").read_text(encoding="utf-8")
        self.assertIn("pe('ANIME')", rich_ui)
        self.assertNotIn('f"🎌 <b>Anime</b>', rich_ui)
        m = None
        for line in registry.splitlines():
            if line.strip().startswith('"ANIME"'):
                m = line
                break
        self.assertIsNotNone(m)
        # Registry id must be a real icon from the supplied supplemental pack.
        rijif = json.loads((MUSIC / "utils" / "emoji_pack_rijif.json").read_text(encoding="utf-8"))
        flat = json.dumps(rijif, ensure_ascii=False)
        reg_id = m.split("(")[1].split(",")[0].strip().strip('"')
        self.assertIn(reg_id, flat)


if __name__ == "__main__":
    unittest.main()

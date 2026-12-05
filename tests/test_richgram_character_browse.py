import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class RichgramCharacterBrowseTests(unittest.TestCase):
    def test_check_id_lookup_supports_legacy_numeric_and_zero_padded_ids(self):
        tree = ast.parse((ROOT / "waifu/aoiwaifu/modules/check.py").read_text(encoding="utf-8"))
        helper = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_character_id_candidates"
        )
        namespace = {}
        exec(compile(ast.Module(body=[helper], type_ignores=[]), "check.py", "exec"), namespace)
        candidates = namespace["_character_id_candidates"]
        self.assertEqual(candidates("1"), ["1", "01", 1])
        self.assertEqual(candidates("01"), ["01", 1])
        self.assertEqual(candidates("abc"), ["abc"])

    def test_character_dossier_and_owner_list_are_structured_richgram_panels(self):
        source = (ROOT / "waifu/aoiwaifu/modules/check.py").read_text(encoding="utf-8")
        # /check renders the Summon-bot-style card via the shared helper.
        self.assertIn("character_info_card(", source)
        self.assertIn("Character Info", source)
        # Owners list stays a structured showcase panel.
        self.assertIn("rich_showcase_panel(", source)
        self.assertIn("COLLECTOR OWNERS", source)
        self.assertIn("<p><i>Tap the button below", source)
        self.assertIn("reply_photo_panel(", source)
        self.assertIn("reply_video_panel(", source)
        rich_ui = (ROOT / "waifu/aoiwaifu/unit/rich_ui.py").read_text(encoding="utf-8")
        self.assertIn("def character_info_card(", rich_ui)
        self.assertIn("<blockquote>", rich_ui)

    def test_collection_card_matches_summon_bot_layout(self):
        harem = (ROOT / "waifu/aoiwaifu/modules/harem.py").read_text(encoding="utf-8")
        shop = (ROOT / "waifu/aoiwaifu/modules/shop.py").read_text(encoding="utf-8")
        self.assertIn("🎒 <b>{escape(user_first_name)}'s Collection</b>{title_mode}", harem)
        self.assertIn("(Total: {total_items:,})", harem)
        self.assertIn(" <b>{escape(str(anime))}</b>  {owned_in_anime}/{total_anime_chars}", harem)
        self.assertIn("⌠{rarity_emoji}⌡", harem)
        self.assertIn("◈ <code>", harem)
        self.assertIn("<b>Page: {page + 1}/{total_pages}</b>", harem)
        self.assertIn("harem_refresh", harem)  # Refresh button must stay on the card
        self.assertNotIn("PHOTO_URL[0]", harem)  # no random wallpaper — Summon parity
        self.assertIn("reply_media_panel", harem)  # cover media (fav char) sent like Summon
        self.assertIn("'🚫'", harem)           # disabled edge buttons at the extremes
        self.assertIn("switch_inline_query_current_chat=f'collection.{user_id}'", harem)
        self.assertIn("switch_inline_query_current_chat=f'collection.{user_id}.AMV'", harem)
        self.assertIn("'⬅️'", harem)
        self.assertIn("'➡️'", harem)
        self.assertIn("WELCOME TO SHOP", shop)
        self.assertIn("SELECT RARITY", shop)
        self.assertIn("Shop Character", shop)
        self.assertIn("Purchase Successful", shop)
        self.assertIn("character_info_card(", shop)
        self.assertIn("open_shop", shop)
        self.assertIn("purchase_hint", shop)
        self.assertIn("reply_photo_panel(", shop)


if __name__ == "__main__":
    unittest.main()

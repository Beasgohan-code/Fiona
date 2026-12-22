"""Every canonical rarity owns a stable, pack-backed custom emoji ID."""
import ast
import html
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rarity = load(ROOT / "waifu/aoiwaifu/unit/aoi_rarity.py", "rarity_emoji_test")
pack = load(ROOT / "music/AoiMusic/utils/custom_emoji_pack.py", "rarity_emoji_pack_test")


class RarityPremiumEmojiTests(unittest.TestCase):
    def test_every_canonical_rarity_has_a_different_pack_backed_id(self):
        self.assertEqual(set(rarity.RARITY_CUSTOM_EMOJI), set(rarity.rarity_map.values()))
        items = list(rarity.RARITY_CUSTOM_EMOJI.values())
        self.assertEqual(len(items), len(set(emoji_id for emoji_id, _ in items)))
        # Cinematic uses VIDEO_STREAM; Prismatic uses the user's supplied ID.
        valid_ids = {emoji_id for _, emoji_id in pack.CUSTOM_EMOJI_ENTRIES} | {"6066909517717709517", "6143380675983580579"}
        self.assertEqual(rarity.RARITY_CUSTOM_EMOJI["💠 Prismatic Edition"], ("6143380675983580579", "💠"))
        self.assertTrue(all(emoji_id in valid_ids and emoji_id.isdigit() for emoji_id, _ in items))
        self.assertEqual(rarity.rarity_emoji_id("not configured"), None)

    def test_each_html_label_uses_its_id_and_safe_fallback(self):
        for name, (emoji_id, fallback) in rarity.RARITY_CUSTOM_EMOJI.items():
            with self.subTest(rarity=name):
                rendered = rarity.rarity_premium_html(name)
                self.assertIn(f'<tg-emoji emoji-id="{emoji_id}">{html.escape(fallback)}</tg-emoji>', rendered)
                self.assertTrue(rendered.endswith(html.escape(name.split(maxsplit=1)[1])))
        self.assertEqual(rarity.rarity_premium_html("<legacy & rarity>"), "&lt;legacy &amp; rarity&gt;")

    def test_custom_entities_survive_rich_and_native_caption_conversion(self):
        helper = load(ROOT / "tests/test_anime_sets.py", "rarity_rich_converter_test")
        converter = helper._load_real_rich_converter()
        for name, (emoji_id, fallback) in rarity.RARITY_CUSTOM_EMOJI.items():
            with self.subTest(rarity=name):
                source = f"<b>{rarity.rarity_premium_html(name)}</b>"
                rich = converter["_beautify"](source)
                native, _ = converter["_rich_html_to_tg_html"](rich)
                self.assertIn(f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>', rich)
                self.assertIn(f'<emoji id="{emoji_id}">{fallback}</emoji>', native)

    def test_visible_emoji_is_upgraded_once_without_touching_code_or_entities(self):
        import re
        helper = load(ROOT / "tests/test_anime_sets.py", "emoji_converter_regression")
        converter = helper._load_real_rich_converter()
        converter["_EMOJI_RE"] = re.compile("❤️")
        converter["_EMOJI_SINGLE_RE"] = re.compile("❤")
        converter["pick_id"] = lambda _: "123"
        source = '<p>❤️ <code>❤️</code> <emoji id="777">❤️</emoji></p>'
        result = converter["_beautify"](source)
        self.assertEqual(result.count('<tg-emoji'), 1)
        self.assertIn('<tg-emoji emoji-id="123">❤️</tg-emoji>', result)
        self.assertIn('<code>❤️</code>', result)
        self.assertIn('<emoji id="777">❤️</emoji>', result)
        self.assertEqual(converter["_beautify"](result), result)

    def test_shop_picker_uses_matching_custom_ids(self):
        source = ROOT / "waifu/aoiwaifu/modules/shop.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        names = {"_rarity_button_icon", "build_shop_keyboard"}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        offered = [(name, name.split(maxsplit=1)[0]) for name in rarity.RARITY_NAMES
                   if name not in {"🎥 AMV Edition", "🎬 Cinematic Edition"}]
        scope = {"rarity_emoji_id": rarity.rarity_emoji_id, "SHOP_RARITIES": offered,
                 "InlineKeyboardMarkup": lambda rows: rows,
                 "premium_button": lambda label, **kw: (label, kw.get("emoji"))}
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), scope)
        buttons = [button for row in scope["build_shop_keyboard"]() for button in row]
        for name, _ in offered:
            self.assertIn((name.split(maxsplit=1)[1], rarity.rarity_emoji_id(name)), buttons)

    def test_admin_rarity_pickers_pass_the_corresponding_id(self):
        cases = (("waifu/aoiwaifu/admin/upload.py", "_upload_rarity_keyboard"),
                 ("waifu/aoiwaifu/admin/update.py", "_rarity_keyboard"))
        for path, name in cases:
            source = ROOT / path
            tree = ast.parse(source.read_text(encoding="utf-8"))
            fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
            scope = {"rarity_map": rarity.rarity_map, "rarity_emoji_id": rarity.rarity_emoji_id,
                     "InlineKeyboardMarkup": lambda rows: rows,
                     "premium_button": lambda label, **kw: (label, kw.get("emoji"), kw.get("callback_data"))}
            exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), "exec"), scope)
            buttons = [button for row in scope[name]("token") for button in row]
            for rarity_id, name in rarity.rarity_map.items():
                self.assertTrue(any(name in label and icon == rarity.rarity_emoji_id(name)
                                    and callback.endswith(f":{rarity_id}")
                                    for label, icon, callback in buttons if callback))

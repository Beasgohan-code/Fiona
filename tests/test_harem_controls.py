"""Focused collection keyboard and native-media caption tests."""
from __future__ import annotations

import ast
from pathlib import Path
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
HAREM_PATH = ROOT / "waifu/aoiwaifu/modules/harem.py"


class _Markup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


def _load_edit_harem_panel():
    tree = ast.parse(HAREM_PATH.read_text(encoding="utf-8"))
    helper = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_edit_harem_panel"
    )
    calls = []

    async def edit_media_caption(message, text, reply_markup=None):
        calls.append(("media", message, text, reply_markup))
        return True

    async def edit_panel(message, text, reply_markup=None):
        calls.append(("text", message, text, reply_markup))
        return True

    namespace = {
        "edit_media_caption": edit_media_caption,
        "edit_panel": edit_panel,
    }
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(HAREM_PATH), "exec"), namespace)
    return namespace["_edit_harem_panel"], calls


def _load_keyboard_helpers():
    tree = ast.parse(HAREM_PATH.read_text(encoding="utf-8"))
    helper_names = {
        "_build_harem_keyboard",
        "_build_rarity_filter_keyboard",
        "_build_rarity_filter_panel",
    }
    helpers = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in helper_names
    ]
    namespace = {
        "InlineKeyboardMarkup": _Markup,
        "premium_button": lambda text, **kwargs: types.SimpleNamespace(text=text, **kwargs),
        "rarity_map2": {
            "⚪ Common": "⚪",
            "🔵 Rare": "🔵",
            "⭐ Legendary": "⭐",
            "💮 Special Edition": "💮",
        },
        "rarity_emoji_id": lambda rarity: rarity,
        "tr": lambda text, _lang: text,
        "escape": lambda text: str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
        "rich_card": lambda title, body, emoji: f"{emoji} {title}\n{body}",
    }
    module = ast.Module(body=helpers, type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(HAREM_PATH), "exec"), namespace)
    return namespace


class HaremControlsTests(unittest.TestCase):
    def test_collection_keyboard_replaces_value_shortcut_with_rarity_filter(self):
        helpers = _load_keyboard_helpers()
        keyboard = helpers["_build_harem_keyboard"](
            user_id=77,
            page=0,
            total_pages=2,
            filter_rarity=None,
            anime_filter=None,
            lang="en",
        )
        buttons = [button for row in keyboard.inline_keyboard for button in row]
        callbacks = [getattr(button, "callback_data", None) for button in buttons]

        self.assertIn("Filter by rarity", [button.text for button in buttons])
        self.assertIn("harem_rarity_filter:77:0", callbacks)
        self.assertFalse(any(str(data).startswith("collectionvalue:") for data in callbacks if data))
        self.assertNotIn("Value summary", [button.text for button in buttons])
        self.assertIn("harem:1:77:None", callbacks)

    def test_rarity_picker_marks_current_choice_and_returns_to_collection(self):
        helpers = _load_keyboard_helpers()
        keyboard = helpers["_build_rarity_filter_keyboard"](
            user_id=77,
            current_filter="🔵 Rare",
            lang="en",
            return_page=1,
        )
        buttons = [button for row in keyboard.inline_keyboard for button in row]
        callbacks = [button.callback_data for button in buttons if getattr(button, "callback_data", None)]

        self.assertIn("✅ 🔵 Rare", [button.text for button in buttons])
        self.assertIn("set_rarity:77:🔵 Rare", callbacks)
        self.assertIn("set_rarity:77:None", callbacks)
        self.assertIn("harem:1:77:🔵 Rare", callbacks)

    def test_rarity_filter_panel_shows_current_selection(self):
        helpers = _load_keyboard_helpers()
        panel = helpers["_build_rarity_filter_panel"]("<Legendary>")
        self.assertIn("&lt;Legendary&gt;", panel)
        self.assertIn("applies immediately", panel)


class HaremMediaEditTests(unittest.IsolatedAsyncioTestCase):
    async def test_video_caption_edits_use_the_native_media_caption_path(self):
        edit_panel, calls = _load_edit_harem_panel()
        video_message = types.SimpleNamespace(video=object())

        self.assertTrue(await edit_panel(video_message, "Updated rarity filter", "keyboard"))
        self.assertEqual(calls, [("media", video_message, "Updated rarity filter", "keyboard")])

    async def test_text_collection_edits_keep_the_shared_panel_renderer(self):
        edit_panel, calls = _load_edit_harem_panel()
        text_message = types.SimpleNamespace()

        self.assertTrue(await edit_panel(text_message, "Updated rarity filter", "keyboard"))
        self.assertEqual(calls, [("text", text_message, "Updated rarity filter", "keyboard")])

    def test_rarity_picker_and_collection_updates_use_media_aware_editing(self):
        tree = ast.parse(HAREM_PATH.read_text(encoding="utf-8"))
        for function_name in ("harem_rarity_filter_callback", "display_harem"):
            function = next(
                node
                for node in tree.body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == function_name
            )
            calls = {
                node.func.id
                for node in ast.walk(function)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            }
            with self.subTest(function=function_name):
                self.assertIn("_edit_harem_panel", calls)
                self.assertNotIn("edit_panel", calls)


if __name__ == "__main__":
    unittest.main()

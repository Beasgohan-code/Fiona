"""Start-page and help-category actions use the green success button style."""
from __future__ import annotations

import ast
import asyncio
import html
import math
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Union

ROOT = Path(__file__).resolve().parents[1]
WAIFU_START = ROOT / "waifu/aoiwaifu/modules/start.py"
MUSIC_START = ROOT / "music/AoiMusic/utils/inline/start.py"
MUSIC_HELP = ROOT / "music/AoiMusic/plugins/bot/help.py"


def _load_functions(path, names, namespace):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    selected = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
    ]
    for node in selected:
        node.decorator_list = []
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def _button_capture(calls):
    def build(text, *args, **kwargs):
        button = {"text": text, **kwargs}
        if args:
            button["url"] = args[0]
        calls.append(button)
        return button

    return build


class WaifuHelpButtonColorTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_and_group_start_help_buttons_are_green(self):
        calls = []

        async def bot_me(_client):
            return SimpleNamespace(first_name="Nyxa", username="NyxaBot")

        namespace = {
            "_get_bot_me": bot_me,
            "premium_button": _button_capture(calls),
            "t": lambda key, _lang, **_kwargs: key,
            "get_lang_label": lambda _lang: "English",
            "get_uptime": lambda: "1h 2m 3s",
            "html": html,
            "time": time,
            "SUPPORT_CHAT": "https://t.me/support",
            "UPDATE_CHAT": "https://t.me/updates",
            "OWNER_USERNAME": "@owner",
        }
        _load_functions(
            WAIFU_START,
            {"generate_start_message", "generate_group_start_message"},
            namespace,
        )
        message = SimpleNamespace(
            date=None,
            chat=SimpleNamespace(id=-1001, title="Test group"),
        )

        await namespace["generate_start_message"](object(), message, lang="en")
        await namespace["generate_group_start_message"](object(), message, lang="en")

        help_buttons = [button for button in calls if button["text"] == "btn_help_commands"]
        self.assertEqual(len(help_buttons), 2)
        self.assertTrue(all(button["style"] == "SUCCESS" for button in help_buttons))

    def test_waifu_help_module_buttons_are_green(self):
        calls = []
        namespace = {
            "HELP_DATA": {"music": {"HELP_NAME": "Music"}, "admin": {"HELP_NAME": "Admin"}},
            "HELP_MODULE_EMOJIS": {},
            "DEFAULT_LANG": "en",
            "tr": lambda text, _lang: text,
            "premium_button": _button_capture(calls),
        }
        _load_functions(WAIFU_START, {"find_help_modules"}, namespace)
        namespace["find_help_modules"]("en")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(button["style"] == "SUCCESS" for button in calls))


class MusicHelpButtonColorTests(unittest.TestCase):
    def test_music_start_commands_and_help_links_are_green(self):
        calls = []
        namespace = {
            "Union": Union,
            "GITHUB_REPO": "",
            "SUPPORT_CHANNEL": "",
            "SUPPORT_GROUP": "",
            "app": SimpleNamespace(username="NyxaBot"),
            "rich_button": _button_capture(calls),
            "rich_url_button": _button_capture(calls),
            "rich_user_button": _button_capture(calls),
            "rich_button_row": lambda *_buttons: "",
        }
        _load_functions(MUSIC_START, {"_support_rows", "private_panel", "private_help_panel"}, namespace)
        labels = {
            "S_B_5": "Add to group",
            "S_B_2": "Settings",
            "S_B_8": "Commands",
            "S_B_1": "Open help",
            "ST_B_6": "Language",
            "S_B_6": "Repository",
            "S_B_7": "Owner",
        }
        namespace["private_panel"](labels, "NyxaBot")
        namespace["private_help_panel"](labels)

        help_buttons = [button for button in calls if button["text"] in {"Commands", "Open help"}]
        self.assertEqual(len(help_buttons), 2)
        self.assertTrue(all(button["style"] == "success" for button in help_buttons))

    def test_music_help_category_buttons_are_green_but_navigation_stays_primary(self):
        calls = []

        async def get_lang(_chat_id):
            return "en"

        namespace = {
            "ceil": math.ceil,
            "COLUMN_SIZE": 4,
            "NUM_COLUMNS": 3,
            "helpers": {"en": {}},
            "HELPABLE": {},
            "get_lang": get_lang,
            "_cells": lambda *_args: [("play", "help_helper(play,0,0)", "PLAY")],
            "rich_button": _button_capture(calls),
            "rich_button_row": lambda *_buttons: "",
            "rich_esc": lambda text: text,
        }
        _load_functions(MUSIC_HELP, {"paginate_modules"}, namespace)
        asyncio.run(namespace["paginate_modules"](0, -1001))

        category = next(button for button in calls if button["text"] == "play")
        navigation = next(button for button in calls if button["text"] == "ʙᴀᴄᴋ")
        self.assertEqual(category["style"], "success")
        self.assertEqual(navigation["style"], "primary")


if __name__ == "__main__":
    unittest.main()

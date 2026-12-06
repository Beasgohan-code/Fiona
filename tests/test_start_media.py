import ast
import unittest
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
START_FILE = ROOT / "waifu/aoiwaifu/modules/start.py"
MUSIC_START_FILE = ROOT / "music/AoiMusic/plugins/bot/start.py"
EN_STRINGS = ROOT / "music/strings/langs/en.yml"
START_KEYBOARD_FILE = ROOT / "music/AoiMusic/utils/inline/start.py"


def load_media_kind():
    tree = ast.parse(START_FILE.read_text(encoding="utf-8"))
    helper = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_start_media_kind"
    )
    namespace = {"Path": Path, "urlparse": urlparse}
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(START_FILE), "exec"), namespace)
    return namespace["_start_media_kind"]


def load_private_start_panel():
    tree = ast.parse(START_KEYBOARD_FILE.read_text(encoding="utf-8"))
    calls = []
    keyboard_rows = []

    def make_button(kind, text, **kwargs):
        calls.append((kind, text, kwargs))
        return f"<{kind}>{text}</{kind}>"

    def row(*buttons):
        keyboard_rows.append(buttons)
        return "<row>" + "".join(buttons) + "</row>"

    namespace = {
        "Union": __import__("typing").Union,
        "SUPPORT_CHANNEL": "https://t.me/updates",
        "SUPPORT_GROUP": "https://t.me/support",
        "rich_button": lambda text, **kwargs: make_button("callback", text, **kwargs),
        "rich_url_button": lambda text, url, **kwargs: make_button("url", text, url=url, **kwargs),
        "rich_user_button": lambda text, user_id, **kwargs: make_button("user", text, user_id=user_id, **kwargs),
        "rich_button_row": row,
    }
    for name in ("_support_rows", "private_panel"):
        function = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == name
        )
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(START_KEYBOARD_FILE), "exec"), namespace)
    return namespace["private_panel"], calls, keyboard_rows


class StartMediaTests(unittest.TestCase):
    def test_media_type_uses_url_path_not_query_string(self):
        media_kind = load_media_kind()
        self.assertEqual(media_kind("https://cdn.example/start.png?token=123"), "photo")
        self.assertEqual(media_kind("https://cdn.example/start.gif?expires=1"), "animation")
        self.assertEqual(media_kind("https://cdn.example/start.mp4?download=1"), "video")

    def test_start_add_button_is_renamed_and_character_link_is_removed(self):
        strings = EN_STRINGS.read_text(encoding="utf-8")
        start_source = MUSIC_START_FILE.read_text(encoding="utf-8")
        self.assertIn('S_B_5 : "➕ Add me"', strings)
        self.assertNotIn("Summon Me", strings)
        self.assertNotIn("Open character collection", start_source)
        self.assertNotIn("?start=waifu", start_source)

    def test_english_start_text_and_button_labels_are_readable(self):
        strings = EN_STRINGS.read_text(encoding="utf-8")
        start_line = next(line for line in strings.splitlines() if line.startswith("start_1 "))
        self.assertIn("<b>Hi! I'm {0}</b>", start_line)
        self.assertIn("Play HD audio", start_line)
        self.assertIn("Tap <b>Commands</b> below", start_line)
        self.assertIn('S_B_3 : "Support"', strings)
        self.assertIn('S_B_4 : "Updates"', strings)
        self.assertIn('S_B_8 : "Commands"', strings)

    def test_private_start_restores_the_compact_classic_four_button_layout(self):
        panel, calls, rows = load_private_start_panel()
        strings = {
            "S_B_5": "Add me",
            "S_B_4": "Updates",
            "S_B_3": "Support",
            "S_B_8": "Commands",
        }

        rendered = panel(strings, "nyxa_bot", OWNER=12345)

        self.assertEqual([text for _kind, text, _kwargs in calls], ["Add me", "Updates", "Support", "Commands"])
        self.assertEqual([len(row_items) for row_items in rows], [1, 2, 1])
        self.assertEqual(calls[-1][2]["callback_data"], "settings_back_helper")
        self.assertNotIn("nyxa:home:", rendered)
        self.assertNotIn("Music · play & queue", rendered)

    def test_failed_remote_media_send_has_local_and_text_fallbacks(self):
        tree = ast.parse(START_FILE.read_text(encoding="utf-8"))
        sender = next(
            node
            for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "send_media_message"
        )
        calls = {
            node.func.id if isinstance(node.func, ast.Name) else node.func.attr
            for node in ast.walk(sender)
            if isinstance(node, ast.Call)
        }
        self.assertIn("_download_start_media", calls)
        self.assertIn("reply_panel", calls)


if __name__ == "__main__":
    unittest.main()

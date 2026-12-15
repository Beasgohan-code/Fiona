"""Regression coverage for notice entities and language phrase rendering."""
import ast
import html
import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import yaml

ROOT = Path(__file__).resolve().parents[1]
RICH = ROOT / "music/AoiMusic/utils/rich_msg.py"
LANG = ROOT / "waifu/aoiwaifu/unit/aoi_lang.py"


def load_rich():
    tree = ast.parse(RICH.read_text(encoding="utf-8"))
    funcs = {"rich_esc", "not_hm", "send_note"}
    nodes = [n for n in tree.body if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in funcs)
             or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_TAG_KEEP_RE" for t in n.targets))]
    namespace = {"re": re, "rich_heading": lambda text, **kw: text, "pemoji": lambda text: text,
                 "rich_note": lambda text: f"<blockquote>{text}</blockquote>", "rich_button_row": lambda *args, **kwargs: "",
                 "rich_button": lambda *args, **kwargs: "", "send_rich": AsyncMock(return_value=10)}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(RICH), "exec"), namespace)
    return namespace


class LanguageRenderingTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_notice_renders_ampersand_once(self):
        rich = load_rich()
        start = yaml.safe_load((ROOT / "music/strings/langs/en.yml").read_text(encoding="utf-8"))["start_7"]
        await rich["send_note"](7, start.format("5 minutes"))
        content = rich["send_rich"].await_args.args[1]
        self.assertIn("alive &amp; ready", content)
        self.assertNotIn("&amp;amp;", content)
        self.assertIn("alive & ready", html.unescape(content))
        self.assertIn("5 minutes", content)
        self.assertEqual(content.count("<blockquote>"), 1)

    async def test_notice_preserves_entities_but_escapes_unsupported_tags(self):
        rich = load_rich()
        await rich["send_note"](7, "A & B &amp; C <script>x</script> &lt;b&gt;")
        content = rich["send_rich"].await_args.args[1]
        self.assertIn("A &amp; B &amp; C", content)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", content)
        self.assertIn("&lt;b&gt;", content)
        self.assertEqual(rich["rich_esc"]("&amp;"), "&amp;amp;")

    async def test_locales_remain_valid_and_placeholders_remain(self):
        for path in (ROOT / "music/strings/langs").glob("*.yml"):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertIn("{0}", data["start_7"], str(path))
        ml = yaml.safe_load((ROOT / "music/strings/langs/ml.yml").read_text(encoding="utf-8"))
        self.assertIn("പ്രവർത്തന", ml["start_7"])

    async def test_phrase_replacements_are_single_pass_and_longest_first(self):
        tree = ast.parse(LANG.read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "translate_text_phrases")
        for arg in fn.args.args:
            arg.annotation = None
        fn.returns = None
        ns = {"DEFAULT_LANG": "en", "normalize_lang_code": lambda x: x, "load_all_languages": lambda: None,
              "_SORTED_PHRASES": {"xx": [("hello world", "hello translated"), ("hello", "hola")]},
              "_PHRASE_PATTERNS": {}, "_LANG_DATA": {}, "re": re}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(LANG), "exec"), ns)
        self.assertEqual(ns["translate_text_phrases"]("hello world, hello", "xx"), "hello translated, hola")
        self.assertEqual(ns["translate_text_phrases"]("hello", "en"), "hello")

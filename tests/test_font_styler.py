"""Tests for Unicode font transformations and the interactive style command."""
from __future__ import annotations

import ast
import asyncio
import html
import importlib.util
import secrets
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
STYLES_PATH = ROOT / "waifu/aoiwaifu/unit/font_styles.py"
HANDLER_PATH = ROOT / "waifu/aoiwaifu/modules/font_styler.py"


def _load_styles():
    spec = importlib.util.spec_from_file_location("font_styles_test", STYLES_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeTTLCache(dict):
    def __init__(self, *, maxsize, ttl):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl


class _FakeButton:
    def __init__(self, text, callback_data=None):
        self.text = text
        self.callback_data = callback_data


class _FakeMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


def _load_handlers():
    tree = ast.parse(HANDLER_PATH.read_text(encoding="utf-8"))
    assignment_names = {"MAX_TEXT_LENGTH", "_PAGE_SIZE", "_PREVIEW_TTL_SECONDS", "_PREVIEWS"}
    function_names = {
        "_extract_text",
        "_keyboard",
        "_preview",
        "_usage",
        "font_command",
        "style_command",
        "font_style_callback",
        "_handle_font_callback",
    }
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in assignment_names
            for target in node.targets
        ):
            nodes.append(node)
        elif isinstance(node, ast.AsyncFunctionDef) and node.name in function_names:
            node.decorator_list = []
            nodes.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in function_names:
            node.decorator_list = []
            nodes.append(node)

    styles = _load_styles()
    replies = []
    edits = []

    async def reply_panel(_message, content, reply_markup=None, **_kwargs):
        replies.append((content, reply_markup))

    def rich_card(title, body, emoji=""):
        return f"<b>{emoji} {title}</b>\n{body}"

    async def edit_panel(message, content, reply_markup=None):
        edits.append((message.chat.id, message.id, content, reply_markup))
        return True

    namespace = {
        "html": html,
        "secrets": secrets,
        "TTLCache": _FakeTTLCache,
        "Message": object,
        "CallbackQuery": object,
        "InlineKeyboardButton": _FakeButton,
        "InlineKeyboardMarkup": _FakeMarkup,
        "ParseMode": SimpleNamespace(HTML="HTML"),
        "STYLE_LABELS": styles.STYLE_LABELS,
        "STYLE_ALIASES": styles.STYLE_ALIASES,
        "apply_style": styles.apply_style,
        "reply_panel": reply_panel,
        "rich_card": rich_card,
        "edit_panel": edit_panel,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(HANDLER_PATH), "exec"), namespace)
    namespace["replies"] = replies
    namespace["edits"] = edits
    return namespace


class FontStyleTests(unittest.TestCase):
    def setUp(self):
        self.styles = _load_styles()

    def test_supported_styles_transform_ascii_and_preserve_other_characters(self):
        self.assertEqual(self.styles.apply_style("Hello 123!", "bold"), "𝐇𝐞𝐥𝐥𝐨 𝟏𝟐𝟑!")
        self.assertEqual(self.styles.apply_style("Hi!", "fullwidth"), "Ｈｉ！")
        self.assertEqual(self.styles.apply_style("hello?", "small_caps"), "ʜᴇʟʟᴏ?")
        self.assertEqual(self.styles.apply_style("a b", "circled"), "ⓐ ⓑ")
        self.assertEqual(self.styles.apply_style("Hi!", "monospace").endswith("!"), True)

    def test_aliases_and_invalid_style_names(self):
        self.assertEqual(
            self.styles.apply_style("Hi", "bold-italic"),
            self.styles.apply_style("Hi", "bold_italic"),
        )
        self.assertEqual(self.styles.apply_style("Hi! 😀", "strike"), "H̶i̶! 😀")
        self.assertEqual(self.styles.apply_style("Hi", "outline"), self.styles.apply_style("Hi", "double"))
        with self.assertRaises(ValueError):
            self.styles.apply_style("Hi", "not-a-font")

    def test_style_tables_cover_each_advertised_name(self):
        self.assertEqual(set(self.styles.STYLE_LABELS), set(self.styles._STYLE_MAPS))
        self.assertGreaterEqual(len(self.styles.STYLE_LABELS), 30)


class FontHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module = _load_handlers()
        self.message = SimpleNamespace(
            command=["font"],
            from_user=SimpleNamespace(id=12),
            reply_to_message=None,
        )

    async def test_font_preview_escapes_user_text_and_builds_style_buttons(self):
        self.message.command = ["font", "<hello>"]
        await self.module["font_command"](object(), self.message)
        content, markup = self.module["replies"][-1]
        self.assertIn("&lt;𝐡𝐞𝐥𝐥𝐨&gt;", content)
        self.assertEqual(len(markup.inline_keyboard), 5)
        token = next(iter(self.module["_PREVIEWS"]))
        self.assertEqual(self.module["_PREVIEWS"][token]["user_id"], 12)

    async def test_preserves_whitespace_in_typed_text(self):
        self.message.command = ["font", "Hello", "world", "again"]
        self.message.text = "/font Hello  world\nagain"
        await self.module["font_command"](object(), self.message)
        token = next(iter(self.module["_PREVIEWS"]))
        self.assertEqual(self.module["_PREVIEWS"][token]["text"], "Hello  world\nagain")
        self.message.command = ["style", "bold", "Hello", "world"]
        self.message.text = "/style bold Hello  world"
        await self.module["style_command"](object(), self.message)
        self.assertIn("𝐇𝐞𝐥𝐥𝐨  𝐰𝐨𝐫𝐥𝐝", self.module["replies"][-1][0])

    async def test_concurrent_preview_updates_do_not_race(self):
        self.message.command = ["font", "Hello"]
        await self.module["font_command"](object(), self.message)
        token = next(iter(self.module["_PREVIEWS"]))
        entered, release = asyncio.Event(), asyncio.Event()
        answers = []

        async def slow_edit(*args, **kwargs):
            entered.set()
            await release.wait()
            return True

        async def answer(text, **kwargs):
            answers.append(text)

        self.module["edit_panel"] = slow_edit
        query = SimpleNamespace(data=f"font:{token}:script", from_user=SimpleNamespace(id=12),
                                message=SimpleNamespace(chat=SimpleNamespace(id=-1001), id=55), answer=answer)
        task = asyncio.create_task(self.module["font_style_callback"](object(), query))
        await entered.wait()
        await self.module["font_style_callback"](object(), query)
        self.assertIn("Please wait", answers[-1])
        release.set()
        await task
        self.assertFalse(self.module["_PREVIEWS"][token]["busy"])
        self.assertEqual(self.module["_PREVIEWS"][token]["style"], "script")

    async def test_failed_edit_keeps_preview_reusable(self):
        self.message.command = ["font", "Hello"]
        await self.module["font_command"](object(), self.message)
        token = next(iter(self.module["_PREVIEWS"]))
        answers = []

        async def failed_edit(*args, **kwargs):
            return False

        async def answer(text, **kwargs):
            answers.append(text)

        self.module["edit_panel"] = failed_edit
        query = SimpleNamespace(data=f"font:{token}:script", from_user=SimpleNamespace(id=12),
                                message=SimpleNamespace(chat=SimpleNamespace(id=-1001), id=55), answer=answer)
        await self.module["font_style_callback"](object(), query)
        self.assertIn("Couldn't update", answers[-1])
        self.assertEqual(self.module["_PREVIEWS"][token]["style"], "bold")
        self.assertFalse(self.module["_PREVIEWS"][token]["busy"])

    async def test_style_command_can_transform_replied_text(self):
        self.message.command = ["style", "italic"]
        self.message.reply_to_message = SimpleNamespace(text="Hello!")
        await self.module["style_command"](object(), self.message)
        content, _ = self.module["replies"][-1]
        self.assertIn("𝐻𝑒𝑙𝑙𝑜!", content)

    async def test_preview_callbacks_are_limited_to_the_requesting_user(self):
        self.message.command = ["font", "Hello"]
        await self.module["font_command"](object(), self.message)
        token = next(iter(self.module["_PREVIEWS"]))
        answers = []

        async def answer(text, **kwargs):
            answers.append((text, kwargs))

        query = SimpleNamespace(
            data=f"font:{token}:script",
            from_user=SimpleNamespace(id=99),
            answer=answer,
        )
        await self.module["font_style_callback"](object(), query)
        self.assertEqual(self.module["edits"], [])
        self.assertTrue(answers[-1][1].get("show_alert"))

    async def test_pages_preserve_selected_style_and_stay_private(self):
        self.message.command = ["font", "Hello"]
        await self.module["font_command"](object(), self.message)
        token = next(iter(self.module["_PREVIEWS"]))
        answers = []

        async def answer(text, **kwargs):
            answers.append(text)

        query = SimpleNamespace(data=f"font:{token}:next", from_user=SimpleNamespace(id=12),
                                message=SimpleNamespace(chat=SimpleNamespace(id=-1001), id=55), answer=answer)
        await self.module["font_style_callback"](object(), query)
        self.assertEqual(self.module["_PREVIEWS"][token]["page"], 1)
        self.assertIn("Bold", self.module["edits"][-1][2])
        self.assertEqual(answers[-1], "Page updated.")
        query.data = f"font:{token}:strike"
        await self.module["font_style_callback"](object(), query)
        self.assertIn("H̶e̶l̶l̶o̶", self.module["edits"][-1][2])
        self.assertEqual(self.module["_PREVIEWS"][token]["page"], 1)

    async def test_requesting_user_can_change_the_preview(self):
        self.message.command = ["font", "Hello"]
        await self.module["font_command"](object(), self.message)
        token = next(iter(self.module["_PREVIEWS"]))
        answers = []

        async def answer(text, **kwargs):
            answers.append((text, kwargs))

        query = SimpleNamespace(
            data=f"font:{token}:script",
            from_user=SimpleNamespace(id=12),
            message=SimpleNamespace(chat=SimpleNamespace(id=-1001), id=55),
            answer=answer,
        )
        await self.module["font_style_callback"](object(), query)
        self.assertEqual(self.module["edits"][0][:2], (-1001, 55))
        self.assertIn("Script", self.module["edits"][0][2])
        self.assertEqual(answers[-1][0], "Script style applied.")


if __name__ == "__main__":
    unittest.main()

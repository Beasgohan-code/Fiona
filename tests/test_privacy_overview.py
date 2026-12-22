"""The privacy command must contain useful details with or without a policy URL."""
import ast
import html
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

PATH = Path(__file__).resolve().parents[1] / "music/AoiMusic/plugins/bot/privacy.py"


def load_privacy(policy="", support=""):
    tree = ast.parse(PATH.read_text(encoding="utf-8"))
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "PRIVACY_SECTIONS" for t in node.targets):
            nodes.append(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node.decorator_list = []
            node.returns = None
            for arg in node.args.args:
                arg.annotation = None
            nodes.append(node)
    calls = []

    def button(label, url, **kwargs):
        calls.append((label, url))
        return f"[button:{label}]"

    namespace = {"html": html, "urlsplit": urlsplit, "app": SimpleNamespace(name="Nyxa <Bot>"),
                 "config": SimpleNamespace(PRIVACY_LINK=policy, SUPPORT_GROUP=support),
                 "pemoji": lambda emoji: emoji, "rich_heading": lambda text, **_: text,
                 "rich_url_button": button, "rich_button_row": lambda *buttons: "".join(buttons),
                 "send_rich": AsyncMock(return_value=1), "ParseMode": SimpleNamespace(DISABLED="disabled"),
                 "logger": logging.getLogger("privacy-test")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(PATH), "exec"), namespace)
    namespace["buttons"] = calls
    return namespace


class PrivacyTests(unittest.IsolatedAsyncioTestCase):
    async def test_content_present_without_policy_and_safe_buttons(self):
        module = load_privacy(support="https://t.me/Nyxa_official")
        message = SimpleNamespace(chat=SimpleNamespace(id=7), reply_text=AsyncMock())
        await module["privacy"](None, message)
        content = module["send_rich"].await_args.args[1]
        for section in ("What Nyxa receives", "What may be saved", "External services", "Retention and requests"):
            self.assertIn(section, content)
        self.assertIn("Nyxa &lt;Bot&gt;", content)
        self.assertEqual(module["buttons"], [("Support", "https://t.me/Nyxa_official")])
        message.reply_text.assert_not_awaited()

    async def test_normal_telegram_conversion_keeps_all_sections(self):
        import importlib.util
        helper = PATH.parents[4] / "tests/test_anime_sets.py"
        spec = importlib.util.spec_from_file_location("privacy_converter_helper", helper)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        converter = module._load_real_rich_converter()
        native, image = converter["_rich_html_to_tg_html"](load_privacy()["privacy_html"]())
        self.assertIsNone(image)
        for section in ("What Nyxa receives", "What may be saved", "External services", "Retention and requests"):
            self.assertIn(section, native)
        self.assertIn("Support", native)

    async def test_invalid_urls_are_not_buttons_and_plain_fallback_has_details(self):
        module = load_privacy("javascript:alert(1)", "https://t.me/Nyxa_official")
        module["send_rich"].return_value = None
        message = SimpleNamespace(chat=SimpleNamespace(id=7), reply_text=AsyncMock())
        await module["privacy"](None, message)
        text = message.reply_text.await_args.args[0]
        self.assertIn("What may be saved", text)
        self.assertIn("External services", text)
        self.assertIn("https://t.me/Nyxa_official", text)
        self.assertNotIn("javascript:", text)
        self.assertEqual(message.reply_text.await_args.kwargs["parse_mode"], "disabled")

    async def test_rich_exception_falls_back_and_valid_policy_is_available(self):
        module = load_privacy("https://example.org/privacy", "")
        module["send_rich"].side_effect = RuntimeError("transport")
        message = SimpleNamespace(chat=SimpleNamespace(id=7), reply_text=AsyncMock())
        with self.assertLogs("privacy-test", level="WARNING"):
            await module["privacy"](None, message)
        self.assertIn("https://example.org/privacy", message.reply_text.await_args.args[0])
        self.assertEqual(module["buttons"], [("Privacy policy", "https://example.org/privacy")])

"""Behavior and UI-safety coverage for the Waifu collection-value command."""
from __future__ import annotations

import ast
import importlib.util
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "waifu/aoiwaifu/modules/collection_value.py"


class _FakeApp:
    @staticmethod
    def _decorator(*_args, **_kwargs):
        def decorate(function):
            return function

        return decorate

    on_message = _decorator
    on_callback_query = _decorator


class _FakeCollection:
    def __init__(self):
        self.document = None
        self.error = None

    async def find_one(self, _query):
        if self.error:
            raise self.error
        return self.document


class _FakeMessage:
    def __init__(self, user_id=7):
        self.from_user = types.SimpleNamespace(id=user_id)
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return self


class _FakeQuery:
    def __init__(self, data, user_id=7):
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id)
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


def _table(headers, rows):
    head = "".join(f"<th>{item}</th>" for item in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


@contextmanager
def _loaded_module():
    collection = _FakeCollection()
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.enums = types.SimpleNamespace(ParseMode=types.SimpleNamespace(HTML="html"))
    pyrogram.filters = types.SimpleNamespace(
        command=lambda *_args, **_kwargs: object(),
        regex=lambda *_args, **_kwargs: object(),
    )

    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.app = _FakeApp()
    aoiwaifu.user_collection = collection

    admin_package = types.ModuleType("aoiwaifu.admin")
    admin_package.__path__ = []
    blocklist = types.ModuleType("aoiwaifu.admin.blocklist")

    async def is_user_blocklisted(_user_id):
        return False

    blocklist.is_user_blocklisted = is_user_blocklisted
    modules_package = types.ModuleType("aoiwaifu.modules")
    modules_package.__path__ = []
    shop = types.ModuleType("aoiwaifu.modules.shop")
    shop.LEGACY_RARITY_PRICE = {"🎇 New Year Edition": 600_000, "🎍 Festival Edition": 600_000}
    shop.RARITY_PRICE = {
        "⚪ Common": 100,
        "🔵 Rare": 500,
        "<Legendary>": 2000,
    }
    unit_package = types.ModuleType("aoiwaifu.unit")
    unit_package.__path__ = []
    rarity_module = types.ModuleType("aoiwaifu.unit.aoi_rarity")
    import html
    rarity_module.rarity_premium_html = html.escape
    language = types.ModuleType("aoiwaifu.unit.aoi_lang")

    async def get_effective_lang(_message):
        return "en"

    language.get_effective_lang = get_effective_lang
    language.tr = lambda text, _lang: text
    language.tr_panel = lambda text, _lang: text
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.premium_text = lambda text: text
    rich_ui.reply_notice = lambda message, text: message.reply_text(text)
    rich_ui.reply_panel = lambda message, text, **kwargs: message.reply_text(text, **kwargs)
    rich_ui.rich_card = lambda title, body, _emoji: f"<h4>{title}</h4>\n{body}"
    rich_ui.rich_table = _table

    stubs = {
        "pyrogram": pyrogram,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.admin": admin_package,
        "aoiwaifu.admin.blocklist": blocklist,
        "aoiwaifu.modules": modules_package,
        "aoiwaifu.modules.shop": shop,
        "aoiwaifu.unit": unit_package,
        "aoiwaifu.unit.aoi_rarity": rarity_module,
        "aoiwaifu.unit.aoi_lang": language,
        "aoiwaifu.unit.rich_ui": rich_ui,
    }
    module = types.ModuleType("collection_value_under_test")
    with patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location(module.__name__, MODULE_PATH)
        spec.loader.exec_module(module)
        yield module, collection


class CollectionValueTests(unittest.IsolatedAsyncioTestCase):
    def test_summary_normalizes_ids_and_excludes_malformed_rows(self):
        with _loaded_module() as (module, _collection):
            self.assertEqual(module._character_id({"id": "9" * 5000}), "9" * 128)
            summary = module._summarize_collection(
                [
                    {"id": 1, "name": "Common one", "rarity": "⚪ Common"},
                    {"id": "001", "name": "Common duplicate", "rarity": "⚪ Common"},
                    {"id": 2, "name": "Rare", "rarity": "🔵 Rare"},
                    {"id": 3, "name": "<Top & card>", "rarity": "<Legendary>"},
                    None,
                    {"name": "missing id", "rarity": "⚪ Common"},
                    {"id": "  ", "rarity": "⚪ Common"},
                ]
            )

            self.assertEqual(summary["copies"], 4)
            self.assertEqual(summary["unique"], 3)
            self.assertEqual(summary["duplicates"], 1)
            self.assertEqual(summary["ignored"], 3)
            self.assertEqual(summary["total_value"], 2700)
            self.assertEqual(summary["unique_value"], 2600)
            self.assertEqual(summary["rarity_counts"]["⚪ Common"], 2)
            self.assertEqual(summary["highest_card"]["name"], "<Top & card>")

    def test_amv_collection_estimate_uses_actual_reference_value(self):
        tree = ast.parse((ROOT / "waifu/aoiwaifu/modules/shop.py").read_text(encoding="utf-8"))
        prices = next(ast.literal_eval(node.value) for node in tree.body
                      if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "RARITY_PRICE" for target in node.targets))
        with _loaded_module() as (module, _collection):
            module.RARITY_PRICE = prices
            summary = module._summarize_collection([
                {"id": 1, "name": "AMV", "rarity": "🎥 AMV Edition"},
                {"id": 1, "name": "AMV copy", "rarity": "🎥 AMV Edition"},
            ])
            self.assertEqual(summary["total_value"], 10_000_000)
            self.assertEqual(summary["unique_value"], 5_000_000)
            panel = module._build_collection_value_panel(summary, "en")
            self.assertIn("10,000,000", panel)
            self.assertIn("spawn-only", panel)
            mixed = module._summarize_collection([
                {"id": 2, "name": "Common", "rarity": "⚪ Common"},
                {"id": 3, "name": "Limited", "rarity": "🔮 Limited Edition"},
            ])
            self.assertEqual(mixed["total_value"], 3_520_000)

    def test_legacy_cards_keep_their_value_without_being_reclassified(self):
        with _loaded_module() as (module, _collection):
            summary = module._summarize_collection([
                {"id": 1, "rarity": "🎇 New Year Edition"},
                {"id": 2, "rarity": "🎍 Festival Edition"},
            ])
            self.assertEqual(summary["total_value"], 1_200_000)
            self.assertEqual(summary["rarity_counts"]["🎇 New Year Edition"], 1)

    def test_value_panel_keeps_formatting_and_escapes_collection_content(self):
        with _loaded_module() as (module, _collection):
            summary = module._summarize_collection(
                [{"id": 4, "name": "<Top & card>", "rarity": "<Legendary>"}]
            )
            panel = module._build_collection_value_panel(summary, "en")

            self.assertIn("<table>", panel)
            self.assertIn("<b>2,000</b> coins", panel)
            self.assertIn("&lt;Top &amp; card&gt;", panel)
            self.assertIn("&lt;Legendary&gt;", panel)
            self.assertNotIn("&lt;b&gt;", panel, "rich markup must not be escaped as literal text")
            self.assertIn("not a guaranteed sale price", panel)

    async def test_command_returns_rarity_breakdown_and_handles_database_errors(self):
        with _loaded_module() as (module, collection):
            collection.document = {
                "id": 7,
                "characters": [
                    {"id": 1, "name": "Common", "rarity": "⚪ Common"},
                    {"id": 1, "name": "Common copy", "rarity": "⚪ Common"},
                    {"id": 2, "name": "Rare", "rarity": "🔵 Rare"},
                ],
            }
            message = _FakeMessage()
            await module.collection_value(None, message)
            self.assertIn("RARITY BREAKDOWN", message.replies[-1][0])
            self.assertIn("3</b>", message.replies[-1][0])
            self.assertEqual(message.replies[-1][1]["parse_mode"], "html")

            collection.error = RuntimeError("database offline")
            failed = _FakeMessage()
            await module.collection_value(None, failed)
            self.assertIn("couldn't load", failed.replies[-1][0])

    async def test_harem_value_shortcut_is_private_to_the_collection_owner(self):
        with _loaded_module() as (module, collection):
            collection.document = {
                "id": 7,
                "characters": [{"id": 1, "name": "Common", "rarity": "⚪ Common"}],
            }
            other_user = _FakeQuery("collectionvalue:7", user_id=8)
            await module.collection_value_callback(None, other_user)
            self.assertIn("another collector", other_user.answers[-1][0])
            self.assertTrue(other_user.answers[-1][1])

            owner = _FakeQuery("collectionvalue:7", user_id=7)
            await module.collection_value_callback(None, owner)
            self.assertIn("100 coins", owner.answers[-1][0])
            self.assertTrue(owner.answers[-1][1])


if __name__ == "__main__":
    unittest.main()

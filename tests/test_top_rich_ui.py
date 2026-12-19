"""Leaderboard rich buttons, media fallback and accurate personal standings."""
import ast
import asyncio
import html
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
RANK = ROOT / "waifu/aoiwaifu/modules/rank.py"
RICH = ROOT / "music/AoiMusic/utils/rich_msg.py"
UI = ROOT / "waifu/aoiwaifu/unit/rich_ui.py"


def load_functions(path, names, namespace, assignments=()):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            node.decorator_list = []
            node.returns = None
            for arg in node.args.args:
                arg.annotation = None
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in assignments for t in node.targets):
            nodes.append(node)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def load_rich_and_rank():
    scope = {"re": re, "html": html, "_html_mod": html}
    load_functions(RICH, {"_attr_escape", "rich_button", "rich_button_row", "_parse_button_label_and_icon",
                          "_build_normal_button", "_extract_inline_keyboard"}, scope,
                   {"_TG_BTN_ROW_RE", "_TG_BTN_RE", "_TG_ATTR_RE", "_TG_EMOJI_ID_RE", "_TG_INNER_TAG_RE"})
    load_functions(RANK, {"leaderboard_buttons", "_medal", "_bounded_name", "rank_row", "_rank_table"}, scope)
    return scope


def fake_pyrogram_modules():
    pyrogram = types.ModuleType("pyrogram")
    pyrotypes = types.ModuleType("pyrogram.types")
    pyrotypes.InlineKeyboardMarkup = lambda rows: SimpleNamespace(inline_keyboard=rows)
    pyrogram.types = pyrotypes
    premium = types.ModuleType("AoiMusic.utils.premium_emoji")
    premium.BLANK_BTN_TEXT = " "
    premium.pbtn = lambda text, **kwargs: SimpleNamespace(text=text, **kwargs)
    return {"pyrogram": pyrogram, "pyrogram.types": pyrotypes, "AoiMusic.utils.premium_emoji": premium}


class RichTopTests(unittest.IsolatedAsyncioTestCase):
    async def test_buttons_are_rich_small_caps_and_extract_to_working_tabs(self):
        scope = load_rich_and_rank()
        buttons = scope["leaderboard_buttons"]("top")
        self.assertIn('<tg-button-row', buttons)
        self.assertIn('ᴄᴏʟʟᴇᴄᴛᴏʀꜱ', buttons)
        self.assertIn('data="top"', buttons)
        with patch.dict(sys.modules, fake_pyrogram_modules()):
            body, markup = scope["_extract_inline_keyboard"]("<b>Top</b>" + buttons)
        self.assertEqual(body, "<b>Top</b>")
        self.assertEqual([b.callback_data for row in markup.inline_keyboard for b in row],
                         ["top", "top_group", "mtop", "dollars", "amv"])
        self.assertEqual(markup.inline_keyboard[0][0].style, "SUCCESS")
        rows = [scope["rank_row"](1, "<evil>", "22", you=True)]
        result = scope["_rank_table"](rows, "CARDS")
        self.assertTrue(result.startswith("<blockquote>"))
        self.assertIn("&lt;evil&gt;", result)
        self.assertLessEqual(len(scope["_bounded_name"]("&" * 100)), 25)

    async def test_photo_and_edit_fallback_keep_extracted_buttons(self):
        scope = load_rich_and_rank()
        sent = AsyncMock(return_value=None)
        scope.update({"media_kind": lambda _: "photo", "_send_rich_reply": sent,
                      "premium_text": lambda text: text, "_native_caption": lambda text: text,
                      "_rich_html_to_tg_html": lambda text: (text, None),
                      "edit_rich": AsyncMock(return_value=False),
                      "ParseMode": SimpleNamespace(HTML="html", DISABLED="disabled")})
        load_functions(UI, {"reply_media_panel", "edit_panel"}, scope)
        message = SimpleNamespace(chat=SimpleNamespace(id=1), id=42, reply_photo=AsyncMock(return_value="sent"),
                                  edit_caption=AsyncMock(), edit_text=AsyncMock())
        body = "<b>Ranking</b>" + scope["leaderboard_buttons"]("top")
        with patch.dict(sys.modules, fake_pyrogram_modules()):
            self.assertEqual(await scope["reply_media_panel"](message, "https://example.org/a.jpg", body), "sent")
            self.assertIn('<img src="https://example.org/a.jpg"/>', sent.await_args.args[1])
            kwargs = message.reply_photo.await_args.kwargs
            self.assertNotIn("<tg-button", kwargs["caption"])
            self.assertEqual(kwargs["reply_markup"].inline_keyboard[0][0].callback_data, "top")
            self.assertTrue(await scope["edit_panel"](message, body))
            self.assertNotIn("<tg-button", message.edit_caption.await_args.kwargs["caption"])
            self.assertEqual(message.edit_caption.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data, "top")

    async def test_failed_panel_edit_answers_callback(self):
        scope = {"edit_panel": AsyncMock(return_value=False), "tr_panel": lambda text, lang: text,
                 "get_effective_lang": AsyncMock(return_value="en"), "leaderboard_buttons": lambda _: "buttons",
                 "MessageNotModified": type("MessageNotModified", (Exception,), {})}
        load_functions(RANK, {"update_caption"}, scope)
        query = SimpleNamespace(message=object(), answer=AsyncMock())
        await scope["update_caption"](query, "content", "top")
        self.assertTrue(query.answer.await_args.kwargs["show_alert"])

    async def test_blocked_and_unregistered_users_have_no_false_standing(self):
        scope = {"_METRIC_SPECS": {"characters": ("expr", "💠", "cards")},
                 "user_collection": SimpleNamespace(find_one=AsyncMock(return_value=None))}
        load_functions(RANK, {"_personal_metric"}, scope)
        self.assertIsNone(await scope["_personal_metric"](10, [10], "characters"))
        scope["user_collection"].find_one.assert_not_awaited()
        self.assertIsNone(await scope["_personal_metric"](10, [], "characters"))

    async def test_tied_scores_use_same_id_order_as_leaderboard(self):
        pipelines = []

        class Collection:
            async def find_one(self, *_args):
                return {"characters": [], "balance": 20, "tokens": 0}

            def aggregate(self, pipeline):
                pipelines.append(pipeline)
                return SimpleNamespace(to_list=AsyncMock(return_value=[{"n": 2}]))

            async def count_documents(self, *_args):
                return 10

        scope = {"_METRIC_SPECS": {"balance": ("$balance", "💰", "coins")}, "user_collection": Collection()}
        load_functions(RANK, {"_personal_metric"}, scope)
        self.assertEqual(await scope["_personal_metric"](9, [], "balance"), (20, 3, 10))
        match = pipelines[0][2]["$match"]["$or"]
        self.assertEqual(match[1], {"v": 20, "id": {"$lt": 9}})

"""Fusion previews the cost and exchanges copies for a catalog reward atomically."""
import html
import logging
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from tests.waifu_test_helpers import load_symbols


class FusionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.copies = [{"id": "12", "rarity": "⚪ Common", "name": "<Source>"}, {"id": 7}]
        self.copies += [dict(self.copies[0], id=12), dict(self.copies[0]), dict(self.copies[0])]
        self.reward = {"id": "91", "rarity": "🔵 Rare", "name": "Reward", "img_url": "https://example.test/card.jpg"}
        self.sample = AsyncMock(return_value=[self.reward])
        self.catalog = Mock(return_value=SimpleNamespace(to_list=self.sample))
        self.write = AsyncMock(return_value=SimpleNamespace(modified_count=1))
        self.notice, self.panel, self.photo = AsyncMock(), AsyncMock(), AsyncMock()
        self.blocked = AsyncMock(return_value=False)
        self.ns = load_symbols("modules/fuse.py", {
            **load_symbols("unit/aoi_rarity.py", {}, "rarity_map"),
            "Client": object, "Message": object,
            "html": html,
            "logger": logging.getLogger(__name__),
            "enums": SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")),
            "get_effective_lang": AsyncMock(return_value="en"),
            "is_user_blocklisted": self.blocked,
            "user_collection": SimpleNamespace(
                find_one=AsyncMock(return_value={"_id": "collector", "characters": self.copies}), update_one=self.write,
            ),
            "collection": SimpleNamespace(aggregate=self.catalog),
            "apply_set_completion": AsyncMock(return_value=None),
            "character_info_card": lambda *args, **_kwargs: " / ".join(args),
            "rich_card": lambda _title, body, _icon: body,
            "tr": lambda body, _lang: body,
            "tr_panel": lambda body, _lang: body,
            "premium_text": str,
            "reply_notice": self.notice,
            "reply_panel": self.panel,
            "reply_photo_panel": self.photo,
        }, "FUSION_LADDER", "FUSION_COPIES", "_NEXT_RARITY", "_copy_indices", "fuse_command")

    async def run_fuse(self, *args):
        await self.ns["fuse_command"](None, SimpleNamespace(command=["fuse", *args], from_user=SimpleNamespace(id=1)))

    async def test_preview_does_not_consume_and_warns_if_using_all_copies(self):
        self.copies.pop()
        await self.run_fuse("12")
        self.catalog.assert_not_called()
        self.write.assert_not_awaited()
        body = self.panel.await_args.args[1]
        self.assertIn("uses all copies", body)
        self.assertIn("/fuse 12 confirm", body)
        self.assertIn("&lt;Source&gt;", body)

    async def test_confirm_adds_next_rarity_catalog_character_and_preserves_other_copies(self):
        await self.run_fuse("12", "confirm")
        self.assertEqual(self.catalog.call_args.args[0][0]["$match"]["rarity"], "🔵 Rare")
        query, update = self.write.await_args.args
        self.assertEqual(query, {"_id": "collector", "characters": self.copies})
        self.assertEqual(update["$set"]["characters"], [self.copies[0], self.copies[1], self.reward])
        self.photo.assert_awaited_once()

    async def test_empty_catalog_tier_never_removes_copies(self):
        self.sample.return_value = []
        await self.run_fuse("12", "confirm")
        self.write.assert_not_awaited()
        self.assertIn("No copies were removed", self.notice.await_args.args[1])

    async def test_concurrent_change_does_not_report_success(self):
        self.write.return_value = SimpleNamespace(modified_count=0)
        await self.run_fuse("12", "confirm")
        self.photo.assert_not_awaited()
        self.assertIn("collection changed", self.notice.await_args.args[1])

    async def test_blocklist_and_top_tier_do_not_draw(self):
        self.blocked.return_value = True
        await self.run_fuse("12", "confirm")
        self.blocked.return_value = False
        self.copies[0]["rarity"] = "🔮 Limited Edition"
        await self.run_fuse("12", "confirm")
        self.catalog.assert_not_called()
        self.write.assert_not_awaited()

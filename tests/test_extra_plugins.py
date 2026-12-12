"""Regression tests for the repository-inspired WordFilter and sticker tools."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORDFILTER_PATH = ROOT / "waifu/aoiwaifu/plugins/wordfilter/plugin.py"
STICKERS_PATH = ROOT / "waifu/aoiwaifu/plugins/stickers/plugin.py"


class _TTLCache(dict):
    def __init__(self, maxsize=0, ttl=0):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl


class _Filter:
    def __and__(self, _other):
        return self

    def __or__(self, _other):
        return self


class _Handler:
    def __init__(self, callback, filters):
        self.callback = callback
        self.filters = filters


class _ClientDecorator:
    @staticmethod
    def _decorator(filters=None, group=0):
        def decorate(function):
            handlers = list(getattr(function, "handlers", []))
            handlers.append((_Handler(function, filters), group))
            function.handlers = handlers
            return function

        return decorate

    on_message = staticmethod(lambda filters=None, group=0: _ClientDecorator._decorator(filters, group))
    on_callback_query = staticmethod(lambda filters=None, group=0: _ClientDecorator._decorator(filters, group))


class _FakeCollection:
    def __init__(self):
        self.documents = {}

    async def find_one(self, query, projection=None):
        document = self.documents.get(query.get("_id"))
        return dict(document) if document is not None else None

    async def update_one(self, query, update, upsert=False):
        key = query["_id"]
        document = self.documents.get(key)
        if document is None:
            if not upsert:
                return types.SimpleNamespace(matched_count=0)
            document = {"_id": key}
            self.documents[key] = document
        document.update(update.get("$set", {}))
        return types.SimpleNamespace(matched_count=1)


class _FakeDatabase:
    def __init__(self):
        self.collections = {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, _FakeCollection())


class _FakeMessage:
    def __init__(self, *, command=None, text=None, user_id=7, chat_id=-1007, reply=None, reply_id=None):
        self.command = command or []
        self.text = text
        self.caption = None
        self.from_user = types.SimpleNamespace(id=user_id, first_name="Member", is_bot=False)
        self.chat = types.SimpleNamespace(id=chat_id)
        self.reply_to_message = reply
        self.reply_to_message_id = reply_id
        self.reply_to = None
        self.id = 44
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return self


class _FakeReplyClient:
    def __init__(self, replied):
        self.replied = replied
        self.calls = []

    async def get_messages(self, chat_id, message_id, *, replies):
        self.calls.append((chat_id, message_id, replies))
        return self.replied


class _FakeAdminClient:
    def __init__(self, admin_ids=()):
        self.admin_ids = set(admin_ids)
        self.deleted = []

    async def get_chat_member(self, _chat_id, user_id):
        status = "administrator" if int(user_id) in self.admin_ids else "member"
        return types.SimpleNamespace(status=types.SimpleNamespace(value=status))

    async def delete_messages(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


class _InlineKeyboardButton:
    def __init__(self, text, url=None, callback_data=None, **kwargs):
        self.text = text
        self.url = url
        self.callback_data = callback_data
        self.kwargs = kwargs


class _InlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


class _FakeStickerImage:
    size = (512, 512)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def convert(self, _mode):
        return self

    def save(self, path, **_kwargs):
        Path(path).write_bytes(b"fake-png")


class _FakeStickerClient:
    def __init__(self):
        self.download_calls = []
        self.documents = []

    async def download_media(self, file_id, file_name):
        self.download_calls.append((file_id, file_name))
        Path(file_name).write_bytes(b"fake-webp")
        return file_name

    async def send_document(self, **kwargs):
        kwargs["sent_bytes"] = Path(kwargs["document"]).read_bytes()
        self.documents.append(kwargs)
        return types.SimpleNamespace(id=99)


def _rich_ui_stub():
    module = types.ModuleType("aoiwaifu.unit.rich_ui")

    async def reply_panel(message, content, **kwargs):
        return await message.reply_text(content, **kwargs)

    module.reply_panel = reply_panel
    module.rich_card = lambda title, body, emoji=None: f"{title}\n{body}"
    module.rich_table = lambda headers, rows: repr((headers, rows))
    return module


class WordFilterPluginTests(unittest.IsolatedAsyncioTestCase):
    def _load(self):
        db = _FakeDatabase()
        aoiwaifu = types.ModuleType("aoiwaifu")
        aoiwaifu.__path__ = []
        aoiwaifu.OWNER_ID = 1
        aoiwaifu.db = db
        unit = types.ModuleType("aoiwaifu.unit")
        unit.__path__ = []
        pyrogram = types.ModuleType("pyrogram")
        pyrogram.Client = _ClientDecorator
        pyrogram.filters = types.SimpleNamespace(
            command=lambda _commands: _Filter(),
            group=_Filter(),
            text=_Filter(),
            caption=_Filter(),
        )
        pyrogram_types = types.ModuleType("pyrogram.types")
        pyrogram_types.Message = object
        stubs = {
            "aoiwaifu": aoiwaifu,
            "aoiwaifu.unit": unit,
            "aoiwaifu.unit.rich_ui": _rich_ui_stub(),
            "pyrogram": pyrogram,
            "pyrogram.types": pyrogram_types,
            "cachetools": types.ModuleType("cachetools"),
        }
        stubs["cachetools"].TTLCache = _TTLCache
        module = types.ModuleType("wordfilter_plugin_under_test")
        with patch.dict(sys.modules, stubs):
            spec = importlib.util.spec_from_file_location(module.__name__, WORDFILTER_PATH)
            spec.loader.exec_module(module)
        return module, db

    async def test_admin_rules_use_literal_unicode_normalization_and_admin_exemption(self):
        module, database = self._load()
        client = _FakeAdminClient(admin_ids={2})
        self.assertEqual(module.normalize_text("BＡD\u200b-WoRd!"), "bad word")

        add = _FakeMessage(command=["wordfilter", "add", "bad-word"], user_id=2)
        await module.wordfilter_command(client, add)
        settings = database["group_word_filters"].documents[-1007]
        self.assertEqual(settings["terms"][0]["normalized"], "bad word")

        enable = _FakeMessage(command=["wordfilter", "on"], user_id=2)
        await module.wordfilter_command(client, enable)
        self.assertTrue(database["group_word_filters"].documents[-1007]["enabled"])

        violation = _FakeMessage(text="That was a BＡD—word!", user_id=7)
        await module.wordfilter_watcher(client, violation)
        self.assertEqual(client.deleted, [(-1007, 44)])

        similar_but_not_same = _FakeMessage(text="That was a badword", user_id=7)
        await module.wordfilter_watcher(client, similar_but_not_same)
        self.assertEqual(len(client.deleted), 1)

        admin_message = _FakeMessage(text="bad word", user_id=2)
        await module.wordfilter_watcher(client, admin_message)
        self.assertEqual(len(client.deleted), 1)

        disable = _FakeMessage(command=["wordfilter", "off"], user_id=2)
        await module.wordfilter_command(client, disable)
        disabled_message = _FakeMessage(text="bad word", user_id=7)
        await module.wordfilter_watcher(client, disabled_message)
        self.assertEqual(len(client.deleted), 1)
        self.assertEqual(len(database["group_word_filters"].documents[-1007]["terms"]), 1)
        await module.shutdown()
        self.assertEqual(len(module._CACHE), 0)

    async def test_non_admin_cannot_change_filter_configuration(self):
        module, database = self._load()
        message = _FakeMessage(command=["wordfilter", "add", "spam"], user_id=8)
        await module.wordfilter_command(_FakeAdminClient(), message)
        self.assertNotIn(-1007, database["group_word_filters"].documents)
        self.assertIn("Only a group admin", message.replies[-1][0])

    async def test_loaded_rule_list_is_bounded_even_if_storage_is_malformed(self):
        module, database = self._load()
        database["group_word_filters"].documents[-1007] = {
            "_id": -1007,
            "enabled": True,
            "terms": [f"term-{index}" for index in range(150)],
        }
        settings = await module._get_settings(-1007)
        self.assertEqual(len(settings["terms"]), module._MAX_TERMS)


class StickerPluginTests(unittest.IsolatedAsyncioTestCase):
    def _load(self):
        aoiwaifu = types.ModuleType("aoiwaifu")
        aoiwaifu.__path__ = []
        unit = types.ModuleType("aoiwaifu.unit")
        unit.__path__ = []
        pyrogram = types.ModuleType("pyrogram")
        pyrogram.Client = _ClientDecorator
        pyrogram.filters = types.SimpleNamespace(
            command=lambda _commands: _Filter(),
            group=_Filter(),
            private=_Filter(),
        )
        pyrogram_types = types.ModuleType("pyrogram.types")
        pyrogram_types.Message = object
        pyrogram_types.InlineKeyboardButton = _InlineKeyboardButton
        pyrogram_types.InlineKeyboardMarkup = _InlineKeyboardMarkup
        image_module = types.ModuleType("PIL.Image")
        image_module.open = lambda _path: _FakeStickerImage()
        pil = types.ModuleType("PIL")
        pil.Image = image_module
        stubs = {
            "aoiwaifu": aoiwaifu,
            "aoiwaifu.unit": unit,
            "aoiwaifu.unit.rich_ui": _rich_ui_stub(),
            "pyrogram": pyrogram,
            "pyrogram.types": pyrogram_types,
            "PIL": pil,
            "PIL.Image": image_module,
        }
        module = types.ModuleType("stickers_plugin_under_test")
        with patch.dict(sys.modules, stubs):
            spec = importlib.util.spec_from_file_location(module.__name__, STICKERS_PATH)
            spec.loader.exec_module(module)
        return module

    async def test_metadata_and_static_png_export_use_temporary_files(self):
        module = self._load()
        sticker = types.SimpleNamespace(
            file_id="file-id-123",
            file_unique_id="unique-456",
            set_name="Nyxa_TestPack",
            emoji="✨",
            width=512,
            height=512,
            is_animated=False,
            is_video=False,
            type=types.SimpleNamespace(value="regular"),
        )
        replied = types.SimpleNamespace(sticker=sticker)
        message = _FakeMessage(command=["stickerinfo"], reply=replied)
        await module.sticker_info_command(None, message)
        self.assertIn("file-id-123", message.replies[-1][0])
        self.assertEqual(message.replies[-1][1]["reply_markup"].inline_keyboard[0][0].url, "https://t.me/addstickers/Nyxa_TestPack")

        client = _FakeStickerClient()
        export_message = _FakeMessage(command=["getsticker"], reply=replied)
        await module.get_sticker_command(client, export_message)
        self.assertEqual(client.download_calls[0][0], "file-id-123")
        self.assertEqual(client.documents[0]["file_name"], "sticker.png")
        self.assertEqual(client.documents[0]["sent_bytes"], b"fake-png")
        self.assertFalse(Path(client.documents[0]["document"]).exists())

    async def test_reply_id_only_sticker_is_fetched_for_info(self):
        module = self._load()
        sticker = types.SimpleNamespace(
            file_id="id-only-file",
            file_unique_id="id-only-unique",
            set_name="",
            emoji="🎨",
            width=512,
            height=512,
            is_animated=False,
            is_video=False,
            type=types.SimpleNamespace(value="regular"),
        )
        client = _FakeReplyClient(types.SimpleNamespace(sticker=sticker))
        message = _FakeMessage(command=["stickerinfo"], reply_id=87)
        await module.sticker_info_command(client, message)
        self.assertEqual(client.calls, [(-1007, 87, 0)])
        self.assertIn("id-only-file", message.replies[-1][0])

    async def test_animated_stickers_are_not_misrepresented_as_static_png(self):
        module = self._load()
        sticker = types.SimpleNamespace(is_animated=True, is_video=False)
        message = _FakeMessage(command=["getsticker"], reply=types.SimpleNamespace(sticker=sticker))
        await module.get_sticker_command(_FakeStickerClient(), message)
        self.assertIn("static stickers only", message.replies[-1][0])

    async def test_original_export_supports_all_sticker_formats_and_cleans_up(self):
        module = self._load()
        for animated, video, extension in ((False, False, "webp"), (True, False, "tgs"), (False, True, "webm")):
            sticker = types.SimpleNamespace(file_id="file-id", is_animated=animated, is_video=video)
            message = _FakeMessage(command=["stickerfile"], reply=types.SimpleNamespace(sticker=sticker))
            client = _FakeStickerClient()
            await module.sticker_file_command(client, message)
            self.assertEqual(client.documents[0]["file_name"], f"sticker.{extension}")
            self.assertEqual(client.documents[0]["sent_bytes"], b"fake-webp")
            self.assertFalse(Path(client.documents[0]["document"]).exists())

    async def test_original_export_rejects_oversized_metadata_before_downloading(self):
        module = self._load()
        sticker = types.SimpleNamespace(file_id="file-id", is_video=True, file_size=3 * 1024 * 1024)
        message = _FakeMessage(command=["stickerfile"], reply=types.SimpleNamespace(sticker=sticker))
        client = _FakeStickerClient()
        await module.sticker_file_command(client, message)
        self.assertEqual(client.download_calls, [])
        self.assertIn("2 MiB", message.replies[-1][0])

    async def test_oversized_static_images_are_rejected_before_conversion(self):
        module = self._load()
        sticker = types.SimpleNamespace(
            file_id="large-file",
            is_animated=False,
            is_video=False,
        )
        oversized = _FakeStickerImage()
        oversized.size = (513, 512)
        client = _FakeStickerClient()
        message = _FakeMessage(command=["getsticker"], reply=types.SimpleNamespace(sticker=sticker))
        with patch.object(module.Image, "open", return_value=oversized):
            await module.get_sticker_command(client, message)
        self.assertEqual(client.documents, [])
        self.assertIn("couldn't export", message.replies[-1][0])


if __name__ == "__main__":
    unittest.main()

"""Regression tests for sticker tools."""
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
        pyrogram_enums = types.ModuleType("pyrogram.enums")
        pyrogram_enums.ParseMode = types.SimpleNamespace(HTML=object())
        pyrogram_types = types.ModuleType("pyrogram.types")
        pyrogram_types.Message = object
        pyrogram_types.InlineKeyboardButton = _InlineKeyboardButton
        pyrogram_types.InlineKeyboardMarkup = _InlineKeyboardMarkup
        image_module = types.ModuleType("PIL.Image")
        image_module.open = lambda _path: _FakeStickerImage()
        pil = types.ModuleType("PIL")
        pil.Image = image_module
        pil.ImageDraw = types.ModuleType("PIL.ImageDraw")
        pil.ImageFont = types.ModuleType("PIL.ImageFont")
        pil.ImageColor = types.ModuleType("PIL.ImageColor")
        pil.ImageOps = types.ModuleType("PIL.ImageOps")
        stubs = {
            "aoiwaifu": aoiwaifu,
            "aoiwaifu.unit": unit,
            "aoiwaifu.unit.rich_ui": _rich_ui_stub(),
            "pyrogram": pyrogram,
            "pyrogram.types": pyrogram_types,
            "pyrogram.enums": pyrogram_enums,
            "PIL": pil,
            "PIL.Image": image_module,
        }
        module = types.ModuleType("stickers_plugin_under_test")
        with patch.dict(sys.modules, stubs):
            spec = importlib.util.spec_from_file_location(module.__name__, STICKERS_PATH)
            spec.loader.exec_module(module)
        return module

    async def test_quote_renderer_handles_long_text_and_nested_quote(self):
        from tempfile import TemporaryDirectory
        from PIL import Image, ImageDraw, ImageFont
        module = self._load()
        module.Image, module.ImageDraw, module.ImageFont = Image, ImageDraw, ImageFont
        with TemporaryDirectory() as directory:
            output = Path(directory) / "quote.webp"
            module._render_quote(output, "long text " * 60, "A\nB", "Earlier message " * 30)
            with Image.open(output) as image:
                self.assertEqual(image.size, (512, 512))
                self.assertEqual(image.format, "WEBP")
            module._render_quote(output, "test", "Name", "nested", (255, 255, 255))
            with Image.open(output) as image:
                self.assertEqual(image.convert("RGBA").getpixel((0, 0)), (255, 255, 255, 255))
        font = ImageFont.truetype("DejaVuSans.ttf", 18)
        image = Image.new("RGB", (512, 512))
        draw = ImageDraw.Draw(image)
        fitted = module._fit_ellipsis(draw, "W" * 100, font, 200)
        self.assertTrue(fitted.endswith("…"))
        self.assertLessEqual(draw.textbbox((0, 0), fitted, font=font)[2], 200)

    async def test_long_single_word_wrap_is_bounded_and_lossless(self):
        module = self._load()
        class Draw:
            calls = 0
            def textbbox(self, point, text, font=None):
                self.calls += 1
                return (0, 0, len(text) * 10, 10)
        draw = Draw()
        text = "W" * 600
        lines = module._quote_lines(draw, text, object(), 100)
        self.assertEqual("".join(lines), text)
        self.assertTrue(all(len(line) <= 10 for line in lines))
        self.assertLess(draw.calls, 800)

    async def test_quote_upload_is_real_webp_sticker_not_png(self):
        from PIL import Image, ImageDraw, ImageFont
        module = self._load()
        module.Image, module.ImageDraw, module.ImageFont = Image, ImageDraw, ImageFont
        message = _FakeMessage(command=["q"], reply=types.SimpleNamespace(text="Hello!"))
        class Client:
            async def send_sticker(self, chat_id, sticker, **kwargs):
                self.path = sticker
                self.bytes = Path(sticker).read_bytes()
                self.kwargs = kwargs
        client = Client()
        await module.quote_command(client, message)
        self.assertTrue(client.path.endswith(".webp"))
        self.assertEqual(client.bytes[:4], b"RIFF")
        self.assertEqual(client.bytes[8:12], b"WEBP")
        self.assertLessEqual(len(client.bytes), 512 * 1024)
        self.assertEqual(client.kwargs["emoji"], "💬")
        self.assertFalse(Path(client.path).exists())

    async def test_quote_color_options_and_nested_alias(self):
        from PIL import ImageColor
        module = self._load()
        module.ImageColor = ImageColor
        self.assertEqual(module._quote_options(["q", "reply", "#FFFFFF"]), (True, (255, 255, 255)))
        self.assertEqual(module._quote_options(["qr", "red"]), (True, (255, 0, 0)))
        self.assertIn(module._quote_options(["q", "random"])[1], module._QUOTE_COLORS)
        for bad in (["q", "2"], ["q", "../../etc"], ["q", "nonexistentcolor"], ["q", "red", "blue"]):
            with self.assertRaises(ValueError):
                module._quote_options(bad)

    async def test_quote_command_applies_color_without_disclosing_text(self):
        from PIL import ImageColor
        module = self._load()
        module.ImageColor = ImageColor
        replied = types.SimpleNamespace(text="hello", from_user=types.SimpleNamespace(first_name="Ada"))
        message = _FakeMessage(command=["q", "#ffffff"], reply=replied)
        client = types.SimpleNamespace(send_sticker=__import__("unittest.mock", fromlist=["AsyncMock"]).AsyncMock())
        with patch.object(module, "_render_quote") as render:
            await module.quote_command(client, message)
        self.assertEqual(render.call_args.args[-1], (255, 255, 255))
        client.send_sticker.assert_awaited_once()
        invalid = _FakeMessage(command=["q", "3"], reply=replied)
        await module.quote_command(client, invalid)
        self.assertIn("Multiple-message", invalid.replies[-1][0])

    async def test_quote_nested_and_protected(self):
        module = self._load()
        older = types.SimpleNamespace(text="previous", has_protected_content=False)
        replied = types.SimpleNamespace(text="hello", reply_to_message=older, from_user=types.SimpleNamespace(first_name="Ada"))
        message = _FakeMessage(command=["qr"], reply=replied)
        class Client:
            def __init__(self): self.sent = []
            async def send_sticker(self, *args, **kwargs): self.sent.append((args, kwargs))
        client = Client()
        with patch.object(module, "_render_quote") as render:
            await module.quote_command(client, message)
        self.assertEqual(render.call_args.args[1:], ("hello", "Ada", "previous"))
        self.assertEqual(len(client.sent), 1)
        replied.has_protected_content = True
        await module.quote_command(client, message)
        self.assertIn("Protected", message.replies[-1][0])
        self.assertEqual(len(client.sent), 1)

    async def test_long_quote_is_marked_as_truncated(self):
        from unittest.mock import AsyncMock
        module = self._load()
        message = _FakeMessage(command=["q"], reply=types.SimpleNamespace(text="a" * 601))
        client = types.SimpleNamespace(send_sticker=AsyncMock())
        with patch.object(module, "_render_quote") as render:
            await module.quote_command(client, message)
        self.assertEqual(len(render.call_args.args[1]), 600)
        self.assertTrue(render.call_args.args[1].endswith("…"))

    async def test_nested_quote_does_not_include_protected_message(self):
        module = self._load()
        older = types.SimpleNamespace(text="secret", has_protected_content=True)
        replied = types.SimpleNamespace(text="hello", reply_to_message=older)
        message = _FakeMessage(command=["q", "r"], reply=replied)
        class Client:
            async def send_sticker(self, *args, **kwargs): pass
        with patch.object(module, "_render_quote") as render:
            await module.quote_command(Client(), message)
        self.assertEqual(render.call_args.args[-1], "")

    async def test_video_export_dispatches_and_rejects_wrong_kind(self):
        module = self._load()
        sticker = types.SimpleNamespace(file_id="id", is_video=True, file_size=12)
        message = _FakeMessage(command=["getvidsticker"], reply=types.SimpleNamespace(sticker=sticker))
        client = _FakeStickerClient()
        async def convert(source, output, kind):
            self.assertEqual(kind, "matroska")
            output.write_bytes(b"mp4")
        with patch.object(module, "_video_to_mp4", side_effect=convert):
            await module.video_export_command(client, message)
        self.assertEqual(client.documents[0]["file_name"], "video.mp4")
        self.assertEqual(client.documents[0]["sent_bytes"], b"mp4")
        sticker.is_video = False
        await module.video_export_command(client, message)
        self.assertIn("video sticker", message.replies[-1][0])

    async def test_video_export_checks_size_and_protection(self):
        module = self._load()
        animation = types.SimpleNamespace(file_id="id", file_size=module._MAX_MEDIA_BYTES + 1, mime_type="video/mp4")
        reply = types.SimpleNamespace(animation=animation)
        message = _FakeMessage(command=["getvideo"], reply=reply)
        client = _FakeStickerClient()
        await module.video_export_command(client, message)
        self.assertEqual(client.download_calls, [])
        reply.has_protected_content = True
        await module.video_export_command(client, message)
        self.assertIn("Protected", message.replies[-1][0])

    async def test_meme_parses_text_color_and_sends_sticker(self):
        module = self._load()
        sticker = types.SimpleNamespace(file_id="id", file_size=10, is_video=False, is_animated=False)
        message = _FakeMessage(command=["mmf"], text="/mmf Top;Bottom -back red", reply=types.SimpleNamespace(sticker=sticker))
        class Client(_FakeStickerClient):
            async def send_sticker(self, *args, **kwargs): self.sent = args
        client = Client()
        with patch.object(module, "_meme_render") as render:
            await module.meme_command(client, message)
        self.assertEqual(render.call_args.args[2:], ("Top", "Bottom", "red"))
        self.assertTrue(client.sent[1].endswith("meme.webp"))
        sticker.is_video = True
        await module.meme_command(client, message)
        self.assertIn("not supported", message.replies[-1][0])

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
        self.assertIs(client.documents[0]["parse_mode"], module.ParseMode.HTML)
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
            self.assertIs(client.documents[0]["parse_mode"], module.ParseMode.HTML)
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

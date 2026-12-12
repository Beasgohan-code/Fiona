"""Security, isolation, and dispatch tests for the bundled media downloader."""
from __future__ import annotations

import asyncio
import html
import importlib.util
import socket
import sys
import tempfile
import threading
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_PATH = ROOT / "waifu/aoiwaifu/plugins/media_downloader/plugin.py"


class _Filter:
    def __and__(self, _other):
        return self

    def __or__(self, _other):
        return self


class _ClientDecorator:
    @staticmethod
    def on_message(filters=None, group=0):
        def decorate(function):
            function.handlers = [(_Filter(), group)]
            return function

        return decorate

    @staticmethod
    def on_callback_query(filters=None, group=0):
        return _ClientDecorator.on_message(filters, group)


class _InlineKeyboardButton:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text = text
        self.callback_data = callback_data
        self.kwargs = kwargs


class _InlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


class _BadRequest(Exception):
    pass


class _TTLCache(dict):
    def __init__(self, maxsize=0, ttl=0):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl


class _FakeMessage:
    def __init__(self, command, *, reply_to=None, reply_id=None, text=None):
        self.command = command
        self.from_user = types.SimpleNamespace(id=42, is_bot=False)
        self.chat = types.SimpleNamespace(id=-10042)
        self.reply_to_message = reply_to
        self.reply_to_message_id = reply_id
        self.reply_to = None
        self.id = 7
        self.text = text if text is not None else " ".join(command or ())
        self.caption = None
        self.entities = []
        self.caption_entities = []
        self.replies = []
        self.edits = []
        self.reply_markup = None

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        self.reply_markup = kwargs.get("reply_markup")
        return self

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))
        self.reply_markup = kwargs.get("reply_markup")
        return self


class _FakeQuery:
    def __init__(self, message, data, user_id=42):
        self.message = message
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id)
        self.matches = []
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


class _FakeSettingsCollection:
    def __init__(self):
        self.documents = {}

    async def find_one(self, query):
        document = self.documents.get(query["_id"])
        return dict(document) if document else None

    async def update_one(self, query, update, upsert=False):
        key = query["_id"]
        if key not in self.documents and not upsert:
            return types.SimpleNamespace(matched_count=0)
        document = self.documents.setdefault(key, {"_id": key})
        document.update(update.get("$set", {}))
        return types.SimpleNamespace(matched_count=1)


class _FakeDatabase:
    def __init__(self):
        self.collections = {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, _FakeSettingsCollection())


class _FakeClient:
    def __init__(self):
        self.documents = []
        self.videos = []
        self.video_attempts = 0
        self.video_error = None

    async def send_document(self, **kwargs):
        self.documents.append(kwargs)

    async def send_video(self, **kwargs):
        self.video_attempts += 1
        if self.video_error is not None:
            raise self.video_error
        self.videos.append(kwargs)


def _sample_metadata():
    return {
        "title": "Sample title",
        "uploader": "Sample creator",
        "duration": 90,
        "width": 1280,
        "height": 720,
        "ext": "mp4",
        "format": "720p",
        "filesize": 1024 * 1024,
        "view_count": 1234,
        "upload_date": "20260102",
        "description": "Sample description",
        "source_host": "example.org",
        "media_kind": "video",
        "available_heights": [1080, 720, 480],
    }


@contextmanager
def _loaded_plugin():
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = _ClientDecorator
    pyrogram.filters = types.SimpleNamespace(
        command=lambda _commands: _Filter(),
        regex=lambda _pattern: _Filter(),
        group=_Filter(),
        private=_Filter(),
        text=_Filter(),
        caption=_Filter(),
    )
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = object
    pyrogram_types.CallbackQuery = object
    pyrogram_types.InlineKeyboardMarkup = _InlineKeyboardMarkup
    pyrogram.types = pyrogram_types
    pyrogram_errors = types.ModuleType("pyrogram.errors")
    pyrogram_errors.BadRequest = _BadRequest
    cachetools = types.ModuleType("cachetools")
    cachetools.TTLCache = _TTLCache
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.rich_card = lambda title, body, emoji=None: f"{title}: {body}"
    rich_ui.premium_button = lambda text, emoji=None, style=None, **kwargs: _InlineKeyboardButton(
        text, callback_data=kwargs.get("callback_data"), emoji=emoji, style=style
    )

    async def reply_panel(message, text, **kwargs):
        return await message.reply_text(text, **kwargs)

    async def edit_panel(message, text, **kwargs):
        return await message.edit_text(text, **kwargs)

    async def reply_media_panel(message, media_url, caption="", **kwargs):
        preview = _FakeMessage(["preview"], text=caption)
        preview.chat = message.chat
        preview.id = message.id + 1
        preview.photo_url = media_url
        preview.reply_markup = kwargs.get("reply_markup")
        return preview

    rich_ui.reply_panel = reply_panel
    rich_ui.edit_panel = edit_panel
    rich_ui.reply_media_panel = reply_media_panel
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.db = _FakeDatabase()
    unit = types.ModuleType("aoiwaifu.unit")
    unit.__path__ = []
    stubs = {
        "pyrogram": pyrogram,
        "pyrogram.types": pyrogram_types,
        "pyrogram.errors": pyrogram_errors,
        "cachetools": cachetools,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit,
        "aoiwaifu.unit.rich_ui": rich_ui,
    }
    module = types.ModuleType("media_downloader_under_test")
    with patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location(module.__name__, PLUGIN_PATH)
        spec.loader.exec_module(module)
        yield module


class MediaDownloaderTests(unittest.IsolatedAsyncioTestCase):
    def test_command_parses_video_and_audio_url(self):
        with _loaded_plugin() as plugin:
            url, kind = plugin._request_from_message(
                _FakeMessage(["download", "https://example.org/post/42", "audio"])
            )
            self.assertEqual(url, "https://example.org/post/42")
            self.assertEqual(kind, "audio")

    def test_default_media_type_is_video_and_auto_remains_an_explicit_choice(self):
        with _loaded_plugin() as plugin:
            settings = plugin._normalize_settings(None)
            self.assertEqual(settings["media_type"], "video")
            selection, explicit, force_wizard = plugin._selection_from_args(
                ["https://example.org/clip"], settings
            )
            self.assertEqual(selection["kind"], "video")
            self.assertFalse(explicit)
            self.assertFalse(force_wizard)
            auto_settings = plugin._normalize_settings({"media_type": "auto"})
            self.assertEqual(auto_settings["media_type"], "auto")
            auto_selection, _, _ = plugin._selection_from_args(
                ["https://example.org/clip", "now"], auto_settings
            )
            self.assertEqual(auto_selection["kind"], "auto")
            self.assertEqual(
                plugin._resolve_selection(auto_selection, {"media_kind": "audio"})["kind"],
                "audio",
            )

            direct_selection, direct, _ = plugin._selection_from_args(
                ["https://example.org/clip", "now"], settings
            )
            self.assertEqual(direct_selection["kind"], "video")
            self.assertTrue(direct)

            keyboard = plugin._settings_keyboard(-10042, 42, settings)
            video_button = next(
                button
                for row in keyboard.inline_keyboard
                for button in row
                if button.callback_data.endswith("kind:video")
            )
            self.assertTrue(video_button.text.startswith("✓ Video"))
            self.assertEqual(video_button.kwargs["style"], "SUCCESS")

    def test_reply_accepts_plain_or_hidden_text_link(self):
        with _loaded_plugin() as plugin:
            plain = _FakeMessage(
                ["dl"],
                reply_to=types.SimpleNamespace(text="Here: https://example.org/reel/7"),
            )
            self.assertEqual(plugin._request_from_message(plain), ("https://example.org/reel/7", "auto"))

            hidden = _FakeMessage(
                ["dl"],
                reply_to=types.SimpleNamespace(
                    text="Open post",
                    caption=None,
                    entities=[types.SimpleNamespace(type="text_link", url="https://example.org/photo/9")],
                    caption_entities=[],
                ),
            )
            self.assertEqual(plugin._request_from_message(hidden), ("https://example.org/photo/9", "auto"))

            command_link = _FakeMessage(["download", "Open clip"])
            command_link.entities = [types.SimpleNamespace(type="text_link", url="https://example.org/clip/4")]
            self.assertEqual(plugin._request_from_message(command_link), ("https://example.org/clip/4", "auto"))

    def test_reply_id_only_is_hydrated_and_command_options_are_parsed(self):
        with _loaded_plugin() as plugin:
            target = types.SimpleNamespace(text="Here is https://example.org/clip/8", caption=None)
            calls = []

            async def get_messages(chat_id, message_id, *, replies):
                calls.append((chat_id, message_id, replies))
                return target

            client = types.SimpleNamespace(get_messages=get_messages)
            message = _FakeMessage(["download"], reply_id=88)
            url, kind = asyncio.run(plugin._request_from_update(client, message))
            self.assertEqual(url, "https://example.org/clip/8")
            self.assertEqual(kind, "auto")
            self.assertEqual(calls, [(-10042, 88, 0)])

            settings = dict(plugin._DEFAULT_SETTINGS)
            selection, direct, force_wizard = plugin._selection_from_args(
                ["https://example.org/clip/8", "audio", "720p", "mp3"], settings
            )
            self.assertTrue(direct)
            self.assertFalse(force_wizard)
            self.assertEqual(
                (selection["kind"], selection["quality"], selection["container"]),
                ("audio", "720", "mp3"),
            )

    def test_options_offer_quality_caps_and_explicit_output_containers(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir)
            cancel = threading.Event()
            video = plugin._download_options(
                workspace, "video", cancel, quality="720", container="mp4"
            )
            self.assertIn("height<=720", video["format"])
            self.assertEqual(video["merge_output_format"], "mp4")
            self.assertEqual(video["postprocessors"][0]["key"], "FFmpegVideoRemuxer")

            audio = plugin._download_options(
                workspace, "audio", cancel, quality="best", container="mp3"
            )
            self.assertEqual(audio["postprocessors"][0]["preferredcodec"], "mp3")
            self.assertEqual(plugin._normalize_container("video", "mp3"), "original")
            self.assertEqual(plugin._normalize_container("audio", "mkv"), "original")

    def test_metadata_inspection_summarizes_formats_and_escapes_untrusted_details(self):
        with _loaded_plugin() as plugin:
            class FakeYoutubeDL:
                def __init__(self, options):
                    self.options = options

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return None

                def extract_info(self, url, download=False):
                    self.url = url
                    self.download = download
                    return {
                        "title": "<script>alert(1)</script>",
                        "uploader": "Channel & Co",
                        "duration": 65,
                        "ext": "mp4",
                        "format": "1080p",
                        "width": 1920,
                        "height": 1080,
                        "filesize_approx": 1024 * 1024,
                        "view_count": 1234,
                        "like_count": 56,
                        "fps": 30,
                        "format_id": "bestvideo+audio",
                        "vcodec": "h264",
                        "acodec": "aac",
                        "language": "en",
                        "upload_date": "20260102",
                        "description": "<img src=x>",
                        "formats": [
                            {"height": 1080, "vcodec": "h264", "acodec": "none"},
                            {"height": 720, "vcodec": "h264", "acodec": "none"},
                            {"vcodec": "none", "acodec": "aac"},
                        ],
                    }

            fake_ytdlp = types.ModuleType("yt_dlp")
            fake_ytdlp.YoutubeDL = FakeYoutubeDL
            with patch.dict(sys.modules, {"yt_dlp": fake_ytdlp}):
                info = plugin._inspect_media_sync("https://example.org/watch/1")
            self.assertEqual(info["media_kind"], "video")
            self.assertEqual(info["available_heights"], [1080, 720])
            card = plugin._metadata_card(info, plugin._normalize_settings(None))
            self.assertIn("&lt;script&gt;", card)
            self.assertIn("Channel &amp; Co", card)
            self.assertIn("1080p", card)
            self.assertIn("30 fps", card)
            self.assertIn("1,234", card)
            self.assertIn("<code>MP4 · 1080p</code> · <code>bestvideo+audio</code>", card)
            self.assertNotRegex(card, r"<code>[^<]*<code>")
            self.assertIn("&lt;img", card)
            self.assertNotIn("<script>", card)
            audio = plugin._metadata_from_info(
                {"ext": "webm", "formats": [{"vcodec": "none", "acodec": "opus"}]},
                "https://example.org/audio",
            )
            image = plugin._metadata_from_info({"ext": "jpg"}, "https://example.org/image")
            self.assertEqual(audio["media_kind"], "audio")
            self.assertEqual(image["media_kind"], "image")
            self.assertLessEqual(len(card), 940)
            self.assertLessEqual(len(card.encode("utf-16-le")) // 2, 940)

            huge_number = 10**300
            oversized_card = plugin._metadata_card(
                {
                    "title": "&" * 100,
                    "uploader": "&" * 80,
                    "duration": huge_number,
                    "width": huge_number,
                    "height": huge_number,
                    "fps": huge_number,
                    "ext": "mkv",
                    "format": "&" * 100,
                    "format_id": "&" * 40,
                    "filesize": huge_number,
                    "view_count": huge_number,
                    "like_count": huge_number,
                    "language": "&" * 100,
                    "upload_date": "20260102",
                    "description": "&" * 500,
                    "source_host": "&" * 100,
                    "media_kind": "video",
                },
                plugin._normalize_settings(None),
            )
            self.assertLessEqual(len(oversized_card), 940)
            self.assertLessEqual(len(oversized_card.encode("utf-16-le")) // 2, 940)

    def test_metadata_thumbnail_accepts_only_validated_public_https_urls(self):
        with _loaded_plugin() as plugin:
            info = {
                "title": "Preview",
                "ext": "mp4",
                "thumbnail": "https://img.example.test/cover.jpg",
            }
            with patch.object(plugin, "_validate_public_url", return_value=(True, "")) as validate:
                metadata = plugin._metadata_from_info(info, "https://example.test/video")
            self.assertEqual(metadata["thumbnail"], info["thumbnail"])
            validate.assert_called_once_with(info["thumbnail"])

            for invalid_thumbnail in (
                "http://127.0.0.1/private.jpg",
                " https://img.example.test/cover.jpg",
                "https://img.example.test/cover .jpg",
            ):
                info["thumbnail"] = invalid_thumbnail
                with patch.object(plugin, "_validate_public_url") as validate:
                    metadata = plugin._metadata_from_info(info, "https://example.test/video")
                self.assertIsNone(metadata["thumbnail"])
                validate.assert_not_called()

            info.pop("thumbnail", None)
            info["thumbnails"] = [
                {"url": "https://img.example.test/small.jpg", "width": 160, "height": 90},
                {"url": "https://img.example.test/large.jpg", "width": 1280, "height": 720},
            ]
            with patch.object(plugin, "_validate_public_url", return_value=(True, "")) as validate:
                metadata = plugin._metadata_from_info(info, "https://example.test/video")
            self.assertEqual(metadata["thumbnail"], "https://img.example.test/large.jpg")
            validate.assert_called_once_with(metadata["thumbnail"])

    async def test_inspection_uses_a_bounded_slot_and_releases_it_once(self):
        with _loaded_plugin() as plugin:
            status = _FakeMessage(["status"])
            with patch.object(plugin, "_validate_public_url", return_value=(True, "")), patch.object(
                plugin, "_inspect_media_sync", return_value=_sample_metadata()
            ):
                info = await plugin._inspect_request("https://example.org/video", status)
                await asyncio.sleep(0)
            self.assertEqual(info["title"], "Sample title")
            self.assertEqual(plugin._semaphore()._value, plugin._MAX_CONCURRENT_DOWNLOADS)

    async def test_inspection_failures_show_actionable_safe_messages(self):
        with _loaded_plugin() as plugin:
            cases = (
                (
                    RuntimeError("Private video. Sign in to view."),
                    "This link may be private or require sign-in. I can inspect public media links only.",
                ),
                (
                    RuntimeError("HTTP Error 404: Not Found"),
                    "This media appears to be unavailable or removed. Check the link and try again.",
                ),
                (
                    RuntimeError("Unsupported URL: example"),
                    "This site or link format isn't supported. Try a public media page URL.",
                ),
                (
                    RuntimeError("HTTP Error 429: Too Many Requests"),
                    "The site is temporarily limiting or unavailable. Wait a little and try again.",
                ),
                (
                    RuntimeError("temporary extractor failure <secret>"),
                    "I couldn't read this link's media details. It may be private, unsupported, or temporarily unavailable.",
                ),
            )
            for error, expected in cases:
                with self.subTest(error=str(error)):
                    self.assertEqual(plugin._inspection_error_message(error), expected)

            status = _FakeMessage(["status"])
            with patch.object(
                plugin,
                "rich_card",
                side_effect=lambda title, body, emoji=None: f"{emoji} {title}\n{body}",
            ), patch.object(
                plugin, "_validate_public_url", return_value=(True, "")
            ), patch.object(
                plugin,
                "_inspect_media_sync",
                side_effect=RuntimeError("temporary extractor failure <secret>"),
            ):
                result = await plugin._inspect_request("https://example.org/video", status)
            self.assertIsNone(result)
            visible_error = html.unescape(status.edits[-1][0])
            self.assertIn("⚠️ ᴍᴇᴅɪᴀ ᴅᴏᴡɴʟᴏᴀᴅᴇʀ", visible_error)
            self.assertIn(cases[-1][1], visible_error)
            self.assertNotIn("<secret>", visible_error)

    async def test_preview_offers_quality_choices_and_only_requester_can_select(self):
        with _loaded_plugin() as plugin:
            client = _FakeClient()
            message = _FakeMessage(["download", "https://example.org/video"])
            settings = await plugin._get_user_settings((-10042, 42))
            selection = {
                "kind": "auto",
                "quality": "best",
                "container": "original",
                "include_metadata": True,
                "settings": settings,
            }
            with patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=_sample_metadata()
            ):
                await plugin._start_download_request(
                    client, message, "https://example.org/video", selection, (-10042, 42), show_wizard=True
                )

            self.assertFalse(plugin._BUSY)
            buttons = [button for row in message.reply_markup.inline_keyboard for button in row]
            quality_button = next(button for button in buttons if ":video:720:" in button.callback_data)
            self.assertIn("720p", quality_button.text)
            self.assertIn("ᴍᴇᴅɪᴀ ᴘʀᴇᴠɪᴇᴡ", message.edits[-1][0])
            token = quality_button.callback_data.split(":")[1]
            query = _FakeQuery(message, quality_button.callback_data, user_id=43)
            await plugin.download_choice_callback(client, query)
            self.assertTrue(query.answers[-1][1])
            self.assertIn(token, plugin._WIZARDS)

            query = _FakeQuery(message, quality_button.callback_data)
            with patch.object(plugin, "_download_and_send", new_callable=AsyncMock) as download:
                await plugin.download_choice_callback(client, query)
            download.assert_awaited_once()
            self.assertIs(download.await_args.args[1], message)
            self.assertEqual(download.await_args.args[3]["quality"], "720")
            self.assertNotIn(token, plugin._WIZARDS)
            plugin._BUSY.clear()

    async def test_thumbnail_preview_is_rich_and_attaches_keyboard_after_session_setup(self):
        with _loaded_plugin() as plugin:
            client = _FakeClient()
            message = _FakeMessage(["download", "https://example.org/video"])
            preview = _FakeMessage(["preview"])
            preview.chat = message.chat
            preview.id = 91
            metadata = {**_sample_metadata(), "thumbnail": "https://img.example/cover.jpg"}
            settings = await plugin._get_user_settings((-10042, 42))
            selection = {
                "kind": "video",
                "quality": "best",
                "container": "original",
                "include_metadata": True,
                "settings": settings,
            }
            with patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=metadata
            ), patch.object(
                plugin, "reply_media_panel", new_callable=AsyncMock, return_value=preview
            ) as media_panel:
                await plugin._start_download_request(
                    client, message, "https://example.org/video", selection, (-10042, 42), show_wizard=True
                )

            args, kwargs = media_panel.await_args
            self.assertIs(args[0], message)
            self.assertEqual(args[1], metadata["thumbnail"])
            self.assertIn("Sample title", args[2])
            self.assertEqual(kwargs["media_type"], "photo")
            self.assertNotIn("reply_markup", kwargs)
            token = plugin._WIZARD_BY_KEY[(-10042, 42)]
            session = plugin._WIZARDS[token]
            self.assertIs(session["message"], preview)
            self.assertEqual(session["message_id"], preview.id)
            self.assertIsNotNone(preview.reply_markup)
            self.assertIn("Thumbnail and details are ready below", message.edits[-1][0])

    async def test_new_preview_replaces_the_requesters_previous_wizard(self):
        with _loaded_plugin() as plugin:
            client = _FakeClient()
            key = (-10042, 42)
            settings = await plugin._get_user_settings(key)
            selection = {
                "kind": "auto",
                "quality": "best",
                "container": "original",
                "include_metadata": True,
                "settings": settings,
            }
            first_message = _FakeMessage(["download", "https://example.org/one"])
            second_message = _FakeMessage(["download", "https://example.org/two"])
            with patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=_sample_metadata()
            ):
                await plugin._start_download_request(
                    client, first_message, "https://example.org/one", selection, key, show_wizard=True
                )
                previous_token = plugin._WIZARD_BY_KEY[key]
                plugin._RATE_LIMITED.clear()
                await plugin._start_download_request(
                    client, second_message, "https://example.org/two", selection, key, show_wizard=True
                )

            current_token = plugin._WIZARD_BY_KEY[key]
            self.assertNotEqual(previous_token, current_token)
            self.assertNotIn(previous_token, plugin._WIZARDS)
            self.assertIn(current_token, plugin._WIZARDS)
            self.assertIn("Replaced by a newer download request", first_message.edits[-1][0])

    async def test_settings_callback_is_scoped_and_updates_interactive_controls(self):
        with _loaded_plugin() as plugin:
            message = _FakeMessage(["settings"])
            wrong_user = _FakeQuery(message, "mds:-10042:42:kind:audio", user_id=43)
            await plugin.download_settings_callback(None, wrong_user)
            self.assertTrue(wrong_user.answers[-1][1])
            self.assertEqual((await plugin._get_user_settings((-10042, 42)))["media_type"], "video")

            owner = _FakeQuery(message, "mds:-10042:42:kind:audio")
            await plugin.download_settings_callback(None, owner)
            settings = await plugin._get_user_settings((-10042, 42))
            self.assertEqual(settings["media_type"], "audio")
            self.assertEqual(owner.answers[-1], ("Saved", False))
            self.assertIsNotNone(message.reply_markup)

    async def test_settings_persist_and_auto_link_is_opt_in(self):
        with _loaded_plugin() as plugin:
            key = (-10042, 42)
            self.assertFalse((await plugin._get_user_settings(key))["auto_links"])
            saved = await plugin._save_user_settings(
                key, auto_links=True, media_type="audio", quality="720", container="mp3"
            )
            self.assertTrue(saved["auto_links"])
            self.assertEqual((saved["media_type"], saved["quality"], saved["container"]), ("audio", "720", "mp3"))

            metadata = _sample_metadata()
            message = _FakeMessage([], text="New clip https://example.org/clip/9")
            with patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=metadata
            ), patch.object(plugin, "_download_and_send", new_callable=AsyncMock) as download:
                await plugin.auto_link_download_command(_FakeClient(), message)
            download.assert_awaited_once()
            selection = download.await_args.args[3]
            self.assertEqual((selection["kind"], selection["quality"], selection["container"]), ("audio", "720", "mp3"))
            plugin._BUSY.clear()

            await plugin.shutdown()
            await plugin.startup()
            off_settings = await plugin._get_user_settings((-10042, 7))
            self.assertFalse(off_settings["auto_links"])

    def test_url_validation_rejects_private_targets_and_credentials(self):
        with _loaded_plugin() as plugin:
            for url in (
                "file:///etc/passwd",
                "http://127.0.0.1/video.mp4",
                "http://192.168.1.5/video.mp4",
                "http://localhost/video.mp4",
                "https://user:secret@example.org/media",
                "https://example.org:8443/media",
            ):
                with self.subTest(url=url):
                    self.assertFalse(plugin._validate_public_url(url)[0])

    def test_url_validation_resolves_public_hostname(self):
        with _loaded_plugin() as plugin:
            answer = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
            with patch("socket.getaddrinfo", return_value=[answer]) as resolver:
                self.assertEqual(plugin._validate_public_url("https://example.org/clip"), (True, ""))
            resolver.assert_called_once()

            private_answer = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 443))
            with patch("socket.getaddrinfo", return_value=[private_answer]):
                self.assertFalse(plugin._validate_public_url("https://private.example.org/clip")[0])

    def test_yt_dlp_options_use_private_workspace_and_are_bounded(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            cancel = __import__("threading").Event()
            workspace = Path(temp_dir)
            progress = []
            options = plugin._download_options(workspace, "video", cancel, progress.append)
            options["progress_hooks"][0]({"status": "downloading", "downloaded_bytes": 10})
            self.assertEqual(progress[0]["downloaded_bytes"], 10)
            self.assertEqual(Path(options["outtmpl"]).parent, workspace)
            self.assertTrue(options["noplaylist"])
            self.assertEqual(options["max_filesize"], plugin._MAX_FILE_BYTES)
            self.assertEqual(options["socket_timeout"], plugin._SOCKET_TIMEOUT_SECONDS)
            self.assertNotIn("cookiefile", options)
            self.assertNotIn("downloads/", options["outtmpl"])
            audio_options = plugin._download_options(workspace, "audio", cancel)
            self.assertEqual(audio_options["format"], "bestaudio/best")

    def test_progress_summary_handles_estimates_and_untrusted_numeric_fields(self):
        with _loaded_plugin() as plugin:
            summary = plugin._progress_summary(
                {
                    "downloaded_bytes": 5 * 1024 * 1024,
                    "total_bytes_estimate": 10 * 1024 * 1024,
                    "speed": 1024 * 1024,
                    "eta": 12,
                }
            )
            self.assertIn("50%", summary)
            self.assertIn("██████", summary)
            self.assertIn("<code>", summary)
            self.assertIn("5.0 MiB", summary)
            self.assertIn("1.0 MiB/s", summary)
            self.assertIn("12s left", summary)
            self.assertIn("0.0 MiB", plugin._progress_summary({"downloaded_bytes": "bad"}))
            extreme = plugin._progress_summary(
                {
                    "downloaded_bytes": 10**300,
                    "total_bytes": 1,
                    "speed": float("inf"),
                    "eta": float("inf"),
                }
            )
            self.assertIn("100%", extreme)
            self.assertNotIn("inf", extreme)

    async def test_progress_events_update_status_while_download_is_active(self):
        with _loaded_plugin() as plugin:
            queue = asyncio.Queue(maxsize=1)
            status = _FakeMessage(["status"])

            async def delayed_result():
                await asyncio.sleep(0.02)
                return "done"

            worker = asyncio.create_task(delayed_result())
            queue.put_nowait({"status": "finished"})
            result = await plugin._wait_for_download(worker, queue, status)
            self.assertEqual(result, "done")
            self.assertIn("Download complete", status.edits[0][0])

    async def test_completed_download_does_not_wait_for_a_progress_event(self):
        with _loaded_plugin() as plugin:
            worker = asyncio.create_task(asyncio.sleep(0, result="ready"))
            result = await asyncio.wait_for(
                plugin._wait_for_download(worker, asyncio.Queue(), _FakeMessage(["status"])),
                timeout=0.2,
            )
            self.assertEqual(result, "ready")

    def test_ytdlp_result_is_checked_for_media_size_and_extension(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            workspace = Path(temp_dir)
            options_seen = {}

            class FakeYoutubeDL:
                def __init__(self, options):
                    options_seen.update(options)

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return None

                def extract_info(self, _url, download=False):
                    self.assert_download = download
                    path = Path(options_seen["outtmpl"].replace("%(id)s", "sample").replace("%(ext)s", "mp4"))
                    path.write_bytes(b"media-bytes")
                    return {"id": "sample", "title": "A sample", "ext": "mp4"}

            fake_ytdlp = types.ModuleType("yt_dlp")
            fake_ytdlp.YoutubeDL = FakeYoutubeDL
            event = __import__("threading").Event()
            with patch.dict(sys.modules, {"yt_dlp": fake_ytdlp}):
                path, title = plugin._download_media_sync(
                    "https://example.org/video", workspace, "video", event
                )
            self.assertEqual(path.name, "sample.mp4")
            self.assertEqual(title, "A sample")
            self.assertTrue(options_seen["noplaylist"])

            path.unlink()

            class UnsupportedYoutubeDL(FakeYoutubeDL):
                def extract_info(self, _url, download=False):
                    path = Path(options_seen["outtmpl"].replace("%(id)s", "sample").replace("%(ext)s", "txt"))
                    path.write_bytes(b"not media")
                    return {"id": "sample", "title": "Text", "ext": "txt"}

            fake_ytdlp.YoutubeDL = UnsupportedYoutubeDL
            with patch.dict(sys.modules, {"yt_dlp": fake_ytdlp}):
                with self.assertRaises(plugin.MediaDownloadError):
                    plugin._download_media_sync("https://example.org/file", workspace, "video", event)

            class PlaylistYoutubeDL(FakeYoutubeDL):
                def extract_info(self, _url, download=False):
                    path = Path(options_seen["outtmpl"].replace("%(id)s", "playlist").replace("%(ext)s", "mp4"))
                    path.write_bytes(b"first item")
                    return {"_type": "playlist", "entries": [{"id": "first"}]}

            fake_ytdlp.YoutubeDL = PlaylistYoutubeDL
            with patch.dict(sys.modules, {"yt_dlp": fake_ytdlp}):
                with self.assertRaisesRegex(plugin.MediaDownloadError, "Playlists"):
                    plugin._download_media_sync("https://example.org/album", workspace, "video", event)

    async def test_handler_uploads_then_removes_the_isolated_file(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "prepared.mp4"
            target.write_bytes(b"bounded media")
            client = _FakeClient()
            message = _FakeMessage(["download", "https://example.org/video.mp4", "video"])

            def fake_download(_url, workspace, _kind, _cancel_event, _on_progress=None, _quality="best", _container="original"):
                path = Path(workspace) / "prepared.mp4"
                path.write_bytes(target.read_bytes())
                return path, "Prepared media"

            with patch.object(plugin, "_validate_public_url", return_value=(True, "")), patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=_sample_metadata()
            ), patch.object(plugin, "_download_media_sync", side_effect=fake_download):
                await plugin.media_download_command(client, message)

            self.assertEqual(len(client.videos), 1)
            self.assertEqual(client.documents, [])
            uploaded_path = Path(client.videos[0]["video"])
            self.assertTrue(client.videos[0]["supports_streaming"])
            self.assertFalse(uploaded_path.exists(), "temporary media should be removed after sending")
            self.assertIn("Prepared media", client.videos[0]["caption"])
            self.assertTrue(any("ᴜᴘʟᴏᴀᴅ · ꜱᴛᴇᴘ 3/3" in edit[0] for edit in message.edits))
            self.assertIn("ᴅᴏᴡɴʟᴏᴀᴅ ᴄᴏᴍᴘʟᴇᴛᴇ", message.edits[-1][0])
            self.assertFalse(plugin._BUSY)

    async def test_aoi_youtube_download_is_bounded_and_never_forwards_key(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            calls = []

            class Response:
                def __init__(self, status, headers, content=b""):
                    self.status, self.headers, self.content = status, headers, content
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self, size):
                    data, self.content = self.content[:size], self.content[size:]
                    return data

            def open_response(endpoint, params):
                calls.append((endpoint, params))
                if params:
                    return Response(302, {"location": "https://cdn.example.org/video"})
                return Response(200, {"content-type": "video/mp4"}, b"media")

            with patch.object(plugin, "_open_aoi_response", side_effect=open_response), \
                    patch.dict("os.environ", {"MEDIA_API_URL": "https://www.aoinetwork.in", "MEDIA_API_KEY": "secret"}), \
                    patch.object(plugin, "_validate_public_url", return_value=(True, "")):
                path = plugin._try_aoi_download("https://youtu.be/abcdefghijk", Path(temp_dir), "video", threading.Event(), "best", "mp4")
                self.assertEqual(path.read_bytes(), b"media")
                self.assertEqual(calls[0][1], {"key": "secret", "redirect": "1"})
                self.assertIsNone(calls[1][1])
                self.assertIsNone(plugin._try_aoi_download("https://youtube.com.evil.test/watch?v=abcdefghijk", Path(temp_dir), "video", threading.Event(), "best", "mp4"))
                self.assertIsNone(plugin._try_aoi_download("https://youtu.be/abcdefghijk", Path(temp_dir), "video", threading.Event(), "720", "mp4"))
                self.assertIsNone(plugin._try_aoi_download("https://youtu.be/abcdefghijk", Path(temp_dir), "video", threading.Event(), "best", "original"))
                with patch.object(plugin, "_MAX_FILE_BYTES", 2):
                    with self.assertRaises(plugin.MediaDownloadError):
                        plugin._try_aoi_download("https://youtu.be/abcdefghijk", Path(temp_dir), "video", threading.Event(), "best", "mp4")
                self.assertFalse((Path(temp_dir) / "aoi-media.mp4.part").exists())

    async def test_aoi_rejects_key_leaking_and_private_redirects(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            class Response:
                status = 302
                def __init__(self, url):
                    self.headers = {"location": url}
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass

            for location in ("https://cdn.example.org/?key=sec%72et", "https://127.0.0.1/private"):
                def validate(url):
                    return ("127.0.0.1" not in url, "")
                with self.subTest(location=location), patch.dict(
                    "os.environ", {"MEDIA_API_URL": "https://www.aoinetwork.in", "MEDIA_API_KEY": "secret"}
                ), patch.object(plugin, "_validate_public_url", side_effect=validate), patch.object(
                    plugin, "_open_aoi_response", return_value=Response(location)
                ) as opened:
                    result = plugin._try_aoi_download(
                        "https://youtu.be/abcdefghijk", Path(temp_dir), "video", threading.Event(), "best", "mp4"
                    )
                    self.assertIsNone(result)
                    self.assertEqual(opened.call_count, 1)

    async def test_aoi_unavailable_preserves_existing_ytdlp_download(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            event = threading.Event()
            expected = (directory / "fallback.mp4", "fallback title")
            with patch.object(plugin, "_try_aoi_download", return_value=None), \
                    patch.object(plugin, "_download_media_sync", return_value=expected) as fallback:
                result = plugin._download_with_aoi_fallback_sync(
                    "https://youtu.be/abcdefghijk", directory, "video", event, None, "best", "mp4", "title"
                )
            self.assertEqual(result, expected)
            fallback.assert_called_once_with("https://youtu.be/abcdefghijk", directory, "video", event, None, "best", "mp4")

    async def test_audio_probe_and_silent_video_upload(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "clip.mp4"
            path.write_bytes(b"video")
            message = _FakeMessage(["download"])
            cases = [
                ('{"streams":[{"codec_type":"video"}]}', True),
                ('{"streams":[{"codec_type":"video"},{"codec_type":"audio"}]}', False),
                ('{"streams":[]}', None),
                ('invalid json', None),
            ]
            for output, expected in cases:
                with self.subTest(output=output), patch.object(
                    plugin.subprocess, "run", return_value=types.SimpleNamespace(stdout=output)
                ) as run:
                    self.assertIs(plugin._video_is_silent(path), expected)
                    self.assertIn("file,pipe", run.call_args.args[0])
                    self.assertEqual(run.call_args.kwargs["timeout"], 5)
            with patch.object(plugin.subprocess, "run", side_effect=FileNotFoundError):
                self.assertIsNone(plugin._video_is_silent(path))
            for result in (True, False, None):
                client = _FakeClient()
                with patch.object(plugin, "_video_is_silent", return_value=result):
                    await plugin._send_downloaded_media(client, message, path, path.name, "caption", "video")
                self.assertEqual(client.videos[0].get("no_sound"), True if result is True else None)

    async def test_video_metadata_thumbnail_and_thumbnail_rejection_retry(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "clip.mp4"
            path.write_bytes(b"video")
            thumb = Path(temp_dir) / "telegram-preview.jpg"
            output = '{"streams":[{"codec_type":"video","width":640,"height":360}],"format":{"duration":"12.5"}}'
            with patch.object(plugin.subprocess, "run", return_value=types.SimpleNamespace(stdout=output)):
                info = plugin._probe_video(path)
            self.assertEqual(info, {"silent": True, "width": 640, "height": 360, "duration": 12})

            def generate(args, **_kwargs):
                thumb.write_bytes(b"jpeg")
                self.assertIn("file,pipe", args)
            with patch.object(plugin.subprocess, "run", side_effect=generate):
                self.assertEqual(plugin._make_video_thumbnail(path), thumb)
            with patch.object(plugin.subprocess, "run", side_effect=FileNotFoundError):
                self.assertIsNone(plugin._make_video_thumbnail(path))

            class RetryClient(_FakeClient):
                async def send_video(self, **kwargs):
                    if kwargs.get("thumb"):
                        self.video_attempts += 1
                        raise plugin.BadRequest("bad thumbnail")
                    await super().send_video(**kwargs)

            client = RetryClient()
            delivery = await plugin._send_downloaded_media(
                client, _FakeMessage(["download"]), path, path.name, "caption", "video",
                video_info=info, thumbnail=thumb,
            )
            self.assertEqual(delivery, "video")
            self.assertEqual(client.video_attempts, 2)
            self.assertEqual(client.videos[0]["width"], 640)
            self.assertEqual(client.videos[0]["height"], 360)
            self.assertEqual(client.videos[0]["duration"], 12)
            self.assertTrue(client.videos[0]["no_sound"])
            self.assertNotIn("thumb", client.videos[0])

    async def test_non_mp4_video_uses_document_and_bad_video_request_falls_back(self):
        with _loaded_plugin() as plugin, tempfile.TemporaryDirectory() as temp_dir:
            message = _FakeMessage(["download"])
            mkv_path = Path(temp_dir) / "clip.mkv"
            mkv_path.write_bytes(b"video")
            client = _FakeClient()

            delivery = await plugin._send_downloaded_media(
                client, message, mkv_path, "clip.mkv", "caption", "video"
            )
            self.assertEqual(delivery, "document")
            self.assertEqual(client.video_attempts, 0)
            self.assertEqual(client.documents[0]["document"], str(mkv_path))

            mp4_path = Path(temp_dir) / "rejected.mp4"
            mp4_path.write_bytes(b"video")
            fallback_client = _FakeClient()
            fallback_client.video_error = plugin.BadRequest("Unsupported video")
            delivery = await plugin._send_downloaded_media(
                fallback_client, message, mp4_path, "rejected.mp4", "caption", "video"
            )
            self.assertEqual(delivery, "document")
            self.assertEqual(fallback_client.video_attempts, 1)
            self.assertEqual(fallback_client.videos, [])
            self.assertEqual(fallback_client.documents[0]["document"], str(mp4_path))

    async def test_plugin_shutdown_gates_new_requests_until_reenabled(self):
        with _loaded_plugin() as plugin:
            await plugin.shutdown()
            self.assertTrue(plugin._SHUTTING_DOWN)
            message = _FakeMessage(["download", "https://example.org/video.mp4"])
            await plugin.media_download_command(_FakeClient(), message)
            self.assertEqual(message.replies, [])
            self.assertFalse(plugin._BUSY)

            await plugin.startup()
            self.assertFalse(plugin._SHUTTING_DOWN)

    async def test_download_cancel_stops_active_handler_and_cleans_workspace(self):
        with _loaded_plugin() as plugin:
            started = threading.Event()
            release_worker = threading.Event()
            worker_result = {}
            client = _FakeClient()
            request = _FakeMessage(["download", "https://example.org/slow.mp4", "video"])

            def slow_download(_url, workspace, _kind, _cancel_event, _on_progress=None, _quality="best", _container="original"):
                directory = Path(workspace)
                worker_result["directory"] = directory
                (directory / "partial.mp4.part").write_bytes(b"partial")
                started.set()
                release_worker.wait(2)
                (directory / "finished.mp4").write_bytes(b"finished")
                return directory / "finished.mp4", "Late media"

            with patch.object(plugin, "_validate_public_url", return_value=(True, "")), patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=_sample_metadata()
            ), patch.object(plugin, "_download_media_sync", side_effect=slow_download):
                active = asyncio.create_task(plugin.media_download_command(client, request))
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                directory = worker_result["directory"]
                cancel = _FakeMessage(["download", "cancel"])
                await plugin.media_download_command(client, cancel)
                self.assertIn("Cancellation requested", cancel.replies[-1][0])
                with self.assertRaises(asyncio.CancelledError):
                    await active

                self.assertTrue(directory.exists(), "workspace stays until the cancelled worker exits")
                self.assertTrue(plugin._BACKGROUND_WORKERS)
                worker = next(iter(plugin._BACKGROUND_WORKERS))
                release_worker.set()
                await asyncio.wait_for(worker, timeout=2)

            self.assertFalse(directory.exists())
            self.assertFalse(plugin._BUSY)
            self.assertFalse(plugin._ACTIVE_BY_KEY)
            self.assertEqual(client.documents, [])

    async def test_workspace_setup_failure_releases_user_lock_and_allows_retry(self):
        with _loaded_plugin() as plugin:
            message = _FakeMessage(["download", "https://example.org/video.mp4", "video"])
            with patch.object(plugin.tempfile, "TemporaryDirectory", side_effect=OSError("disk full")), patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=_sample_metadata()
            ):
                await plugin.media_download_command(_FakeClient(), message)
            self.assertFalse(plugin._BUSY)
            self.assertTrue(plugin._RATE_LIMITED)
            self.assertIn("private download workspace", message.edits[-1][0])

    async def test_timeout_keeps_workspace_until_background_worker_exits(self):
        with _loaded_plugin() as plugin:
            started = threading.Event()
            release_worker = threading.Event()
            worker_result = {}

            def slow_download(_url, workspace, _kind, _cancel_event, _on_progress=None, _quality="best", _container="original"):
                directory = Path(workspace)
                worker_result["directory"] = directory
                (directory / "partial.mp4.part").write_bytes(b"partial")
                started.set()
                release_worker.wait(2)
                (directory / "finished.mp4").write_bytes(b"finished")
                return directory / "finished.mp4", "Late media"

            client = _FakeClient()
            message = _FakeMessage(["dl", "https://example.org/slow.mp4", "video"])
            with patch.object(plugin, "_validate_public_url", return_value=(True, "")), patch.object(
                plugin, "_inspect_request", new_callable=AsyncMock, return_value=_sample_metadata()
            ), patch.object(plugin, "_download_media_sync", side_effect=slow_download), patch.object(
                plugin, "_MAX_DOWNLOAD_SECONDS", 0.01
            ):
                await plugin.media_download_command(client, message)

            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            directory = worker_result["directory"]
            self.assertTrue(directory.exists(), "timed-out worker still needs its private workspace")
            self.assertTrue(plugin._BACKGROUND_WORKERS)
            worker = next(iter(plugin._BACKGROUND_WORKERS))
            release_worker.set()
            await asyncio.wait_for(worker, timeout=2)
            self.assertFalse(directory.exists(), "workspace is removed after the background worker exits")
            self.assertEqual(client.documents, [])


if __name__ == "__main__":
    unittest.main()

"""Security, isolation, and dispatch tests for the bundled media downloader."""
from __future__ import annotations

import asyncio
import importlib.util
import socket
import sys
import tempfile
import threading
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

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


class _TTLCache(dict):
    def __init__(self, maxsize=0, ttl=0):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl


class _FakeMessage:
    def __init__(self, command, *, reply_to=None):
        self.command = command
        self.from_user = types.SimpleNamespace(id=42, is_bot=False)
        self.chat = types.SimpleNamespace(id=-10042)
        self.reply_to_message = reply_to
        self.id = 7
        self.replies = []
        self.edits = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return self

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))
        return self


class _FakeClient:
    def __init__(self):
        self.documents = []

    async def send_document(self, **kwargs):
        self.documents.append(kwargs)


@contextmanager
def _loaded_plugin():
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = _ClientDecorator
    pyrogram.filters = types.SimpleNamespace(
        command=lambda _commands: _Filter(),
        group=_Filter(),
        private=_Filter(),
    )
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = object
    pyrogram.types = pyrogram_types
    cachetools = types.ModuleType("cachetools")
    cachetools.TTLCache = _TTLCache
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.rich_card = lambda title, body, emoji=None: f"{title}: {body}"

    async def reply_panel(message, text, **_kwargs):
        return await message.reply_text(text)

    async def edit_panel(message, text, **_kwargs):
        return await message.edit_text(text)

    rich_ui.reply_panel = reply_panel
    rich_ui.edit_panel = edit_panel
    stubs = {
        "pyrogram": pyrogram,
        "pyrogram.types": pyrogram_types,
        "cachetools": cachetools,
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

    def test_reply_accepts_plain_or_hidden_text_link(self):
        with _loaded_plugin() as plugin:
            plain = _FakeMessage(
                ["dl"],
                reply_to=types.SimpleNamespace(text="Here: https://example.org/reel/7"),
            )
            self.assertEqual(plugin._request_from_message(plain), ("https://example.org/reel/7", "video"))

            hidden = _FakeMessage(
                ["dl"],
                reply_to=types.SimpleNamespace(
                    text="Open post",
                    caption=None,
                    entities=[types.SimpleNamespace(type="text_link", url="https://example.org/photo/9")],
                    caption_entities=[],
                ),
            )
            self.assertEqual(plugin._request_from_message(hidden), ("https://example.org/photo/9", "video"))

            command_link = _FakeMessage(["download", "Open clip"])
            command_link.entities = [types.SimpleNamespace(type="text_link", url="https://example.org/clip/4")]
            self.assertEqual(plugin._request_from_message(command_link), ("https://example.org/clip/4", "video"))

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
            self.assertEqual(audio_options["format"], "bestaudio")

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
            self.assertIn("5.0 MiB", summary)
            self.assertIn("1.0 MiB/s", summary)
            self.assertIn("12s left", summary)
            self.assertIn("0.0 MiB", plugin._progress_summary({"downloaded_bytes": "bad"}))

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
            message = _FakeMessage(["download", "https://example.org/video.mp4"])

            def fake_download(_url, workspace, _kind, _cancel_event, _on_progress=None):
                path = Path(workspace) / "prepared.mp4"
                path.write_bytes(target.read_bytes())
                return path, "Prepared media"

            with patch.object(plugin, "_validate_public_url", return_value=(True, "")), patch.object(
                plugin, "_download_media_sync", side_effect=fake_download
            ):
                await plugin.media_download_command(client, message)

            self.assertEqual(len(client.documents), 1)
            uploaded_path = Path(client.documents[0]["document"])
            self.assertFalse(uploaded_path.exists(), "temporary media should be removed after sending")
            self.assertIn("Prepared media", client.documents[0]["caption"])
            self.assertFalse(plugin._BUSY)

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
            request = _FakeMessage(["download", "https://example.org/slow.mp4"])

            def slow_download(_url, workspace, _kind, _cancel_event, _on_progress=None):
                directory = Path(workspace)
                worker_result["directory"] = directory
                (directory / "partial.mp4.part").write_bytes(b"partial")
                started.set()
                release_worker.wait(2)
                (directory / "finished.mp4").write_bytes(b"finished")
                return directory / "finished.mp4", "Late media"

            with patch.object(plugin, "_validate_public_url", return_value=(True, "")), patch.object(
                plugin, "_download_media_sync", side_effect=slow_download
            ):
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
            message = _FakeMessage(["download", "https://example.org/video.mp4"])
            with patch.object(plugin.tempfile, "TemporaryDirectory", side_effect=OSError("disk full")):
                await plugin.media_download_command(_FakeClient(), message)
            self.assertFalse(plugin._BUSY)
            self.assertFalse(plugin._RATE_LIMITED)
            self.assertIn("couldn't start", message.replies[-1][0])

    async def test_timeout_keeps_workspace_until_background_worker_exits(self):
        with _loaded_plugin() as plugin:
            started = threading.Event()
            release_worker = threading.Event()
            worker_result = {}

            def slow_download(_url, workspace, _kind, _cancel_event, _on_progress=None):
                directory = Path(workspace)
                worker_result["directory"] = directory
                (directory / "partial.mp4.part").write_bytes(b"partial")
                started.set()
                release_worker.wait(2)
                (directory / "finished.mp4").write_bytes(b"finished")
                return directory / "finished.mp4", "Late media"

            client = _FakeClient()
            message = _FakeMessage(["dl", "https://example.org/slow.mp4"])
            with patch.object(plugin, "_validate_public_url", return_value=(True, "")), patch.object(
                plugin, "_download_media_sync", side_effect=slow_download
            ), patch.object(plugin, "_MAX_DOWNLOAD_SECONDS", 0.01):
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

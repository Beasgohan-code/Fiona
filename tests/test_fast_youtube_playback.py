"""Fast audio streaming keeps the reliable download path as a fallback."""
import ast
import asyncio
import os
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

PATH = Path(__file__).resolve().parents[1] / 'music/AoiMusic/utils/stream/stream.py'


def make_player(*, instant=True, video=False, direct='https://cdn.test/audio', fail_play=False, timeout=False):
    tree = ast.parse(PATH.read_text())
    node = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'play_youtube_source')
    youtube = types.SimpleNamespace(_api_download=AsyncMock(return_value='downloads/fallback.mp3'),
                                    invalidate_media_url=Mock(), stream_url=AsyncMock(return_value=(0, None)))
    lookup = AsyncMock(side_effect=asyncio.TimeoutError if timeout else None, return_value=direct)
    async def play(path):
        paths.append(path)
        if fail_play and path == direct:
            raise OSError('unavailable')
    async def progress(awaitable, *_): return await awaitable
    paths = []
    ns = {'config':types.SimpleNamespace(MEDIA_API_URL='https://media.test', MEDIA_API_KEY='configured',
                                         SHIZUMUSIC_API_URL='', SHIZUMUSIC_API_KEY=''),
          'asyncio':asyncio, 'Platform':types.SimpleNamespace(youtube=youtube), 'MEDIA_ERRORS':(RuntimeError,),
          'aiohttp':types.SimpleNamespace(ClientError=RuntimeError), 'slog':types.SimpleNamespace(warning=Mock(), exception=Mock()),
          '_update_play_status':AsyncMock(), '_await_with_progress':progress, '_api_stream_url':lookup,
          '_youtube_download_error_hint':str, 'AssistantErr':RuntimeError, 'os':os, '_STREAM_LOG':'Stream',
          'download_cached_audio':AsyncMock(return_value=None), 'schedule_store_audio':Mock()}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(PATH), 'exec'), ns)
    return ns['play_youtube_source']('vid123', video, None, play, instant=instant), youtube, lookup, paths


class FastPlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_audio_avoids_downloading(self):
        task, youtube, lookup, paths = make_player()
        self.assertEqual(await task, 'https://cdn.test/audio')
        lookup.assert_awaited_once(); youtube._api_download.assert_not_awaited()
        self.assertEqual(paths, ['https://cdn.test/audio'])

    async def test_failed_stream_invalidates_url_and_plays_local_file(self):
        task, youtube, lookup, paths = make_player(fail_play=True)
        self.assertEqual(await task, 'downloads/fallback.mp3')
        youtube.invalidate_media_url.assert_called_once_with('vid123', 'audio')
        self.assertEqual(paths, ['https://cdn.test/audio', 'downloads/fallback.mp3'])

    async def test_slow_provider_goes_directly_to_download(self):
        task, youtube, lookup, paths = make_player(timeout=True)
        self.assertEqual(await task, 'downloads/fallback.mp3')
        lookup.assert_awaited_once(); youtube._api_download.assert_awaited_once()

    async def test_video_and_disabled_instant_keep_download_first(self):
        for options in ({'video':True}, {'instant':False}):
            task, youtube, lookup, paths = make_player(**options)
            self.assertEqual(await task, 'downloads/fallback.mp3')
            lookup.assert_not_awaited(); youtube._api_download.assert_awaited_once()

    async def test_ytdlp_direct_audio_before_api_download(self):
        tree = ast.parse(PATH.read_text())
        node = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'play_youtube_source')
        youtube = types.SimpleNamespace(stream_url=AsyncMock(return_value=(1, 'https://cdn.test/direct')),
                                        _api_download=AsyncMock(), invalidate_media_url=Mock())
        ns = {'config':types.SimpleNamespace(MEDIA_API_URL='', MEDIA_API_KEY='', SHIZUMUSIC_API_URL='https://api.test', SHIZUMUSIC_API_KEY='set'),
              'asyncio':asyncio, 'Platform':types.SimpleNamespace(youtube=youtube), 'MEDIA_ERRORS':(RuntimeError,),
              'aiohttp':types.SimpleNamespace(ClientError=RuntimeError), 'slog':types.SimpleNamespace(warning=Mock()),
              '_update_play_status':AsyncMock(), 'download_cached_audio':AsyncMock(return_value=None)}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(PATH), 'exec'), ns)
        play = AsyncMock()
        self.assertEqual(await ns['play_youtube_source']('vid', False, None, play), 'https://cdn.test/direct')
        play.assert_awaited_once_with('https://cdn.test/direct'); youtube._api_download.assert_not_awaited()

    async def test_cancelled_direct_lookup_kills_ytdlp_process(self):
        from unittest.mock import patch
        import time
        path = PATH.parents[2] / 'platforms/Youtube.py'
        tree = ast.parse(path.read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and any(isinstance(x, ast.AsyncFunctionDef) and x.name == 'stream_url' for x in n.body))
        node = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'stream_url')
        proc = types.SimpleNamespace(kill=Mock(), wait=AsyncMock())
        started = asyncio.Event()
        async def communicate():
            started.set(); await asyncio.Event().wait()
        proc.communicate = communicate
        ns = {'asyncio':asyncio, 'time':time, '_log':Mock(), 'config':types.SimpleNamespace(MEDIA_API_KEY=''),
              '_VIDEO_FMT':'video', '_AUDIO_FMT':'audio', 'yt_dlp_binary':lambda:'yt-dlp',
              '_proxy_args':lambda:[], '_cookie_args':lambda:[], '_pot_args':lambda:[], '_js_runtime_args':lambda:[],
              '_YT_CLIENTS_STR':'web', '_YT_HTTP_HEADERS':{'User-Agent':'agent'}, '_YT_SUBPROCESS_TIMEOUT':60}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), ns)
        with patch.object(asyncio, 'create_subprocess_exec', new=AsyncMock(return_value=proc)):
            task = asyncio.create_task(ns['stream_url'](types.SimpleNamespace(base='https://youtube.test/'), 'video', videoid=True, use_api=False))
            await started.wait(); task.cancel()
            with self.assertRaises(asyncio.CancelledError): await task
        proc.kill.assert_called_once(); proc.wait.assert_awaited_once()

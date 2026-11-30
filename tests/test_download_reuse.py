"""Behavioral tests for _download_with_extracted.

The helper is extracted from the real source via AST and exec'd with stubs
so the reuse-vs-reextract behavior is exercised for real. Source pins check
that the four download call sites (audio/video/song-video/song-audio) all
route through the helper instead of calling YoutubeDL.download() directly.
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = ROOT / "music" / "AoiMusic" / "platforms" / "Youtube.py"
SRC = SRC_PATH.read_text(encoding="utf-8")
TREE = ast.parse(SRC)


def _segment(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(SRC, node)
    raise AssertionError(f"{name} not found in Youtube.py")


class _FakeYdl:
    def __init__(self, behavior):
        self.behavior = behavior
        self.process_calls = []
        self.download_calls = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    def process_ie_result(self, info, download=True):
        self.process_calls.append((info, download))
        if self.behavior == "process_raises":
            raise RuntimeError("postprocess boom")
        return info

    def download(self, urls):
        self.download_calls.append(list(urls))


def _module(behavior="ok"):
    logs = []
    state = {"ydl": None}

    def _get_youtube_dl():
        def factory(opts):
            assert isinstance(opts, dict)
            state["ydl"] = _FakeYdl(behavior)
            return state["ydl"]

        return factory

    def _log(level, msg, *args):
        logs.append((level, msg % args if args else msg))

    g = {"_get_youtube_dl": _get_youtube_dl, "_log": _log}
    exec(_segment("_download_with_extracted"), g)
    return g["_download_with_extracted"], state, logs


class DownloadReuseTests(unittest.TestCase):
    def test_extracted_info_is_reused_not_reextracted(self):
        fn, state, logs = _module("ok")
        info = {"id": "abc123", "ext": "webm", "_type": "video"}
        opts = {"format": "bestaudio/best", "outtmpl": "downloads/%(id)s.%(ext)s"}
        fn(info, opts, "https://www.youtube.com/watch?v=abc123")
        ydl = state["ydl"]
        self.assertEqual(ydl.process_calls, [(info, True)])
        self.assertEqual(ydl.download_calls, [])
        self.assertTrue(ydl.closed)

    def test_process_failure_falls_back_to_full_download(self):
        fn, state, logs = _module("process_raises")
        info = {"id": "abc123", "ext": "webm"}
        fn(info, {"format": "best"}, "https://www.youtube.com/watch?v=abc123")
        ydl = state["ydl"]
        self.assertEqual(len(ydl.process_calls), 1)
        self.assertEqual(ydl.download_calls, [["https://www.youtube.com/watch?v=abc123"]])
        self.assertTrue(any("process_ie_result" in msg for _, msg in logs))

    def test_missing_info_goes_straight_to_full_download(self):
        fn, state, logs = _module("ok")
        fn(None, {"format": "best"}, "https://www.youtube.com/watch?v=x")
        ydl = state["ydl"]
        self.assertEqual(ydl.process_calls, [])
        self.assertEqual(ydl.download_calls, [["https://www.youtube.com/watch?v=x"]])


class DownloadSitePins(unittest.TestCase):
    def test_all_four_sites_use_the_helper(self):
        call_sites = SRC.count("\n            _download_with_extracted(info, download_opts, link)")
        self.assertEqual(call_sites, 4)

    def test_no_direct_download_call_outside_the_helper(self):
        helper_body = _segment("_download_with_extracted")
        remainder = SRC.replace(helper_body, "")
        self.assertNotIn("x.download([link])", remainder)
        self.assertNotIn("ydl.download([link])", remainder)


if __name__ == "__main__":
    unittest.main()

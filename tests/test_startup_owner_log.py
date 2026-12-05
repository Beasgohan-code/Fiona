"""Startup owner-DM logging must fall back to text when artwork cannot send."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START_LOG = ROOT / "waifu" / "aoiwaifu" / "unit" / "aoi_log.py"


class _Response:
    def __init__(self, payload=None, error=None):
        self.payload = payload or {"ok": True}
        self.error = error

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        return self.payload


def _load_start_logger(post):
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return post(url, **kwargs)

    requests = types.ModuleType("requests")
    requests.post = fake_post
    config = types.ModuleType("aoiwaifu")
    config.TOKEN = "test-token"
    config.OWNER_ID = 24680
    config.WAIFU_START_IMAGE = "/missing/start-art.jpg"
    saved = {name: sys.modules.get(name) for name in ("requests", "aoiwaifu")}
    sys.modules["requests"] = requests
    sys.modules["aoiwaifu"] = config
    try:
        module = types.ModuleType("startup_log_under_test")
        exec(compile(START_LOG.read_text(encoding="utf-8"), str(START_LOG), "exec"), module.__dict__)
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
    return module, calls


class StartupOwnerLogTests(unittest.TestCase):
    def test_missing_art_sends_text_notice_to_configured_owner(self):
        module, calls = _load_start_logger(lambda _url, **_kw: _Response())
        self.assertTrue(module.send_start_message())
        self.assertEqual(len(calls), 1)
        url, kwargs = calls[0]
        self.assertTrue(url.endswith("/sendMessage"))
        self.assertEqual(kwargs["json"]["chat_id"], 24680)
        self.assertIn("Nyxa is now online", kwargs["json"]["text"])

    def test_failed_photo_retries_as_text(self):
        def post(url, **_kwargs):
            if url.endswith("/sendPhoto"):
                return _Response(error=RuntimeError("photo rejected"))
            return _Response()

        module, calls = _load_start_logger(post)
        module.IMAGE_URL = "https://example.invalid/start.jpg"
        self.assertTrue(module.send_start_message())
        self.assertEqual([url.rsplit("/", 1)[-1] for url, _ in calls], ["sendPhoto", "sendMessage"])

    def test_unconfigured_owner_does_not_send_to_peer_zero(self):
        module, calls = _load_start_logger(lambda _url, **_kw: _Response())
        module.CHAT_ID = 0
        self.assertFalse(module.send_start_message())
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()

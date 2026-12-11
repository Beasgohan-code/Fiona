"""Keep JioSaavn search HTTP non-blocking inside the shared bot loop."""
import ast
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "music" / "AoiMusic" / "platforms" / "JioSavan.py"


def _load_search_method(aiohttp, timeout):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    saavn = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "Saavn"
    )
    search = next(
        node
        for node in saavn.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_search"
    )
    namespace = {
        "aiohttp": aiohttp,
        "SEARCH_TIMEOUT": timeout,
        "SEARCH_CALL": {"type": "song", "limit": 5},
        "API": "https://search.invalid/api",
    }
    exec(compile(ast.Module(body=[search], type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace["_search"]


class _FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.raise_called = False
        self.json_options = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def raise_for_status(self):
        self.raise_called = True

    async def json(self, **kwargs):
        self.json_options = kwargs
        return self.payload


class _FakeSession:
    def __init__(self, response):
        self.response = response
        self.request = None
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        self.closed = True

    def get(self, url, *, params):
        self.request = (url, params)
        return self.response


class _FakeAiohttp:
    def __init__(self, session):
        self.session = session
        self.timeout = None

    def ClientSession(self, *, timeout):
        self.timeout = timeout
        return self.session


class _FakeSaavn:
    def __init__(self):
        self.song_tokens = []

    @staticmethod
    def token(url):
        return url.rstrip("/").rsplit("/", 1)[-1]

    async def _song(self, token):
        self.song_tokens.append(token)
        return {"id": token, "name": "Resolved song"}


class JioSaavnSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_uses_bounded_async_http_and_resolves_first_match(self):
        match_url = "https://www.jiosaavn.com/song/sample/abc123"
        response = _FakeResponse({"songs": {"data": [{"url": match_url, "id": "abc123"}]}})
        session = _FakeSession(response)
        aiohttp = _FakeAiohttp(session)
        timeout = types.SimpleNamespace(total=20)
        search = _load_search_method(aiohttp, timeout)
        saavn = _FakeSaavn()

        result = await search(saavn, "sample track")

        self.assertEqual(result["name"], "Resolved song")
        self.assertEqual(result["perma_url"], match_url)
        self.assertEqual(saavn.song_tokens, ["abc123"])
        self.assertEqual(aiohttp.timeout, timeout)
        self.assertEqual(session.request[0], "https://search.invalid/api")
        self.assertEqual(session.request[1]["query"], "sample track")
        self.assertTrue(response.raise_called)
        self.assertEqual(response.json_options, {"content_type": None})
        self.assertTrue(session.closed)

    async def test_search_rejects_malformed_or_empty_payload(self):
        for payload in ({}, {"songs": {"data": "not-a-list"}}, {"songs": {"data": []}}):
            with self.subTest(payload=payload):
                response = _FakeResponse(payload)
                session = _FakeSession(response)
                search = _load_search_method(_FakeAiohttp(session), object())
                with self.assertRaisesRegex(ValueError, "No results found"):
                    await search(_FakeSaavn(), "missing")

    def test_async_search_does_not_use_blocking_requests(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        saavn = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Saavn")
        search = next(node for node in saavn.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "_search")
        blocking_calls = [
            node
            for node in ast.walk(search)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "requests"
        ]
        self.assertEqual(blocking_calls, [])
        self.assertTrue(any(isinstance(node, ast.Await) for node in ast.walk(search)))


if __name__ == "__main__":
    unittest.main()

"""A media URL probe inspects status headers without downloading the track."""
import ast
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

PATH = Path(__file__).resolve().parents[1] / 'music/AoiMusic/platforms/Youtube.py'


def load_probe(status=200, failure=None):
    tree = ast.parse(PATH.read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and any(isinstance(m, ast.AsyncFunctionDef) and m.name == '_url_reachable' for m in n.body))
    node = next(m for m in cls.body if isinstance(m, ast.AsyncFunctionDef) and m.name == '_url_reachable')
    node.decorator_list = []
    calls = []
    class Response:
        status_code = status
        async def __aenter__(self):
            calls.append('response_open')
            if failure:
                raise failure
            return self
        async def __aexit__(self, *args): calls.append('response_close')
    class Client:
        def __init__(self, **kwargs): calls.append(('client', kwargs))
        async def __aenter__(self): return self
        async def __aexit__(self, *args): calls.append('client_close')
        def stream(self, method, url):
            calls.append(('stream', method, url))
            return Response()
        async def get(self, url):
            raise AssertionError('GET must not buffer the entire media body')
    ns = {'httpx':types.SimpleNamespace(AsyncClient=Client), '_YT_HTTP_HEADERS':{'User-Agent':'test'}, 'PROXY':''}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(PATH), 'exec'), ns)
    return ns['_url_reachable'], calls


class UrlProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_status_without_reading_body(self):
        for status in (200, 206):
            probe, calls = load_probe(status)
            self.assertEqual(await probe('https://media.test/file'), (True, ''))
            self.assertEqual(calls[0][1]['headers']['Range'], 'bytes=0-1023')
            self.assertIn('response_close', calls)
            self.assertIn('client_close', calls)

    async def test_rejects_forbidden_and_closes_response(self):
        probe, calls = load_probe(403)
        self.assertEqual(await probe('https://media.test/file'), (False, 'http_403'))
        self.assertIn('response_close', calls)

    async def test_network_error_returns_type_without_sensitive_details(self):
        probe, calls = load_probe(failure=TimeoutError('secret URL'))
        self.assertEqual(await probe('https://media.test/file'), (False, 'TimeoutError'))
        self.assertIn('client_close', calls)

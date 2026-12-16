"""Dynamic NVIDIA catalog, bounded fallback and owner-only live probes."""
import asyncio
import json
import types
import unittest
from unittest.mock import AsyncMock
from test_social_plugins import CHATBOT_PATH, _FakeHTTPClient, _FakeMessage, _plugin_environment


class NvidiaChatbotTests(unittest.IsolatedAsyncioTestCase):
    async def test_catalog_filters_and_limits_to_text_chat(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            entries = {'data': [
                {'id': 'meta/llama-3.3-70b-instruct'},
                {'id': 'deepseek-ai/deepseek-v4-flash'},
                {'id': 'company/future', 'model_type': 'chat'},
                {'id': 'company/encoder', 'model_type': 'embedding'},
                {'id': 'company/chat-guard'}, {'id': '<img src=x>', 'model_type': 'chat'},
                {'id': 'company/unknown'}, {'id': 'company/future', 'model_type': 'chat'},
            ]}
            self.assertEqual(m._catalog_chat_models(entries), (
                'deepseek-ai/deepseek-v4-flash', 'meta/llama-3.3-70b-instruct', 'company/future'))
            self.assertEqual(m._catalog_chat_models({'data': {}}), ())
            self.assertTrue(m._is_nvidia_endpoint('https://integrate.api.nvidia.com/v1/chat/completions'))
            self.assertFalse(m._is_nvidia_endpoint('https://integrate.api.nvidia.com.attacker.example/v1'))
            self.assertFalse(m._is_nvidia_endpoint('http://integrate.api.nvidia.com/v1'))
            self.assertEqual(m._initial_model('https://integrate.api.nvidia.com/v1/chat/completions', 'old/model'), '')
            self.assertEqual(m._initial_model('https://api.example/v1', 'my/model'), 'my/model')

    async def test_catalog_get_cached_and_bounded(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            calls = []
            class Response:
                def raise_for_status(self): pass
                async def aiter_bytes(self, chunk_size=None):
                    yield json.dumps({'data': [{'id': 'vendor/model-chat'}]}).encode()
            class Stream:
                async def __aenter__(self): return Response()
                async def __aexit__(self, *_): pass
            class Client(_FakeHTTPClient):
                def stream(self, method, url, **kwargs):
                    calls.append((method, url))
                    return Stream()
            m._HTTP = Client()
            self.assertEqual(await m._nvidia_catalog(), (('vendor/model-chat',), True))
            self.assertEqual(await m._nvidia_catalog(), (('vendor/model-chat',), True))
            self.assertEqual(calls, [('GET', 'https://integrate.api.nvidia.com/v1/models')])
            await m.shutdown()

    async def test_auto_fallback_and_global_error_stops(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._MODEL = 'ignored-model'
            m._nvidia_catalog = AsyncMock(return_value=(('one/chat', 'two/chat', 'three/chat', 'four/chat'), True))
            calls = []
            async def request(model, prompt, **kwargs):
                calls.append(model)
                if model != 'three/chat':
                    exc = m.httpx.HTTPStatusError('sensitive text')
                    exc.response = types.SimpleNamespace(status_code=503)
                    raise exc
                return 'OK'
            m._request_model = request
            self.assertEqual(await m._reply_to_api('hello'), 'OK')
            self.assertEqual(calls, ['one/chat', 'two/chat', 'three/chat'])
            calls.clear()
            self.assertEqual(await m._reply_to_api('again'), 'OK')
            self.assertEqual(calls, ['three/chat'])
            async def rejected(model, prompt, **kwargs):
                calls.append(model)
                exc = m.httpx.HTTPStatusError('private detail')
                exc.response = types.SimpleNamespace(status_code=429)
                raise exc
            m._request_model = rejected
            calls.clear()
            with self.assertRaises(m.httpx.HTTPStatusError):
                await m._reply_to_api('hello')
            self.assertEqual(len(calls), 1)
            m._API_URL = 'https://other.example/v1/chat/completions'
            calls.clear()
            with self.assertRaises(m.httpx.HTTPStatusError):
                await m._reply_to_api('hello')
            self.assertEqual(calls, ['ignored-model'])

    async def test_aiapi_private_owner_paging_and_no_secret_leak(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._API_KEY = 'supersecret'
            m._nvidia_catalog = AsyncMock(return_value=(tuple(f'vendor/chat-{i}' for i in range(7)), True))
            m._request_model = AsyncMock(return_value='OK')
            nonowner = _FakeMessage(command=['/aiapi'], user_id=2, chat_type='private', chat_id=2)
            await m.aiapi_command(None, nonowner)
            group = _FakeMessage(command=['/aiapi'], user_id=1, chat_type='supergroup')
            await m.aiapi_command(None, group)
            self.assertEqual(m._request_model.await_count, 0)
            owner = _FakeMessage(command=['/aiapi', '2'], user_id=1, chat_type='private', chat_id=1)
            await m.aiapi_command(None, owner)
            self.assertEqual(m._request_model.await_count, 3)
            report = owner.replies[-1][0]
            self.assertIn('Page 2/2', report)
            self.assertIn('vendor/chat-4', report)
            self.assertNotIn('vendor/chat-0', report)
            self.assertNotIn('supersecret', report)
            await m.aiapi_command(None, owner)
            self.assertIn('60 seconds', owner.replies[-1][0])
            self.assertEqual(m._request_model.await_count, 3)

    async def test_probe_stops_on_quota_and_marks_remainder_not_tested(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._API_KEY = 'key'
            m._nvidia_catalog = AsyncMock(return_value=(('a/chat', 'b/chat'), True))
            async def fail(*a, **kw):
                exc = m.httpx.HTTPStatusError('secret')
                exc.response = types.SimpleNamespace(status_code=429)
                raise exc
            m._request_model = AsyncMock(side_effect=fail)
            msg = _FakeMessage(command=['/aiapi'], user_id=1, chat_type='private', chat_id=1)
            await m.aiapi_command(None, msg)
            self.assertEqual(m._request_model.await_count, 1)
            self.assertIn('HTTP 429', msg.replies[-1][0])
            self.assertIn('not tested', msg.replies[-1][0])
            self.assertNotIn('secret', msg.replies[-1][0])

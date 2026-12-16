"""NVIDIA model selection, bounded retries and safe provider diagnostics."""
import types
import unittest

from test_social_plugins import CHATBOT_PATH, _FakeHTTPClient, _FakeHTTPResponse, _FakeMessage, _plugin_environment


class NvidiaChatbotTests(unittest.IsolatedAsyncioTestCase):
    async def test_defaults_are_provider_scoped_and_explicit_model_wins(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (module, _):
            url = 'https://integrate.api.nvidia.com/v1/chat/completions'
            self.assertEqual(module._choose_model(url, ''), 'meta/llama-3.3-70b-instruct')
            self.assertEqual(module._choose_model(url, ' custom/model '), 'custom/model')
            self.assertEqual(module._choose_model('https://api.example/v1/chat/completions', ''), 'gpt-4o-mini')
            self.assertEqual(module._model_candidates('https://integrate.api.nvidia.com.attacker.example/v1', 'custom'), ('custom',))
            self.assertEqual(module._model_candidates('http://integrate.api.nvidia.com/v1', 'custom'), ('custom',))
            self.assertEqual(module._model_candidates('https://[invalid', 'custom'), ('custom',))

    async def test_retries_once_for_model_validation_errors_only(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (module, _):
            module._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            module._MODEL = 'meta/llama-3.1-8b-instruct'
            requests = []
            statuses = [404, 200]

            class Response(_FakeHTTPResponse):
                def __init__(self, code):
                    self.code = code
                def raise_for_status(self):
                    if self.code != 200:
                        exc = module.httpx.HTTPStatusError('provider text must stay private')
                        exc.response = types.SimpleNamespace(status_code=self.code)
                        raise exc

            class Stream:
                def __init__(self, code):
                    self.code = code
                async def __aenter__(self):
                    return Response(self.code)
                async def __aexit__(self, *_):
                    return None

            class Client(_FakeHTTPClient):
                def stream(self, method, url, **kwargs):
                    requests.append((method, url, dict(kwargs['json'])))
                    return Stream(statuses.pop(0))

            module._HTTP = Client()
            self.assertEqual(await module._reply_to_api('hello'), '<hello>')
            self.assertEqual([item[2]['model'] for item in requests], [
                'meta/llama-3.1-8b-instruct', 'meta/llama-3.3-70b-instruct'])
            self.assertEqual(requests[0][1], requests[1][1])
            for code in (401, 403, 429, 500):
                requests.clear()
                statuses[:] = [code]
                with self.assertRaises(module.httpx.HTTPStatusError):
                    await module._reply_to_api('hello')
                self.assertEqual(len(requests), 1, code)
            requests.clear()
            statuses[:] = [400, 422]
            with self.assertRaises(module.httpx.HTTPStatusError):
                await module._reply_to_api('hello')
            self.assertEqual(len(requests), 2)
            await module.shutdown()

    async def test_errors_are_actionable_and_do_not_echo_provider_response(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (module, _):
            for status, expected in ((401, 'credentials'), (403, 'access'), (429, 'quota'), (404, 'model'), (503, 'unavailable')):
                text = module._provider_error_message(status)
                self.assertIn(expected, text)
                self.assertNotIn('supersecret', text)
            module._reply_to_api = self._error(module)
            msg = _FakeMessage(command=['ask', 'hi'], user_id=4)
            await module._answer(msg, 'hi')
            self.assertIn('credentials', msg.replies[-1][0])
            self.assertNotIn('supersecret', msg.replies[-1][0])

    @staticmethod
    def _error(module):
        async def fail(_prompt):
            exc = module.httpx.HTTPStatusError('supersecret provider text')
            exc.response = types.SimpleNamespace(status_code=401)
            raise exc
        return fail

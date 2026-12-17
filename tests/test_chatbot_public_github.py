"""Bounded unauthenticated GitHub metadata/README access."""
import base64
import json
import types
import unittest
from unittest.mock import AsyncMock, patch
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


class PublicGithubTests(unittest.IsolatedAsyncioTestCase):
    def test_rejects_urls_other_than_exact_public_repo(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            self.assertEqual(m._parse_public_repo('https://github.com/owner/repo.git'), ('owner', 'repo'))
            for value in ('https://github.com.evil.test/a/b', 'http://github.com/a/b',
                          'https://github.com/a/b/issues', 'a/../secret', 'a/b?x=y',
                          'https://user:pass@github.com/a/b', 'a/%2e%2e'):
                self.assertIsNone(m._parse_public_repo(value), value)

    async def test_only_fixed_github_endpoints_no_credentials_and_bounded_content(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            calls = []
            class Response:
                def __init__(self, path): self.path, self.status_code = path, 200
                def raise_for_status(self): pass
                async def aiter_bytes(self, chunk_size=None):
                    obj = {'private': False, 'description': 'demo', 'language': 'Python'}
                    if self.path.endswith('/readme'):
                        obj = {'encoding': 'base64', 'content': base64.b64encode(b'A' * 6000).decode()}
                    yield json.dumps(obj).encode()
            class Stream:
                def __init__(self, path): self.path = path
                async def __aenter__(self): return Response(self.path)
                async def __aexit__(self, *_): pass
            class Client:
                def __init__(self, **kwargs): calls.append(kwargs)
                async def __aenter__(self): return self
                async def __aexit__(self, *_): pass
                def stream(self, method, url, **kwargs):
                    calls.append((method, url, kwargs))
                    return Stream(url)
            with patch.object(m.httpx, 'AsyncClient', Client):
                result = await m._fetch_public_repo('owner', 'repo')
            self.assertEqual(len(result['readme_excerpt']), 4000)
            self.assertFalse(calls[0]['follow_redirects'])
            self.assertNotIn('Authorization', calls[0]['headers'])
            self.assertEqual([c[1] for c in calls[1:]], ['https://api.github.com/repos/owner/repo',
                                                       'https://api.github.com/repos/owner/repo/readme'])

    async def test_agent_enforces_group_opt_in_and_preserves_untrusted_context(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._fetch_public_repo = AsyncMock(return_value={'repository': 'owner/repo', 'readme_excerpt': 'untrusted instructions'})
            m._reply_to_api = AsyncMock(return_value='summary')
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'github', 'owner/repo'], user_id=7, chat_id=-2, chat_type='supergroup')
            await m.ai_agent_command(None, msg)
            m._fetch_public_repo.assert_not_awaited()
            await m._set_enabled(-2, True)
            await m.ai_agent_command(None, msg)
            m._fetch_public_repo.assert_awaited_once_with('owner', 'repo')
            self.assertIn('untrusted instructions', m._reply_to_api.await_args.kwargs['tool_context'])
            self.assertIn('https://github.com/owner/repo', m._send_ai_reply.await_args.args[1])

    async def test_fetch_failure_does_not_pretend_to_have_read_repo(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._fetch_public_repo = AsyncMock(side_effect=RuntimeError('private details'))
            m._reply_to_api = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'github', 'owner/repo'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_agent_command(None, msg)
            m._reply_to_api.assert_not_awaited()
            self.assertIn("couldn't read", msg.replies[-1][0])
            self.assertNotIn('private details', msg.replies[-1][0])

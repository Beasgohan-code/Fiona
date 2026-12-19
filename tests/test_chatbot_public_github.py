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

    def test_natural_request_requires_clear_read_intent_and_exact_url(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            self.assertEqual(m._natural_github_repo('Please review this repo https://github.com/owner/repo'), ('owner', 'repo'))
            self.assertEqual(m._natural_github_repo('Inspect https://github.com/owner/repo file:src/main.py explain it'), ('owner', 'repo', 'src/main.py'))
            for text in ('do not inspect https://github.com/owner/repo',
                         'what is https://github.com/owner/repo',
                         'review https://github.com.evil.test/owner/repo',
                         'inspect https://github.com/owner/repo/issues',
                         'inspect https://github.com/owner/repo file:../secret'):
                self.assertIsNone(m._natural_github_repo(text), text)

    async def test_natural_public_repo_request_fetches_once_and_cites(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._fetch_public_repo = AsyncMock(return_value={'excerpt': 'example', 'file_path': 'src/main.py'})
            m._reply_to_api = AsyncMock(return_value='summary')
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['hello'], user_id=7, chat_id=7, chat_type='private')
            await m._answer(msg, 'Inspect https://github.com/owner/repo file:src/main.py', client=None)
            m._fetch_public_repo.assert_awaited_once_with('owner', 'repo', 'src/main.py')
            self.assertIn('example', m._reply_to_api.await_args.kwargs['tool_context'])
            self.assertIn('File: src/main.py', m._send_ai_reply.await_args.args[1])

    async def test_natural_plain_link_does_not_fetch(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._fetch_public_repo = AsyncMock()
            m._reply_to_api = AsyncMock(return_value='answer')
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['hi'], user_id=7, chat_id=7, chat_type='private')
            await m._answer(msg, 'Here is https://github.com/owner/repo')
            m._fetch_public_repo.assert_not_awaited()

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
            self.assertEqual(len(result['excerpt']), 4000)
            self.assertFalse(calls[0]['follow_redirects'])
            self.assertNotIn('Authorization', calls[0]['headers'])
            self.assertEqual([c[1] for c in calls[1:]], ['https://api.github.com/repos/owner/repo',
                                                       'https://api.github.com/repos/owner/repo/readme'])

    async def test_public_source_file_only_validated_fixed_url(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            calls = []
            class Response:
                def __init__(self, url): self.url, self.status_code = url, 200
                def raise_for_status(self): pass
                async def aiter_bytes(self, chunk_size=None):
                    value = {'private': False}
                    if '/contents/' in self.url:
                        value = {'type': 'file', 'encoding': 'base64',
                                 'content': base64.b64encode(b'print(42)\n').decode()}
                    yield json.dumps(value).encode()
            class Stream:
                def __init__(self, url): self.url = url
                async def __aenter__(self): return Response(self.url)
                async def __aexit__(self, *_): pass
            class Client:
                def __init__(self, **kw): pass
                async def __aenter__(self): return self
                async def __aexit__(self, *_): pass
                def stream(self, method, url, **kwargs):
                    calls.append(url)
                    return Stream(url)
            with patch.object(m.httpx, 'AsyncClient', Client):
                result = await m._fetch_public_repo('owner', 'repo', 'src/main.py')
            self.assertEqual(result['excerpt'], 'print(42)\n')
            self.assertEqual(result['file_path'], 'src/main.py')
            self.assertFalse(result['excerpt_truncated'])
            self.assertEqual(calls[-1], 'https://api.github.com/repos/owner/repo/contents/src/main.py')

    async def test_binary_directories_symlinks_and_missing_files_are_rejected(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            class Response:
                def __init__(self, url): self.url, self.status_code = url, 200
                def raise_for_status(self): pass
                async def aiter_bytes(self, chunk_size=None):
                    value = {'private': False} if '/contents/' not in self.url else current[0]
                    yield json.dumps(value).encode()
            class Stream:
                def __init__(self, url): self.url = url
                async def __aenter__(self): return Response(self.url)
                async def __aexit__(self, *_): pass
            class Client:
                def __init__(self, **kw): pass
                async def __aenter__(self): return self
                async def __aexit__(self, *_): pass
                def stream(self, method, url, **kw): return Stream(url)
            for entry in ([], {'type': 'symlink', 'target': 'elsewhere'},
                          {'type': 'file', 'target': 'elsewhere', 'encoding': 'base64', 'content': 'eA=='},
                          {'type': 'file', 'encoding': 'none'},
                          {'type': 'file', 'encoding': 'base64', 'content': base64.b64encode(b'a\x00b').decode()}):
                current = [entry]
                with patch.object(m.httpx, 'AsyncClient', Client), self.assertRaises(ValueError):
                    await m._fetch_public_repo('owner', 'repo', 'file.py')

    async def test_unsafe_paths_never_reach_github(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            for path in ('../secret', '/root/x.py', 'src/../x.py', 'src/%2e%2e/x',
                         'https://evil.test/a', 'src/a?ref=x', 'src/./a', 'src/a\\b'):
                self.assertFalse(m._valid_github_file_path(path), path)
                with self.assertRaises(ValueError):
                    await m._fetch_public_repo('owner', 'repo', path)
            self.assertTrue(m._valid_github_file_path('src/main.py'))

    async def test_agent_file_selector_is_explicit_and_failure_is_clear(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._fetch_public_repo = AsyncMock(return_value={'excerpt': 'print(1)', 'file_path': 'src/main.py'})
            m._reply_to_api = AsyncMock(return_value='It prints one.')
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'github', 'owner/repo', 'file:src/main.py', 'Explain'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_agent_command(None, msg)
            m._fetch_public_repo.assert_awaited_once_with('owner', 'repo', 'src/main.py')
            self.assertEqual(m._reply_to_api.await_args.args[0], 'Explain')
            self.assertIn('File: src/main.py', m._send_ai_reply.await_args.args[1])
            m._fetch_public_repo.reset_mock()
            msg.command = ['/agent', 'github', 'owner/repo', 'file:../private']
            await m.ai_agent_command(None, msg)
            m._fetch_public_repo.assert_not_awaited()
            self.assertIn('relative file path', msg.replies[-1][0])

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

    def test_conversational_explicit_review_does_not_match_negation_or_plain_link(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            self.assertEqual(m._natural_github_repo('Could you please check this repo https://github.com/A/B?'), ('A', 'B'))
            self.assertIsNone(m._natural_github_repo('Could you not check https://github.com/A/B'))
            self.assertIsNone(m._natural_github_repo('Can you open https://github.com/A/B'))

    async def test_repo_scope_is_explicit_and_memory_excludes_appended_link(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            msg = _FakeMessage(command=['/ask'], user_id=7, chat_id=7, chat_type='private')
            await m._memory_control(7, 'on')
            m._fetch_public_repo = AsyncMock(return_value={'excerpt': 'readme'})
            m._reply_to_api = AsyncMock(return_value='Summary')
            m._send_ai_reply = AsyncMock()
            await m._answer(msg, 'Can you check https://github.com/A/B')
            self.assertIn('README excerpt only', m._send_ai_reply.await_args.args[1])
            history = (await m._memory_snapshot(7))[1]
            self.assertEqual(history[-1]['content'], 'Summary')

    async def test_planner_honors_explicit_repository_and_does_not_search(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._fetch_public_repo = AsyncMock(return_value={'excerpt': 'README'})
            m._search_web = AsyncMock()
            m._reply_to_api = AsyncMock(return_value='Summary')
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'plan'], user_id=7, chat_id=7, chat_type='private')
            await m._answer(msg, 'Could you review https://github.com/owner/repo', plan=True)
            m._fetch_public_repo.assert_awaited_once_with('owner', 'repo')
            m._search_web.assert_not_awaited()
            self.assertEqual(m._reply_to_api.await_count, 1)
            self.assertIn('README excerpt only', m._send_ai_reply.await_args.args[1])

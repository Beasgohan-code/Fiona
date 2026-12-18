"""Read-only AI tools and explicitly enabled private conversation memory."""
import asyncio
import json
import types
import unittest
from unittest.mock import AsyncMock, patch

from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_memory_opt_in_is_private_bounded_and_revocation_safe(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            user = _FakeMessage(command=['/aimemory', 'on'], user_id=7, chat_id=7, chat_type='private')
            self.assertIsNone(await m._memory_snapshot(7))
            await m.ai_memory_command(None, user)
            version, history = await m._memory_snapshot(7)
            self.assertEqual(history, [])
            for n in range(5):
                await m._memory_append(7, version, f'q{n}', f'a{n}')
            version, history = await m._memory_snapshot(7)
            self.assertEqual(len(history), 6)
            self.assertEqual(history[0]['content'], 'q2')
            self.assertIsNone(await m._memory_snapshot(8))
            user.command = ['/aimemory', 'clear']
            await m.ai_memory_command(None, user)
            await m._memory_append(7, version, 'old question', 'old answer')
            new_version, history = await m._memory_snapshot(7)
            self.assertEqual(history, [])
            user.command = ['/aimemory', 'off']
            await m.ai_memory_command(None, user)
            await m._memory_append(7, new_version, 'old question', 'old answer')
            self.assertIsNone(await m._memory_snapshot(7))
            self.assertNotIn('turns', db['chatbot_memory'].documents[7])
            group = _FakeMessage(command=['/aimemory', 'on'], user_id=8, chat_id=-123, chat_type='supergroup')
            await m.ai_memory_command(None, group)
            self.assertNotIn(8, db['chatbot_memory'].documents)

    async def test_memory_expires_each_exchange_and_timer_actually_deletes_it(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            m._MEMORY_TTL_SECONDS = 0.20
            user = _FakeMessage(command=['/aimemory', 'on'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_memory_command(None, user)
            version, _ = await m._memory_snapshot(7)
            await m._memory_append(7, version, 'first', 'answer1')
            await asyncio.sleep(0.12)
            await m._memory_append(7, version, 'second', 'answer2')
            await asyncio.sleep(0.12)
            self.assertEqual([t['content'] for t in (await m._memory_snapshot(7))[1]], ['second', 'answer2'])
            await asyncio.sleep(0.12)
            self.assertNotIn(7, m._MEMORY_HISTORY)
            self.assertNotIn(7, m._MEMORY_TIMERS)
            self.assertEqual((await m._memory_snapshot(7))[1], [])
            self.assertNotIn('turns', db['chatbot_memory'].documents[7])

    async def test_legacy_persisted_text_is_removed_on_startup(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            db['chatbot_memory'].documents[7] = {'_id': 7, 'enabled': True, 'version': 3,
                                                  'turns': [{'role': 'user', 'content': 'old secret'}]}
            await m.startup()
            self.assertNotIn('turns', db['chatbot_memory'].documents[7])
            self.assertTrue(db['chatbot_memory'].documents[7]['enabled'])
            self.assertEqual(db['chatbot_memory'].documents[7]['version'], 3)
            self.assertEqual((await m._memory_snapshot(7))[1], [])
            await m.shutdown()

    async def test_startup_fails_closed_if_legacy_cleanup_fails(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            db['chatbot_memory'].update_many = AsyncMock(side_effect=RuntimeError('database unavailable'))
            with self.assertRaises(RuntimeError):
                await m.startup()

    async def test_memory_stays_isolated_and_is_cleared_by_shutdown(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            for uid in (7, 8):
                user = _FakeMessage(command=['/aimemory', 'on'], user_id=uid, chat_id=uid, chat_type='private')
                await m.ai_memory_command(None, user)
                version, _ = await m._memory_snapshot(uid)
                await m._memory_append(uid, version, f'private-{uid}', 'answer')
            db['chatbot_memory'].documents[7]['version'] += 1
            self.assertEqual((await m._memory_snapshot(7))[1], [])
            self.assertEqual((await m._memory_snapshot(8))[1][0]['content'], 'private-8')
            await m.shutdown()
            self.assertFalse(m._MEMORY_HISTORY)
            self.assertFalse(m._MEMORY_TIMERS)

    async def test_show_memory_is_private_escaped_and_bounded(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            user = _FakeMessage(command=['/aimemory', 'show'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_memory_command(None, user)
            self.assertIn('Memory is off', user.replies[-1][0])
            user.command = ['/aimemory', 'on']
            await m.ai_memory_command(None, user)
            version, _ = await m._memory_snapshot(7)
            await m._memory_append(7, version, '<b>secret & text</b>', '😀' * 800)
            user.command = ['/aimemory', 'show']
            user.replies.clear()
            await m.ai_memory_command(None, user)
            output = ''.join(text for text, _ in user.replies)
            self.assertIn('&lt;b&gt;secret &amp; text&lt;/b&gt;', output)
            self.assertNotIn('<b>secret', output)
            self.assertTrue(all(len(text.encode('utf-16-le')) // 2 < 3800 for text, _ in user.replies))
            other = _FakeMessage(command=['/aimemory', 'show'], user_id=8, chat_id=8, chat_type='private')
            await m.ai_memory_command(None, other)
            self.assertNotIn('secret', other.replies[-1][0])
            group = _FakeMessage(command=['/aimemory', 'show'], user_id=7, chat_id=-7, chat_type='supergroup')
            await m.ai_memory_command(None, group)
            self.assertEqual(group.replies, [])

    def test_agent_decision_only_accepts_single_safe_choice(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            for decision in ('WEB', ' web ', '`web`', '**FEATURES**', 'none.'):
                self.assertIsNotNone(m._agent_decision(decision))
            for decision in ('search WEB', 'WEB and FEATURES', 'WEB\nrun shell', '', 'RUN_SHELL'):
                self.assertIsNone(m._agent_decision(decision))

    async def test_private_answer_uses_memory_but_group_does_not(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            user = _FakeMessage(command=['/aimemory', 'on'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_memory_command(None, user)
            m._reply_to_api = AsyncMock(return_value='answer')
            m._send_ai_reply = AsyncMock()
            await m._answer(user, 'first')
            m._COOLDOWNS.clear()
            await m._answer(user, 'second')
            self.assertEqual(m._reply_to_api.await_args.kwargs['history'], [
                {'role': 'user', 'content': 'first'}, {'role': 'assistant', 'content': 'answer'}])
            m._COOLDOWNS.clear()
            group = _FakeMessage(command=['/ask', 'group'], user_id=7, chat_id=-123, chat_type='supergroup')
            await m._answer(group, 'group')
            self.assertNotIn('history', m._reply_to_api.await_args.kwargs)
            self.assertNotIn('turns', db['chatbot_memory'].documents[7])
            self.assertEqual(len((await m._memory_snapshot(7))[1]), 4)

    async def test_agent_research_explicit_group_opt_in_and_source_handling(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEARCH_API_KEY = 'search-key'
            m._search_web = AsyncMock(return_value=[{'title': 'Source', 'url': 'https://example.com/a', 'snippet': 'data'}])
            m._reply_to_api = AsyncMock(return_value='Result')
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'research', 'example'], user_id=7, chat_id=-100, chat_type='supergroup')
            await m.ai_agent_command(None, msg)
            m._search_web.assert_not_awaited()
            await m._set_enabled(-100, True)
            await m.ai_agent_command(None, msg)
            m._search_web.assert_awaited_once_with('example')
            self.assertIn('https://example.com/a', m._reply_to_api.await_args.kwargs['tool_context'])
            self.assertIn('https://example.com/a', m._send_ai_reply.await_args.args[1])

    async def test_search_fixed_endpoint_bounded_and_separate_credentials(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEARCH_API_KEY = 'search-secret'
            calls = []
            class Response:
                def raise_for_status(self): pass
                async def aiter_bytes(self, chunk_size=None):
                    yield json.dumps({'results': [
                        {'url': 'https://example.org/page', 'title': 'Title', 'content': 'text'},
                        {'url': 'https://example.org/page', 'title': 'Duplicate', 'content': 'again'},
                        {'url': 'https://x:secret@example.org/', 'title': 'invalid'},
                        {'url': 'javascript:bad', 'title': 'invalid'}]}).encode()
            class Stream:
                async def __aenter__(self): return Response()
                async def __aexit__(self, *_): pass
            class Client:
                def __init__(self, **kw): calls.append(kw)
                async def __aenter__(self): return self
                async def __aexit__(self, *_): pass
                def stream(self, method, url, **kw):
                    calls.append((method, url, kw))
                    return Stream()
            with patch.object(m.httpx, 'AsyncClient', Client):
                rows = await m._search_web('question')
            self.assertEqual(len(rows), 1)
            self.assertEqual(calls[0]['headers']['Authorization'], 'Bearer search-secret')
            self.assertFalse(calls[0]['follow_redirects'])
            self.assertEqual(calls[1][1], 'https://api.tavily.com/search')
            self.assertEqual(calls[1][2]['json']['query'], 'question')

    async def test_agent_plan_uses_only_allowlisted_read_only_tool(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEARCH_API_KEY = 'key'
            m._reply_to_api = AsyncMock(side_effect=['FEATURES', 'Available features'])
            m._loaded_feature_names = lambda: ['chatbot', 'wordseek']
            m._search_web = AsyncMock()
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'plan', 'what features?'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_agent_command(None, msg)
            self.assertEqual(m._reply_to_api.await_count, 2)
            self.assertIn('chatbot, wordseek', m._reply_to_api.await_args.kwargs['tool_context'])
            m._search_web.assert_not_awaited()
            m._COOLDOWNS.clear()
            m._reply_to_api = AsyncMock(return_value='RUN_SHELL rm files')
            await m.ai_agent_command(None, msg)
            m._search_web.assert_not_awaited()
            self.assertEqual(m._reply_to_api.await_count, 1)
            self.assertIn("couldn't choose a tool", msg.replies[-1][0])

    async def test_agent_plan_web_search_sends_only_the_original_task(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEARCH_API_KEY = 'key'
            m._reply_to_api = AsyncMock(side_effect=['WEB', 'Result'])
            m._search_web = AsyncMock(return_value=[{'title': 'Example', 'url': 'https://example.com', 'snippet': 'data'}])
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'plan', 'latest', 'news'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_agent_command(None, msg)
            m._search_web.assert_awaited_once_with('latest news')
            self.assertIn('https://example.com', m._send_ai_reply.await_args.args[1])

    async def test_natural_web_search_is_explicit_bounded_and_cited(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEARCH_API_KEY = 'key'
            m._search_web = AsyncMock(return_value=[{'title': 'Example', 'url': 'https://example.com', 'snippet': 'data'}])
            m._reply_to_api = AsyncMock(return_value='Result')
            m._send_ai_reply = AsyncMock()
            msg = _FakeMessage(command=['hi'], user_id=7, chat_id=7, chat_type='private')
            await m._answer(msg, 'Please search the web for Python tutorials')
            m._search_web.assert_awaited_once_with('Python tutorials')
            self.assertIn('https://example.com', m._send_ai_reply.await_args.args[1])
            self.assertIn('data', m._reply_to_api.await_args.kwargs['tool_context'])

    async def test_natural_web_search_requires_explicit_request(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            for prompt in ('do not search the web for secrets', 'tell me about the web', 'search for secrets', 'search the web for '):
                self.assertIsNone(m._natural_web_query(prompt), prompt)
            self.assertEqual(m._natural_web_query('look up the internet about examples'), 'examples')
            m._SEARCH_API_KEY = ''
            m._reply_to_api = AsyncMock()
            msg = _FakeMessage(command=['hi'], user_id=7, chat_id=7, chat_type='private')
            await m._answer(msg, 'search the web for example')
            self.assertIn('TAVILY_API_KEY', msg.replies[-1][0])
            m._reply_to_api.assert_not_awaited()

    async def test_search_global_cooldown_avoids_repeat_cost(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEARCH_API_KEY = 'key'
            m._search_web = AsyncMock(return_value=[{'title': 'Example', 'url': 'https://example.com', 'snippet': 'data'}])
            m._reply_to_api = AsyncMock(return_value='Result')
            m._send_ai_reply = AsyncMock()
            first = _FakeMessage(command=['/agent', 'research', 'one'], user_id=7, chat_id=7, chat_type='private')
            second = _FakeMessage(command=['/agent', 'research', 'two'], user_id=8, chat_id=8, chat_type='private')
            await m.ai_agent_command(None, first)
            await m.ai_agent_command(None, second)
            m._search_web.assert_awaited_once()
            self.assertIn('cooling down', second.replies[-1][0])

    async def test_agent_status_shows_configuration_not_credentials(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._API_KEY = 'ai-secret'
            m._SEARCH_API_KEY = 'search-secret'
            msg = _FakeMessage(command=['/agent', 'status'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_agent_command(None, msg)
            text = msg.replies[-1][0]
            self.assertIn('AI provider:', text)
            self.assertIn('Web search:', text)
            self.assertIn('does not guarantee', text)
            self.assertNotIn('ai-secret', text)
            self.assertNotIn('search-secret', text)

    async def test_full_answer_queue_rejects_without_thinking_or_cooldown(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._BUSY.update((n, n) for n in range(m._MAX_PENDING_ANSWERS))
            m._reply_to_api = AsyncMock()
            msg = _FakeMessage(command=['/ask', 'hi'], user_id=777, chat_id=777, chat_type='private')
            await m._answer(msg, 'hello')
            m._reply_to_api.assert_not_awaited()
            self.assertIn('not sent', msg.replies[-1][0])
            self.assertNotIn((777, 777), m._COOLDOWNS)
            self.assertNotIn((777, 777), m._BUSY)

    async def test_queue_timeout_and_cancellation_release_slots(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEMAPHORE = asyncio.Semaphore(0)
            m._QUEUE_WAIT_SECONDS = 0.01
            m._request_model = AsyncMock()
            with self.assertRaises(m._ProviderBusy):
                await m._reply_to_api('hello')
            m._request_model.assert_not_awaited()
            m._SEMAPHORE = asyncio.Semaphore(1)
            started = asyncio.Event()
            async def block(*args, **kwargs):
                started.set()
                await asyncio.Event().wait()
            m._request_model = AsyncMock(side_effect=block)
            task = asyncio.create_task(m._reply_to_api('hello'))
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(m._SEMAPHORE._value, 1)

    async def test_queue_timeout_has_honest_message(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEMAPHORE = asyncio.Semaphore(0)
            m._QUEUE_WAIT_SECONDS = 0.01
            msg = _FakeMessage(command=['/ask', 'hi'], user_id=777, chat_id=777, chat_type='private')
            await m._answer(msg, 'hello')
            self.assertIn('queue is busy', msg.replies[-1][0])
            self.assertNotIn((777, 777), m._BUSY)
            self.assertFalse(m._ACTIVE_REQUESTS)

    async def test_search_missing_key_does_not_make_request(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._SEARCH_API_KEY = ''
            m._answer = AsyncMock()
            msg = _FakeMessage(command=['/agent', 'research', 'hi'], user_id=7, chat_id=7, chat_type='private')
            await m.ai_agent_command(None, msg)
            m._answer.assert_not_awaited()
            self.assertIn('TAVILY_API_KEY', msg.replies[-1][0])

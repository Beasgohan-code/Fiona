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
                {'id': 'moonshotai/kimi-k2.5'},
                {'id': 'company/encoder', 'model_type': 'embedding'},
                {'id': 'company/chat-guard'}, {'id': '<img src=x>', 'model_type': 'chat'},
                {'id': 'company/unknown'}, {'id': 'company/future', 'model_type': 'chat'},
            ]}
            self.assertEqual(m._catalog_chat_models(entries), (
                'deepseek-ai/deepseek-v4-flash', 'meta/llama-3.3-70b-instruct', 'company/future', 'moonshotai/kimi-k2.5'))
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
            candidates, live = await m._nvidia_catalog()
            self.assertTrue(live)
            self.assertEqual(candidates[:3], ('deepseek-ai/deepseek-v4-flash', 'moonshotai/kimi-k2-instruct', 'vendor/model-chat'))
            self.assertEqual(m._catalog_listed, frozenset({'vendor/model-chat'}))
            self.assertEqual(await m._nvidia_catalog(), (candidates, True))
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

    async def test_aiapi_owner_browser_navigation_and_persistent_selection(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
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
            self.assertEqual(m._request_model.await_count, 1)
            report, kwargs = owner.edits[-1]
            self.assertIn('Model 2/7', report)
            self.assertIn('<table>', report)
            self.assertIn('vendor/chat-1', report)
            self.assertIn('Responded', report)
            self.assertNotIn('vendor/chat-0', report)
            self.assertNotIn('supersecret', report)
            rows = kwargs['reply_markup'].inline_keyboard
            def button_with(action):
                return next(b for row in rows for b in row if f':{action}:' in b.callback_data)
            async def click(button, user_id=1):
                q = types.SimpleNamespace(message=owner, from_user=types.SimpleNamespace(id=user_id),
                                          data=button.callback_data, answer=AsyncMock())
                await m.aiapi_callback(None, q)
                return q
            q = await click(button_with('select'), user_id=2)
            self.assertTrue(q.answer.await_args.kwargs['show_alert'])
            self.assertEqual(db['chatbot_settings'].documents.get(m._SELECTION_KEY), None)
            q = await click(button_with('select'))
            self.assertEqual(db['chatbot_settings'].documents[m._SELECTION_KEY]['model'], 'vendor/chat-1')
            self.assertEqual(m._selected_model, 'vendor/chat-1')
            self.assertEqual(m._request_model.await_count, 1)
            m._selection_loaded = False
            m._selected_model = None
            self.assertEqual(await m._load_selected_model(), 'vendor/chat-1')
            await click(button_with('next'))
            self.assertIn('Model 3/7', owner.edits[-1][0])
            stale = await click(button_with('select'))
            self.assertTrue(stale.answer.await_args.kwargs['show_alert'])
            self.assertEqual(m._selected_model, 'vendor/chat-1')
            self.assertIn('Not tested', owner.edits[-1][0])
            # Probe cooldown does not prevent browsing or selecting.
            self.assertEqual(m._request_model.await_count, 1)
            new_rows = owner.edits[-1][1]['reply_markup'].inline_keyboard
            auto = next(b for row in new_rows for b in row if ':auto:' in b.callback_data)
            await click(auto)
            self.assertIsNone(db['chatbot_settings'].documents[m._SELECTION_KEY]['model'])

    async def test_probe_reports_quota_without_exposing_provider_text(self):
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
            self.assertIn('HTTP 429', msg.edits[-1][0])
            self.assertNotIn('secret', msg.edits[-1][0])

    async def test_selection_failure_never_claims_success_or_changes_default(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._API_KEY = 'key'
            m._nvidia_catalog = AsyncMock(return_value=(('a/chat',), True))
            m._request_model = AsyncMock(return_value='OK')
            msg = _FakeMessage(command=['/aiapi'], user_id=1, chat_type='private', chat_id=1)
            await m.aiapi_command(None, msg)
            rows = msg.edits[-1][1]['reply_markup'].inline_keyboard
            select = next(b for row in rows for b in row if ':select:' in b.callback_data)
            db['chatbot_settings'].update_one = AsyncMock(side_effect=RuntimeError('private'))
            q = types.SimpleNamespace(message=msg, from_user=types.SimpleNamespace(id=1),
                                      data=select.callback_data, answer=AsyncMock())
            await m.aiapi_callback(None, q)
            self.assertIsNone(m._selected_model)
            self.assertTrue(q.answer.await_args.kwargs['show_alert'])
            self.assertNotIn('private', q.answer.await_args.args[0])

    async def test_selected_model_is_tried_before_last_good_and_other_models(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._nvidia_catalog = AsyncMock(return_value=(('a/chat', 'b/chat'), True))
            await m._save_selected_model('chosen/chat')
            m._last_good_model = 'b/chat'
            m._request_model = AsyncMock(return_value='Done')
            self.assertEqual(await m._reply_to_api('hi'), 'Done')
            self.assertEqual(m._request_model.await_args.args[0], 'chosen/chat')
            self.assertEqual(db['chatbot_settings'].documents[m._SELECTION_KEY]['model'], 'chosen/chat')

    async def test_full_catalog_keeps_curated_candidates_and_automatic_prefers_listed(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            listed = tuple(f'vendor/model-{i}-chat' for i in range(200))
            merged = m._merge_nvidia_candidates(listed)
            self.assertEqual(len(merged), 200)
            self.assertTrue(set(m._NVIDIA_MODELS).issubset(merged))
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._catalog_listed = frozenset(listed)
            m._nvidia_catalog = AsyncMock(return_value=(merged, True))
            m._request_model = AsyncMock(return_value='OK')
            await m._reply_to_api('hello')
            self.assertEqual(m._request_model.await_args.args[0], listed[0])
            await m._save_selected_model(m._NVIDIA_MODELS[0])
            await m._reply_to_api('hello')
            self.assertEqual(m._request_model.await_args.args[0], m._NVIDIA_MODELS[0])

    async def test_probe_timeout_includes_waiting_for_capacity(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._API_KEY = 'key'
            m._nvidia_catalog = AsyncMock(return_value=(('a/chat',), True))
            m._request_model = AsyncMock(return_value='OK')
            m._SEMAPHORE = asyncio.Semaphore(0)
            m._PROBE_TIMEOUT = 0.01
            msg = _FakeMessage(command=['/aiapi'], user_id=1, chat_type='private', chat_id=1)
            await asyncio.wait_for(m.aiapi_command(None, msg), 1)
            self.assertIn('Timed out', msg.edits[-1][0])
            m._request_model.assert_not_awaited()
            self.assertFalse(m._probe_busy)

    async def test_concurrent_navigation_cannot_select_wrong_model(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            m._API_URL = 'https://integrate.api.nvidia.com/v1/chat/completions'
            m._API_KEY = 'key'
            m._nvidia_catalog = AsyncMock(return_value=(('a/chat', 'b/chat', 'c/chat'), True))
            m._request_model = AsyncMock(return_value='OK')
            msg = _FakeMessage(command=['/aiapi'], user_id=1, chat_type='private', chat_id=1)
            await m.aiapi_command(None, msg)
            rows = msg.edits[-1][1]['reply_markup'].inline_keyboard
            next_button = next(b for row in rows for b in row if ':next:' in b.callback_data)
            entered, release = asyncio.Event(), asyncio.Event()
            async def slow_answer(*args, **kwargs):
                entered.set()
                await release.wait()
            nav = types.SimpleNamespace(message=msg, from_user=types.SimpleNamespace(id=1),
                                        data=next_button.callback_data, answer=AsyncMock(side_effect=slow_answer))
            task = asyncio.create_task(m.aiapi_callback(None, nav))
            await asyncio.wait_for(entered.wait(), 1)
            session = next(iter(m._API_SESSIONS.values()))
            token = next(iter(m._API_SESSIONS))
            select = types.SimpleNamespace(message=msg, from_user=types.SimpleNamespace(id=1),
                                           data=f'aiapi:{token}:select:1', answer=AsyncMock())
            await m.aiapi_callback(None, select)
            self.assertNotIn(m._SELECTION_KEY, db['chatbot_settings'].documents)
            self.assertIn('updating', select.answer.await_args.args[0])
            release.set()
            await task
            self.assertFalse(session['busy'])

    async def test_long_answers_use_rich_panel_with_escaped_untrusted_text(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            answer = '<b>untrusted</b> & 😀\n' + ('long reply ' * 60)
            m._reply_to_api = AsyncMock(return_value=answer)
            m.reply_panel = AsyncMock()
            msg = _FakeMessage(command=['/ask', 'hi'], user_id=4, chat_type='private', chat_id=4)
            await m._answer(msg, 'hi')
            m.reply_panel.assert_awaited_once()
            self.assertIs(m.reply_panel.await_args.args[0], msg)
            content = m.reply_panel.await_args.args[1]
            self.assertIn('Nyxa · AI reply', content)
            self.assertIn('&lt;b&gt;untrusted&lt;/b&gt; &amp; 😀', content)
            self.assertNotIn('<b>untrusted</b>', content)
            self.assertEqual(msg.replies, [])

    async def test_multiline_answers_use_rich_panel_but_short_answers_do_not(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._reply_to_api = AsyncMock(return_value='one\ntwo\nthree\nfour\nfive')
            m.reply_panel = AsyncMock()
            msg = _FakeMessage(command=['/ask', 'hi'], user_id=4, chat_type='supergroup')
            await m._answer(msg, 'hi')
            self.assertIn('one\ntwo\nthree\nfour\nfive', m.reply_panel.await_args.args[1])
            m._COOLDOWNS.clear()
            m.reply_panel.reset_mock()
            m._reply_to_api.return_value = 'Short <answer>'
            await m._answer(msg, 'hi')
            m.reply_panel.assert_not_awaited()
            self.assertEqual(msg.replies[-1][0], 'Short &lt;answer&gt;')

    async def test_private_thinking_draft_and_cooldown_are_honest(self):
        import sys
        from unittest.mock import patch
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            enums = types.ModuleType('pyrogram.enums')
            enums.ParseMode = types.SimpleNamespace(HTML='html')
            enums.ChatAction = types.SimpleNamespace(TYPING='typing')
            called = asyncio.Event()
            release = asyncio.Event()
            async def draft(**kwargs):
                called.set()
            client = types.SimpleNamespace(send_rich_message_draft=AsyncMock(side_effect=draft), send_chat_action=AsyncMock())
            async def generate(_):
                await release.wait()
                return 'Done'
            m._reply_to_api = generate
            msg = _FakeMessage(command=['/ask', 'hi'], user_id=4, chat_type='private', chat_id=4)
            with patch.dict(sys.modules, {'pyrogram.enums': enums}):
                task = asyncio.create_task(m._answer(msg, 'hi', client=client))
                await asyncio.wait_for(called.wait(), 1)
                params = client.send_rich_message_draft.await_args.kwargs
                self.assertEqual(params['rich_text'], '<tg-thinking>Thinking 💭</tg-thinking>')
                self.assertFalse(params['can_stop'])
                busy = _FakeMessage(command=['/ask', 'next'], user_id=4, chat_type='private', chat_id=4)
                await m._answer(busy, 'next', client=client)
                self.assertIn('still working', busy.replies[-1][0])
                release.set()
                await task
                self.assertEqual(msg.replies[-1][0], 'Done')
                await m._answer(busy, 'next', client=client)
                self.assertIn('try again shortly', busy.replies[-1][0])
                self.assertNotIn('still working', busy.replies[-1][0])

    async def test_group_thinking_uses_typing_not_draft_and_cancelled(self):
        import sys
        from unittest.mock import patch
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            enums = types.ModuleType('pyrogram.enums')
            enums.ParseMode = types.SimpleNamespace(HTML='html')
            enums.ChatAction = types.SimpleNamespace(TYPING='typing')
            event = asyncio.Event()
            async def typing(*args):
                event.set()
            client = types.SimpleNamespace(send_rich_message_draft=AsyncMock(), send_chat_action=AsyncMock(side_effect=typing))
            msg = _FakeMessage(command=['/ask', 'hi'], user_id=4, chat_type='supergroup')
            with patch.dict(sys.modules, {'pyrogram.enums': enums}):
                task = asyncio.create_task(m._thinking_indicator(client, msg))
                await asyncio.wait_for(event.wait(), 1)
                client.send_rich_message_draft.assert_not_awaited()
                client.send_chat_action.assert_awaited_once()
                await m._stop_indicator(task)
                self.assertTrue(task.cancelled())

    async def test_rejected_private_draft_falls_back_to_typing(self):
        import sys
        from unittest.mock import patch
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            enums = types.ModuleType('pyrogram.enums')
            enums.ParseMode = types.SimpleNamespace(HTML='html')
            enums.ChatAction = types.SimpleNamespace(TYPING='typing')
            called = asyncio.Event()
            async def typing(*args):
                called.set()
            client = types.SimpleNamespace(
                send_rich_message_draft=AsyncMock(side_effect=RuntimeError('not supported')),
                send_chat_action=AsyncMock(side_effect=typing),
            )
            msg = _FakeMessage(command=['/ask', 'hi'], user_id=4, chat_type='private', chat_id=4)
            with patch.dict(sys.modules, {'pyrogram.enums': enums}):
                task = asyncio.create_task(m._thinking_indicator(client, msg))
                await asyncio.wait_for(called.wait(), 1)
                client.send_rich_message_draft.assert_awaited_once()
                client.send_chat_action.assert_awaited_once()
                await m._stop_indicator(task)
                self.assertTrue(task.cancelled())

"""AI file output is explicit, bounded, and never written or executed on the host."""
import types
import unittest
from unittest.mock import AsyncMock
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


class AIFileDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_file_request_sends_in_memory_document(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(send_document=AsyncMock())
            msg = _FakeMessage(command=['/ask'], user_id=7, chat_id=7, chat_type='private')
            await m._send_requested_file(msg, 'Create hello.py please', 'Sure:\n```python\nprint("hello")\n```', client)
            kwargs = client.send_document.await_args.kwargs
            self.assertEqual(kwargs['document'].name, 'hello.py')
            self.assertEqual(kwargs['document'].getvalue(), b'print("hello")\n')
            self.assertEqual(kwargs['reply_to_message_id'], msg.id)

    async def test_ambiguous_or_unsafe_requests_do_not_send(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(send_document=AsyncMock())
            msg = _FakeMessage(command=['/ask'], user_id=7, chat_id=7, chat_type='private')
            for prompt, answer in [
                ('explain hello.py', '```py\nx\n```'),
                ('create ../../hello.py', '```py\nx\n```'),
                ('create hello.py', '```py\nx\n```\n```py\ny\n```'),
                ('create hello.py', '```py\nx\n```…'),
                ('create hi.exe', '```\nx\n```'),
            ]:
                await m._send_requested_file(msg, prompt, answer, client)
            client.send_document.assert_not_awaited()

    async def test_delivery_failure_does_not_hide_answer(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(send_document=AsyncMock(side_effect=RuntimeError('private error')))
            msg = _FakeMessage(command=['/ask'], user_id=7, chat_id=7, chat_type='private')
            await m._send_requested_file(msg, 'write hello.py', '```py\nx\n```', client)
            self.assertIn("couldn't send", msg.replies[-1][0])
            self.assertNotIn('private error', msg.replies[-1][0])

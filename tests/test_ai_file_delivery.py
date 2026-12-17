"""AI file output is explicit, bounded, and never written or executed on the host."""
import io
import json
import types
import zipfile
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

    async def test_zip_created_in_memory_for_explicit_named_request(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(send_document=AsyncMock())
            msg = _FakeMessage(command=['/ask'], user_id=7, chat_id=7, chat_type='private')
            payload = {"files": [{"path": "src/main.py", "content": "print('hello')\n"},
                                  {"path": "README.md", "content": "# Hello\n"}]}
            answer = '```json\n' + json.dumps(payload) + '\n```'
            await m._send_requested_file(msg, 'Create project.zip with Python code', answer, client)
            doc = client.send_document.await_args.kwargs['document']
            self.assertEqual(doc.name, 'project.zip')
            with zipfile.ZipFile(io.BytesIO(doc.getvalue())) as archive:
                self.assertEqual(archive.namelist(), ['src/main.py', 'README.md'])
                self.assertEqual(archive.read('src/main.py'), b"print('hello')\n")

    async def test_archive_rejects_paths_and_unsafe_or_oversized_contents(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            for path in ('../secret.py', '/absolute.py', 'dir/../../x.py', 'C:/x.py',
                         'dir\\file.py', 'CON.txt', 'x.exe', '.hidden.py', 'x.py.'):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    m._archive_content(json.dumps({'files': [{'path': path, 'content': 'x'}]}))
            for files in ([], [{'path': f'{n}.txt', 'content': 'x'} for n in range(11)],
                          [{'path': 'A.txt', 'content': 'x'}, {'path': 'a.txt', 'content': 'y'}],
                          [{'path': 'x.txt', 'content': 'x' * 32769}]):
                with self.assertRaises(ValueError):
                    m._archive_content(json.dumps({'files': files}))

    async def test_bad_archive_explains_no_file_was_created(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(send_document=AsyncMock())
            msg = _FakeMessage(command=['/ask'], user_id=7, chat_id=7, chat_type='private')
            await m._send_requested_file(msg, 'create broken.zip', '```json\n{"files": [\n```', client)
            client.send_document.assert_not_awaited()
            self.assertIn("couldn't safely create", msg.replies[-1][0])

    async def test_delivery_failure_does_not_hide_answer(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(send_document=AsyncMock(side_effect=RuntimeError('private error')))
            msg = _FakeMessage(command=['/ask'], user_id=7, chat_id=7, chat_type='private')
            await m._send_requested_file(msg, 'write hello.py', '```py\nx\n```', client)
            self.assertIn("couldn't send", msg.replies[-1][0])
            self.assertNotIn('private error', msg.replies[-1][0])

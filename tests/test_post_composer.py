import types
import unittest
from unittest.mock import AsyncMock, patch

from fiona_shared.post_composer import parse_buttons
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


class ButtonValidationTests(unittest.TestCase):
    def test_layout_and_types(self):
        rows = parse_buttons('1 | Join | url | https://t.me/example | blue\n1 | Code | copy | hello | red\n3 | Site | url | https://example.com | default')
        self.assertEqual([len(row) for row in rows], [2, 1])
        self.assertEqual(rows[0][1], ('Code', 'copy', 'hello', 'red'))
        self.assertEqual(parse_buttons('none'), [])

    def test_bad_buttons_rejected(self):
        for text in ('1 | x | url | javascript:alert(1) | red',
                     '1 | x | url | https://user:pass@example.com | blue',
                     '1 | x | copy |  | red', '1 | x | url | https://x.test | pink',
                     '1 | x | callback | payload | blue', '9 | x | copy | hi | blue',
                     '\n'.join(['1 | x | copy | hi | blue'] * 5)):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_buttons(text)


class WizardTests(unittest.IsolatedAsyncioTestCase):
    def make_session(self, m):
        token = 'abcdef123456'
        s = dict(user=7, chat=7, text='A post', entities=None, photo=None, buttons=[],
                 target=(-100123, 'channel', 'Test'), step=None, busy=False,
                 confirm='112233445566', confirm_message=99)
        m._POSTS[token] = s
        return token, s

    def query(self, data, actor=7, msgid=99):
        msg = _FakeMessage(command=[], user_id=7, chat_id=7, chat_type='private')
        msg.id = msgid
        return types.SimpleNamespace(data=data, from_user=types.SimpleNamespace(id=actor),
                                     message=msg, answer=AsyncMock())

    async def test_confirm_rechecks_and_sends_once(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            token, s = self.make_session(m)
            member = types.SimpleNamespace(status='administrator', privileges=types.SimpleNamespace(can_post_messages=True))
            client = types.SimpleNamespace(get_chat_member=AsyncMock(return_value=member))
            m._deliver_post = AsyncMock()
            q = self.query(f'postconfirm:{token}:112233445566')
            await m.post_confirm(client, q)
            self.assertEqual(client.get_chat_member.await_count, 2)
            m._deliver_post.assert_awaited_once_with(client, -100123, s)
            await m.post_confirm(client, q)
            m._deliver_post.assert_awaited_once()
            self.assertTrue(q.answer.await_args.kwargs.get('show_alert'))

    async def test_denied_recheck_and_stale_or_other_user(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            token, s = self.make_session(m)
            client = types.SimpleNamespace(get_chat_member=AsyncMock(return_value=types.SimpleNamespace(status='member')))
            m._deliver_post = AsyncMock()
            await m.post_confirm(client, self.query(f'postconfirm:{token}:112233445566', actor=8))
            client.get_chat_member.assert_not_awaited()
            await m.post_confirm(client, self.query(f'postconfirm:{token}:badbadbadbad'))
            client.get_chat_member.assert_not_awaited()
            await m.post_confirm(client, self.query(f'postconfirm:{token}:112233445566'))
            m._deliver_post.assert_not_awaited()
            self.assertIsNone(s['confirm'])

    async def test_reply_is_bound_to_owner_and_prompt(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            _, s = self.make_session(m)
            s.update(step='text', prompt=500)
            msg = _FakeMessage(command=['hello'], user_id=7, chat_id=7, chat_type='private', reply_id=500)
            self.assertTrue(await m._post_input_filter(None, None, msg))
            self.assertFalse(await m._is_private_chat_text(None, None, msg))
            msg.from_user.id = 8
            self.assertFalse(await m._post_input_filter(None, None, msg))
            msg.from_user.id = 7
            msg.text = '/help'
            self.assertFalse(await m._post_input_filter(None, None, msg))

    async def test_text_only_allows_4000_and_preserves_entities(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            _, session = self.make_session(m)
            session.update(step='text', prompt=500, photo=None)
            msg = _FakeMessage(command=['unused'], user_id=7, chat_id=7, chat_type='private', reply_id=500)
            msg.text = 'a' * 3998 + '😀'
            msg.entities = [object()]
            await m.post_input(types.SimpleNamespace(), msg)
            self.assertEqual(session['text'], msg.text)
            self.assertEqual(session['entities'], msg.entities)
            self.assertIsNone(session['step'])

    async def test_photo_cannot_be_added_to_overlong_text(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            _, session = self.make_session(m)
            session.update(step='image', prompt=500, text='😀' * 513, photo=None)
            msg = _FakeMessage(command=[], user_id=7, chat_id=7, chat_type='private', reply_id=500)
            msg.photo = types.SimpleNamespace(file_id='photo')
            m._post_prompt = AsyncMock()
            await m.post_input(types.SimpleNamespace(), msg)
            self.assertIsNone(session['photo'])
            self.assertIn('1,024', msg.replies[-1][0])
            m._post_prompt.assert_awaited_once()

    async def test_status_escapes_names_and_back_invalidates_prompt(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            token, session = self.make_session(m)
            session.update(step='buttons', prompt=500, target=(-100123, 'channel', '<evil>'),
                           buttons=[[('<label>', 'url', 'https://x.test', 'red')]])
            q = self.query(f'post:{token}:status')
            await m.post_callback(types.SimpleNamespace(), q)
            self.assertIn('&lt;evil&gt;', q.message.replies[-1][0])
            self.assertIn('&lt;label&gt;', q.message.replies[-1][0])
            self.assertEqual(session['prompt'], 500)
            q = self.query(f'post:{token}:back')
            await m.post_callback(types.SimpleNamespace(), q)
            self.assertIsNone(session['prompt'])
            self.assertIsNone(session['step'])
            self.assertIsNone(session['confirm'])
            self.assertEqual(session['text'], 'A post')

    async def test_private_force_reply_is_not_selective(self):
        import sys
        from unittest.mock import patch
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            token, session = self.make_session(m)
            msg = _FakeMessage(command=[], user_id=7, chat_id=7, chat_type='private')
            types_mod = sys.modules['pyrogram.types']
            with patch.object(types_mod, 'ForceReply', lambda **kw: kw, create=True):
                await m._post_prompt(msg, token, session, 'text')
            self.assertEqual(msg.replies[-1][1]['reply_markup'], {'selective': False})
            self.assertEqual(session['prompt'], msg.id)

    async def test_ai_writes_only_after_explicit_brief(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            token, s = self.make_session(m)
            s.update(step='ai', prompt=500, text='private old draft')
            m._reply_to_api = AsyncMock(return_value='New post')
            msg = _FakeMessage(command=['new topic'], user_id=7, chat_id=7, chat_type='private', reply_id=500)
            await m.post_input(types.SimpleNamespace(), msg)
            self.assertEqual(s['text'], 'New post')
            prompt = m._reply_to_api.await_args.args[0]
            self.assertIn('new topic', prompt)
            self.assertNotIn('private old draft', prompt)
            self.assertIsNone(s['confirm'])
            self.assertFalse(s['busy'])

    async def test_preview_does_not_publish_and_keeps_draft(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            token, s = self.make_session(m)
            client = types.SimpleNamespace()
            m._deliver_post = AsyncMock()
            await m.post_callback(client, self.query(f'post:{token}:preview'))
            m._deliver_post.assert_awaited_once_with(client, 7, s)
            self.assertIn(token, m._POSTS)
            self.assertFalse(s['busy'])

    async def test_channel_rejects_requester_without_post_rights(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            admin = types.SimpleNamespace(status='administrator', privileges=types.SimpleNamespace(can_post_messages=False))
            client = types.SimpleNamespace(get_chat_member=AsyncMock(return_value=admin))
            with self.assertRaises(ValueError):
                await m._post_authorize(client, -100123, 7, 'channel')
            client.get_chat_member.assert_awaited_once_with(-100123, 7)

    async def test_channel_requires_bot_post_permission(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            owner = types.SimpleNamespace(status='owner')
            admin = types.SimpleNamespace(status='administrator', privileges=types.SimpleNamespace(can_post_messages=False))
            client = types.SimpleNamespace(get_chat_member=AsyncMock(side_effect=[owner, admin]))
            with self.assertRaises(ValueError):
                await m._post_authorize(client, -100123, 7, 'channel')

"""Telegram identity skill: read-only, bounded, honest and escaped."""
import types
import io
import unittest
from unittest.mock import AsyncMock

from fiona_shared.telegram_identity import identity_card, parse_identity_target
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


class IdentityCardTests(unittest.TestCase):
    @staticmethod
    def render(chat):
        return identity_card(chat, lambda title, body, emoji: title + '\n' + body,
                             lambda headers, rows: '<table>' + ''.join(f'<tr><td>{x}</td><td>{y}</td></tr>' for x, y in rows) + '</table>')

    def test_user_is_escaped_and_unknown_is_not_false(self):
        chat = types.SimpleNamespace(id=123, type=types.SimpleNamespace(value='private'),
            first_name='<b>evil</b>', last_name='Name', username='public_user',
            bio='<img src="bad">', is_scam=None, is_fake=False, is_verified=True)
        result = self.render(chat)
        self.assertIn('&lt;b&gt;evil&lt;/b&gt;', result)
        self.assertIn('&lt;img src=&quot;bad&quot;&gt;', result)
        self.assertNotIn('<img ', result)
        self.assertIn('User account', result)
        self.assertIn('@public_user', result)
        self.assertIn('Unknown', result)
        self.assertIn('Yes', result)
        self.assertIn('No', result)
        self.assertNotIn('Singapore', result)
        self.assertNotIn('created', result.lower())
        self.assertNotIn('phone', result.lower())

    def test_group_bot_and_optional_data(self):
        group = types.SimpleNamespace(id=-100123, type=types.SimpleNamespace(value='supergroup'),
                                      title='A & B', members_count=38, description='Hi', dc_id=5)
        result = self.render(group)
        self.assertIn('Supergroup', result)
        self.assertIn('A &amp; B', result)
        self.assertIn('38', result)
        self.assertIn('<code>5</code>', result)
        self.assertNotIn('Singapore', result)
        bot = types.SimpleNamespace(id=9, type=types.SimpleNamespace(value='bot'), first_name='Test')
        self.assertIn('Bot', self.render(bot))
        self.assertIn('Unknown', self.render(bot))

    def test_cbgram_nested_flags_and_raw_bio(self):
        chat = types.SimpleNamespace(id=1, type=types.SimpleNamespace(value='bot'),
            first_name='Test', verification_status=types.SimpleNamespace(is_verified=True, is_scam=False),
            raw=types.SimpleNamespace(about='Actual <bio>'))
        user = types.SimpleNamespace(is_premium=True)
        card = identity_card(chat, lambda title, body, emoji: body,
            lambda headers, rows: '\n'.join(f'{key}: {value}' for key, value in rows),
            user=user, photo_count=3)
        self.assertIn('Actual &lt;bio&gt;', card)
        self.assertIn('ᴠᴇʀɪғɪᴇᴅ: Yes', card)
        self.assertIn('sᴄᴀᴍ: No', card)
        self.assertIn('ᴘʀᴇᴍɪᴜᴍ: Yes', card)
        self.assertIn('ᴠɪsɪʙʟᴇ ᴘʜᴏᴛᴏs: 3', card)

    def test_target_validation(self):
        for value, expected in [('self', 'self'), ('chat', 'chat'), ('@user_name', '@user_name'),
                                ('https://t.me/publicname', '@publicname'), ('-100123', -100123)]:
            self.assertEqual(parse_identity_target(value), expected)
        for value in ('0', '1' * 30, 'https://t.me.evil/x', 'https://t.me/name?x=2', '@abc!', 'https://example.com'):
            self.assertIsNone(parse_identity_target(value), value)


class IdentitySkillTests(unittest.IsolatedAsyncioTestCase):
    async def test_self_reply_channel_and_username(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(get_chat=AsyncMock(return_value=types.SimpleNamespace(
                id=123, type=types.SimpleNamespace(value='private'), first_name='Target')))
            msg = _FakeMessage(command=['/tginfo'], user_id=7, chat_id=7, chat_type='private')
            await m.telegram_identity_command(client, msg)
            client.get_chat.assert_awaited_with(7)
            self.assertIn('ɪᴅᴇɴᴛɪᴛʏ', msg.replies[-1][0])
            m._IDENTITY_COOLDOWN.clear()
            msg.command = ['/tginfo', '@publicname']
            await m.telegram_identity_command(client, msg)
            client.get_chat.assert_awaited_with('@publicname')
            m._IDENTITY_COOLDOWN.clear()
            msg.command = ['/tginfo']
            msg.reply_to_message = types.SimpleNamespace(from_user=None, sender_chat=types.SimpleNamespace(id=-10099))
            await m.telegram_identity_command(client, msg)
            client.get_chat.assert_awaited_with(-10099)
            m._IDENTITY_COOLDOWN.clear()
            msg.command = ['/tginfo', 'chat']
            await m.telegram_identity_command(client, msg)
            client.get_chat.assert_awaited_with(7)

    async def test_photo_download_upload_and_bio_card(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            chat = types.SimpleNamespace(id=7, type=types.SimpleNamespace(value='private'),
                first_name='Someone', bio='Hello <world>', photo=types.SimpleNamespace(big_file_id='download-only'))
            client = types.SimpleNamespace(get_chat=AsyncMock(return_value=chat),
                get_users=AsyncMock(return_value=types.SimpleNamespace(is_premium=True)),
                get_chat_photos_count=AsyncMock(return_value=4),
                download_media=AsyncMock(return_value=io.BytesIO(b'photo bytes')))
            msg = _FakeMessage(command=['/tginfo'], user_id=7, chat_id=7, chat_type='private')
            msg.reply_photo = AsyncMock()
            await m.telegram_identity_command(client, msg)
            client.download_media.assert_awaited_once_with('download-only', in_memory=True)
            uploaded = msg.reply_photo.await_args.kwargs['photo']
            self.assertEqual(uploaded.getvalue(), b'photo bytes')
            self.assertIn('Hello &lt;world&gt;', msg.replies[-1][0])
            self.assertIn('4', msg.replies[-1][0])

    async def test_tries_small_photo_when_big_download_fails(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            chat = types.SimpleNamespace(id=7, type='private', first_name='User', bio='Bio',
                photo=types.SimpleNamespace(big_file_id='big', small_file_id='small'))
            client = types.SimpleNamespace(get_chat=AsyncMock(return_value=chat),
                get_users=AsyncMock(return_value=None), get_chat_photos_count=AsyncMock(return_value=None),
                download_media=AsyncMock(side_effect=[RuntimeError(), io.BytesIO(b'portrait')]))
            msg = _FakeMessage(command=['/tginfo'], user_id=7, chat_id=7, chat_type='private')
            msg.reply_photo = AsyncMock()
            await m.telegram_identity_command(client, msg)
            self.assertEqual(client.download_media.await_count, 2)
            self.assertEqual(msg.reply_photo.await_args.kwargs['photo'].getvalue(), b'portrait')
            self.assertIn('Bio', msg.replies[-1][0])

    async def test_photo_send_failure_is_not_retried(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            chat = types.SimpleNamespace(id=7, type='private', first_name='User',
                photo=types.SimpleNamespace(big_file_id='big', small_file_id='small'))
            client = types.SimpleNamespace(get_chat=AsyncMock(return_value=chat),
                get_users=AsyncMock(return_value=None), get_chat_photos_count=AsyncMock(return_value=None),
                download_media=AsyncMock(return_value=io.BytesIO(b'portrait')))
            msg = _FakeMessage(command=['/tginfo'], user_id=7, chat_id=7, chat_type='private')
            msg.reply_photo = AsyncMock(side_effect=TimeoutError())
            await m.telegram_identity_command(client, msg)
            client.download_media.assert_awaited_once()
            msg.reply_photo.assert_awaited_once()
            self.assertTrue(msg.replies)

    async def test_photo_and_optional_details_failure_still_shows_bio(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            chat = types.SimpleNamespace(id=7, type='private', first_name='Someone', bio='Accessible bio',
                photo=types.SimpleNamespace(big_file_id='photo'))
            client = types.SimpleNamespace(get_chat=AsyncMock(return_value=chat),
                get_users=AsyncMock(side_effect=RuntimeError()),
                get_chat_photos_count=AsyncMock(side_effect=RuntimeError()),
                download_media=AsyncMock(side_effect=RuntimeError()))
            msg = _FakeMessage(command=['/tginfo'], user_id=7, chat_id=7, chat_type='private')
            msg.reply_photo = AsyncMock()
            await m.telegram_identity_command(client, msg)
            msg.reply_photo.assert_not_awaited()
            self.assertIn('Accessible bio', msg.replies[-1][0])

    async def test_natural_skill_works_without_ai_key_and_cooldown(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            m._API_URL = ''
            m._reply_to_api = AsyncMock()
            client = types.SimpleNamespace(get_chat=AsyncMock(return_value=types.SimpleNamespace(
                id=123, type='channel', title='Channel')))
            msg = _FakeMessage(command=['hello'], user_id=7, chat_id=7, chat_type='private')
            await m._answer(msg, 'telegram info @publicname', client=client)
            client.get_chat.assert_awaited_once_with('@publicname')
            m._reply_to_api.assert_not_awaited()
            await m._answer(msg, 'telegram info @publicname', client=client)
            client.get_chat.assert_awaited_once()
            self.assertIn('wait a few seconds', msg.replies[-1][0])

    async def test_missing_reply_invalid_targets_and_lookup_errors_fail_honestly(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            client = types.SimpleNamespace(get_chat=AsyncMock(side_effect=RuntimeError('secret')))
            msg = _FakeMessage(command=['/tginfo', 'reply'], user_id=7, chat_id=7, chat_type='private')
            await m.telegram_identity_command(client, msg)
            self.assertIn("couldn't read", msg.replies[-1][0])
            client.get_chat.assert_not_awaited()
            m._IDENTITY_COOLDOWN.clear()
            msg.command = ['/tginfo', 'https://evil.test']
            await m.telegram_identity_command(client, msg)
            client.get_chat.assert_not_awaited()
            msg.command = ['/tginfo', '@publicname']
            await m.telegram_identity_command(client, msg)
            self.assertIn("couldn't access", msg.replies[-1][0])
            self.assertNotIn('secret', msg.replies[-1][0])

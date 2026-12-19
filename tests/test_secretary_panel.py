"""Personal secretary controls and sticker pack permissions."""
import types
import unittest
from unittest.mock import AsyncMock
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment
from test_business_secretary import client, incoming, connection


def query(msg, data, user=17):
    return types.SimpleNamespace(message=msg, data=data, from_user=types.SimpleNamespace(id=user, is_bot=False), answer=AsyncMock())


class SecretaryPanelTests(unittest.IsolatedAsyncioTestCase):
    async def test_panel_toggles_and_rejects_foreign_or_stale_clicks(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['secretary'], user_id=17, chat_id=17, chat_type='private')
            c = client()
            await m.secretary_command(c, msg)
            self.assertIn('Personal DMs', msg.replies[-1][0])
            self.assertIn('AI provider', msg.replies[-1][0])
            button = msg.reply_markup.inline_keyboard[0][1].callback_data
            foreign = query(msg, button, user=18)
            await m.secretary_panel_callback(c, foreign)
            self.assertFalse(db['secretary_settings'].documents)
            await m.secretary_panel_callback(c, query(msg, button))
            self.assertTrue(db['secretary_settings'].documents[17]['business_enabled'])
            stale = query(msg, button)
            await m.secretary_panel_callback(c, stale)
            self.assertIn('expired', stale.answer.await_args.args[0].lower())
            self.assertTrue(db['secretary_settings'].documents[17]['business_enabled'])

    async def test_pack_link_is_verified_and_stored_not_fetched_as_url(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['secretary'], user_id=17, chat_id=17, chat_type='private')
            c = client(); c.get_sticker_set = AsyncMock(return_value=types.SimpleNamespace(stickers=[types.SimpleNamespace(file_id='file', emoji='😊')]))
            await m.secretary_command(c, msg)
            await m.secretary_panel_callback(c, query(msg, msg.reply_markup.inline_keyboard[2][0].callback_data))
            bad = _FakeMessage(command=['http://127.0.0.1/addstickers/x'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_pack_input(c, bad)
            c.get_sticker_set.assert_not_awaited()
            link = _FakeMessage(command=['https://t.me/addstickers/Happy_pack'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_pack_input(c, link)
            c.get_sticker_set.assert_awaited_once_with('Happy_pack')
            self.assertEqual(db['secretary_settings'].documents[17]['sticker_pack'], 'Happy_pack')
            self.assertNotIn(17, m._SECRETARY_PACK_INPUT)

    async def test_sticker_indicator_failure_does_not_block_sticker(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True, 'sticker_pack':'Happy_pack'}}, upsert=True)
            c = client(); c.get_sticker_set = AsyncMock(return_value=types.SimpleNamespace(stickers=[types.SimpleNamespace(file_id='telegram-id', emoji='😊')]))
            c.send_sticker = AsyncMock(); c.send_chat_action = AsyncMock(side_effect=RuntimeError('unsupported'))
            m._reply_to_api = AsyncMock(return_value='Nice!')
            msg = incoming(); msg.text='Yay 😊'
            await m.secretary_business_message(c, msg)
            c.send_sticker.assert_awaited_once_with(chat_id=18, sticker='telegram-id', business_connection_id='business-abc')

    async def test_sticker_needs_positive_match_and_valid_connection(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True, 'sticker_pack':'Happy_pack'}}, upsert=True)
            c = client(); c.get_sticker_set = AsyncMock(return_value=types.SimpleNamespace(stickers=[types.SimpleNamespace(file_id='telegram-id', emoji='😊')]))
            c.send_sticker = AsyncMock(); c.send_chat_action = AsyncMock(); m._reply_to_api = AsyncMock(return_value='Nice!')
            msg = incoming(); msg.text='Yay 😊'
            await m.secretary_business_message(c, msg)
            c.send_sticker.assert_awaited_once_with(chat_id=18, sticker='telegram-id', business_connection_id='business-abc')
            c.send_chat_action.assert_any_await(chat_id=18, action='choose_sticker', business_connection_id='business-abc')
            m._BUSINESS_COOLDOWN.clear(); m._BUSINESS_STICKER_COOLDOWN.clear()
            c.send_sticker.reset_mock()
            async def revoked(*_):
                c.get_business_connection.return_value = connection(active=False)
                return types.SimpleNamespace(stickers=[types.SimpleNamespace(file_id='telegram-id', emoji='😊')])
            c.get_sticker_set.side_effect = revoked
            msg.id += 1
            await m.secretary_business_message(c, msg)
            c.send_sticker.assert_not_awaited()

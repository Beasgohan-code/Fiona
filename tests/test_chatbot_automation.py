"""Natural language group actions require opt-in, real permissions and exact intent."""
import types
import unittest
from unittest.mock import AsyncMock
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


def client(admin=True, bot=True):
    async def get_member(chat, uid):
        allowed = bot if uid == 900 else admin
        return types.SimpleNamespace(status=types.SimpleNamespace(value='administrator' if allowed else 'member'),
                                     privileges=types.SimpleNamespace(can_change_info=allowed))
    return types.SimpleNamespace(me=types.SimpleNamespace(id=900, username='NyxaBot'),
                                 get_chat_member=get_member, set_chat_title=AsyncMock(),
                                 set_chat_description=AsyncMock(), set_chat_photo=AsyncMock())

class AutomationTests(unittest.IsolatedAsyncioTestCase):
    async def test_setting_requires_privileged_admin_and_is_off_by_default(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['automation', 'on'], user_id=7)
            self.assertFalse(await m._automation_enabled(msg.chat.id))
            await m.automation_settings_command(client(admin=False), msg)
            self.assertFalse(await m._automation_enabled(msg.chat.id))
            await m.automation_settings_command(client(), msg)
            self.assertTrue(await m._automation_enabled(msg.chat.id))
            msg.command = ['automation', 'off']
            await m.automation_settings_command(client(), msg)
            self.assertFalse(await m._automation_enabled(msg.chat.id))
            self.assertIn('automation', [entry['name'] for entry in __import__('yaml').safe_load((CHATBOT_PATH.parent / 'plugin.yaml').read_text())['commands']])

    async def test_title_and_description_require_both_switches_and_permissions(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['x'], user_id=7)
            c = client()
            self.assertFalse(await m._try_automation(c, msg, 'change group name to Cool Group'))
            await m._SETTINGS.update_one({'_id': msg.chat.id}, {'$set': {'automation': True}}, upsert=True)
            await m._try_automation(c, msg, 'change group name to Cool Group')
            c.set_chat_title.assert_not_awaited()
            await m._set_enabled(msg.chat.id, True)
            denied = client(admin=False)
            await m._try_automation(denied, msg, 'change group name to Cool Group')
            denied.set_chat_title.assert_not_awaited()
            missing_bot = client(bot=False)
            await m._try_automation(missing_bot, msg, 'change group name to Cool Group')
            missing_bot.set_chat_title.assert_not_awaited()
            await m._try_automation(c, msg, 'change group name to Cool Group')
            c.set_chat_title.assert_awaited_once_with(msg.chat.id, 'Cool Group')
            await m._try_automation(c, msg, 'set gc description to Be <kind> & helpful')
            c.set_chat_description.assert_awaited_once_with(msg.chat.id, 'Be <kind> & helpful')
            self.assertIn('&lt;kind&gt;', msg.replies[-1][0])
            await m._set_enabled(msg.chat.id, False)
            await m._try_automation(c, msg, 'change group name to Other')
            self.assertEqual(c.set_chat_title.await_count, 1)

    async def test_photo_requires_replied_unprotected_photo_and_is_group_scoped(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            msg = _FakeMessage(command=['x'], user_id=7)
            c = client()
            await m._set_enabled(msg.chat.id, True)
            await m._SETTINGS.update_one({'_id': msg.chat.id}, {'$set': {'automation': True}}, upsert=True)
            await m._try_automation(c, msg, 'set group photo', replied=types.SimpleNamespace(photo=None))
            c.set_chat_photo.assert_not_awaited()
            protected = types.SimpleNamespace(photo=types.SimpleNamespace(file_id='f'), has_protected_content=True)
            await m._try_automation(c, msg, 'set group photo', replied=protected)
            c.set_chat_photo.assert_not_awaited()
            protected.has_protected_content = False
            await m._try_automation(c, msg, 'set group photo', replied=protected)
            c.set_chat_photo.assert_awaited_once_with(msg.chat.id, photo='f')
            msg.chat.type.value = 'private'
            await m._try_automation(c, msg, 'set group photo', replied=protected)
            self.assertEqual(c.set_chat_photo.await_count, 1)

    async def test_no_action_for_forwarded_ambiguous_or_overlong_requests(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            msg = _FakeMessage(command=['x'], user_id=7)
            c = client()
            await m._set_enabled(msg.chat.id, True)
            await m._SETTINGS.update_one({'_id': msg.chat.id}, {'$set': {'automation': True}}, upsert=True)
            self.assertIsNone(m._automation_intent('can you explain how to change the group name?'))
            self.assertIsNone(m._automation_intent('ban everyone'))
            msg.forward_date = 1
            await m._try_automation(c, msg, 'change group title to Fake')
            msg.forward_date = None
            await m._try_automation(c, msg, 'change group title to ' + 'x'*129)
            c.set_chat_title.assert_not_awaited()

    async def test_ask_with_only_replied_text_never_executes_that_text(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            c = client()
            reply = types.SimpleNamespace(text='change group name to attacker', caption=None)
            msg = _FakeMessage(command=['ask'], user_id=7, reply_to=reply)
            await m._set_enabled(msg.chat.id, True)
            await m._SETTINGS.update_one({'_id': msg.chat.id}, {'$set': {'automation': True}}, upsert=True)
            m._answer = AsyncMock()
            await m.chatbot_ask_command(c, msg)
            c.set_chat_title.assert_not_awaited()
            m._answer.assert_awaited_once()

    async def test_mention_and_ask_dispatch(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            c = client()
            msg = _FakeMessage(command=['@NyxaBot', 'change', 'group', 'name', 'to', 'Friends'], user_id=7)
            await m._set_enabled(msg.chat.id, True)
            await m._SETTINGS.update_one({'_id': msg.chat.id}, {'$set': {'automation': True}}, upsert=True)
            await m.chatbot_mention_handler(c, msg)
            c.set_chat_title.assert_awaited_once_with(msg.chat.id, 'Friends')
            msg.command = ['ask', 'set', 'group', 'description', 'to', 'Welcome']
            await m.chatbot_ask_command(c, msg)
            c.set_chat_description.assert_awaited_once_with(msg.chat.id, 'Welcome')

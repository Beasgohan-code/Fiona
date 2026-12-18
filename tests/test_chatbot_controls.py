"""Interactive settings panels must show accurate state and recheck permissions."""
import types
import unittest
from unittest.mock import AsyncMock

from test_chatbot_automation import client
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


def query(message, data, uid=7):
    return types.SimpleNamespace(message=message, data=data, from_user=types.SimpleNamespace(id=uid, is_bot=False), answer=AsyncMock())


class ControlPanelTests(unittest.IsolatedAsyncioTestCase):
    async def test_chatbot_controls_render_and_toggle_with_stale_protection(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            c = client()
            msg = _FakeMessage(command=['chatbot'], user_id=7)
            await m.chatbot_settings_command(c, msg)
            self.assertIn('Control center', msg.replies[-1][0])
            self.assertIn('OFF', msg.replies[-1][0])
            self.assertIn('current message', msg.replies[-1][0])
            button = msg.reply_markup.inline_keyboard[0][0]
            self.assertEqual(button.text, 'Turn on')
            q = query(msg, button.callback_data)
            await m.group_controls_callback(c, q)
            self.assertTrue(db['chatbot_settings'].documents[msg.chat.id]['enabled'])
            self.assertIn('ON', msg.edits[-1][0])
            self.assertEqual(msg.edits[-1][1]['reply_markup'].inline_keyboard[0][0].text, 'Turn off')
            await m.group_controls_callback(c, q)
            self.assertIn('out of date', q.answer.await_args.args[0])
            self.assertTrue(db['chatbot_settings'].documents[msg.chat.id]['enabled'])

    async def test_other_admin_requires_correct_privileges_and_panel_is_bound(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['automation'], user_id=7)
            await m.automation_settings_command(client(), msg)
            button = msg.reply_markup.inline_keyboard[0][0]
            q = query(msg, button.callback_data, uid=8)
            await m.group_controls_callback(client(admin=False), q)
            self.assertIn('permission', q.answer.await_args.args[0])
            self.assertFalse(await m._automation_enabled(msg.chat.id))
            other = _FakeMessage(command=['automation'], user_id=7, chat_id=-333)
            other.id = msg.id
            q = query(other, button.callback_data)
            await m.group_controls_callback(client(), q)
            self.assertIn('expired', q.answer.await_args.args[0])
            self.assertFalse(await m._automation_enabled(other.chat.id))
            msg.id += 1
            await m.group_controls_callback(client(), query(msg, button.callback_data))
            self.assertFalse(await m._automation_enabled(msg.chat.id))

    async def test_automation_panel_navigation_and_independent_states(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            c = client()
            msg = _FakeMessage(command=['automation'], user_id=7)
            await m.automation_settings_command(c, msg)
            self.assertIn('Group name', msg.replies[-1][0])
            self.assertIn('immediately', msg.replies[-1][0])
            await m.group_controls_callback(c, query(msg, msg.reply_markup.inline_keyboard[0][0].callback_data))
            body, kwargs = msg.edits[-1]
            self.assertIn('Paused · turn chatbot on', body)
            self.assertTrue(db['chatbot_settings'].documents[msg.chat.id]['automation'])
            self.assertFalse(await m._enabled(msg.chat.id))
            nav = kwargs['reply_markup'].inline_keyboard[1][0]
            await m.group_controls_callback(c, query(msg, nav.callback_data))
            self.assertIn('Chatbot · Control center', msg.edits[-1][0])
            self.assertTrue(db['chatbot_settings'].documents[msg.chat.id]['automation'])

    async def test_storage_and_provider_errors_do_not_claim_success(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            c = client()
            msg = _FakeMessage(command=['chatbot'], user_id=7)
            m._SETTINGS.find_one = AsyncMock(side_effect=RuntimeError('db down'))
            await m.chatbot_settings_command(c, msg)
            self.assertIn('Settings unavailable', msg.replies[-1][0])
            self.assertEqual(msg.reply_markup.inline_keyboard[0][0].text, 'Refresh')
            m._SETTINGS.find_one = AsyncMock(return_value=None)
            msg2 = _FakeMessage(command=['chatbot'], user_id=7)
            await m.chatbot_settings_command(c, msg2)
            button = msg2.reply_markup.inline_keyboard[0][0]
            m._API_URL = ''
            q = query(msg2, button.callback_data)
            await m.group_controls_callback(c, q)
            self.assertIn('Configure', q.answer.await_args.args[0])
            self.assertFalse(db['chatbot_settings'].documents)

    async def test_navigation_checks_automation_specific_permission(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['chatbot'], user_id=7)
            c = client()
            await m.chatbot_settings_command(c, msg)
            nav = msg.reply_markup.inline_keyboard[1][0].callback_data
            async def limited(_chat, _uid):
                return types.SimpleNamespace(status=types.SimpleNamespace(value='administrator'),
                                             privileges=types.SimpleNamespace(can_change_info=False))
            c.get_chat_member = limited
            q = query(msg, nav)
            await m.group_controls_callback(c, q)
            self.assertIn('permission', q.answer.await_args.args[0])
            self.assertFalse(msg.edits)
            self.assertFalse(db['chatbot_settings'].documents)

    async def test_expired_or_forged_controls_cannot_mutate_settings(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['chatbot'], user_id=7)
            await m.chatbot_settings_command(client(), msg)
            data = msg.reply_markup.inline_keyboard[0][0].callback_data
            m._CONTROL_SESSIONS.clear()
            q = query(msg, data)
            await m.group_controls_callback(client(), q)
            self.assertIn('expired', q.answer.await_args.args[0])
            self.assertFalse(db['chatbot_settings'].documents)

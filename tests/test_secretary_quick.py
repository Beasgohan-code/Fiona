"""Owner-scoped secretary quick replies are explicit and fail closed."""
import unittest
from unittest.mock import AsyncMock
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment
from test_secretary_panel import query
from test_business_secretary import client, incoming, connection


def panel_button(markup, label):
    return next(button.callback_data for row in markup.inline_keyboard for button in row if button.text == label)


class QuickReplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_add_match_and_remove_are_private_and_exact(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            c = client()
            msg = _FakeMessage(command=['secretary'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(c, msg)
            await m.secretary_panel_callback(c, query(msg, panel_button(msg.reply_markup, 'Quick replies')))
            keys = msg.edits[-1][1]['reply_markup']
            await m.secretary_panel_callback(c, query(msg, panel_button(keys, 'Add / replace')))
            trigger = _FakeMessage(command=['Good   Morning'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_quick_input(c, trigger)
            reply = _FakeMessage(command=['Morning!'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_quick_input(c, reply)
            self.assertEqual(db['secretary_settings'].documents[17]['business_quick'], [{'trigger':'Good   Morning','reply':'Morning!'}])
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True, 'business_memory':True}}, upsert=True)
            m._reply_to_api = AsyncMock(return_value='unexpected')
            event = incoming(); event.text = 'good morning'
            await m.secretary_business_message(c, event)
            self.assertEqual(c.send_message.await_args.kwargs['text'], 'Morning!')
            m._reply_to_api.assert_not_awaited()
            self.assertFalse(m._BUSINESS_MEMORY)
            m._BUSINESS_COOLDOWN.clear()
            other = incoming(mid=102); other.text='good morning there'
            await m.secretary_business_message(c, other)
            m._reply_to_api.assert_awaited_once()

            await m.secretary_command(c, msg)
            await m.secretary_panel_callback(c, query(msg, panel_button(msg.reply_markup, 'Quick replies')))
            keys = msg.edits[-1][1]['reply_markup']
            await m.secretary_panel_callback(c, query(msg, panel_button(keys, 'Remove 1')))
            self.assertEqual(db['secretary_settings'].documents[17]['business_quick'], [])

    async def test_stale_confirmation_does_not_delete_new_rules(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_quick':[{'trigger':'a','reply':'b'}]}}, upsert=True)
            c=client(); msg=_FakeMessage(command=['secretary'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(c,msg)
            await m.secretary_panel_callback(c, query(msg,panel_button(msg.reply_markup,'Quick replies')))
            await m.secretary_panel_callback(c, query(msg,panel_button(msg.edits[-1][1]['reply_markup'],'Remove all')))
            confirm=panel_button(msg.edits[-1][1]['reply_markup'],'Yes, remove all')
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_quick':[{'trigger':'new','reply':'value'}]}, '$inc':{'revision':1}}, upsert=True)
            q=query(msg,confirm); await m.secretary_panel_callback(c,q)
            self.assertIn('changed', q.answer.await_args.args[0].lower())
            self.assertEqual(db['secretary_settings'].documents[17]['business_quick'][0]['trigger'],'new')

    async def test_owner_and_connection_rechecked_before_quick_reply(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True,'business_quick':[{'trigger':'hi','reply':'hello'}]}}, upsert=True)
            c=client(); c.get_business_connection.side_effect=[connection(),connection(active=False)]
            msg=incoming(); msg.text='hi'
            await m.secretary_business_message(c,msg)
            c.send_message.assert_not_awaited()

"""Personal DM replies require Telegram Business and explicit independent opt-in."""
import asyncio
from datetime import datetime, timedelta
import types
import unittest
from unittest.mock import AsyncMock
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


def connection(owner=17, *, active=True, can_reply=True, connection_id='business-abc'):
    return types.SimpleNamespace(id=connection_id, user=types.SimpleNamespace(id=owner, is_bot=False),
                                 is_enabled=active, rights=types.SimpleNamespace(can_reply=can_reply))

def incoming(sender=18, mid=101):
    return types.SimpleNamespace(id=mid, date=datetime.now(), business_connection_id='business-abc', text='Hello there',
                                 from_user=types.SimpleNamespace(id=sender, is_bot=False),
                                 chat=types.SimpleNamespace(id=sender, type=types.SimpleNamespace(value='private')),
                                 outgoing=False, sender_business_bot=None)

def client(conn=None):
    return types.SimpleNamespace(get_business_connection=AsyncMock(return_value=conn or connection()), send_message=AsyncMock())

class BusinessSecretaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_separate_optin_and_master_off(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['secretary','business','on'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(None, msg)
            self.assertEqual((await m._business_secretary_state(17))[:2], (False, True))
            self.assertFalse(await m._secretary_enabled(17))
            self.assertIn('Telegram Business', msg.replies[-1][0])
            self.assertIn('AI provider', msg.replies[-1][0])
            msg.command=['secretary','off']; await m.secretary_command(None, msg)
            self.assertEqual((await m._business_secretary_state(17))[:2], (False, False))
            msg.command=['secretary','on']; await m.secretary_command(None, msg)
            self.assertEqual((await m._business_secretary_state(17))[:2], (True, False))

    async def test_incoming_text_sends_short_reply_without_prefix_to_same_business_chat(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':False, 'business_enabled':True}, '$inc':{'revision':1}}, upsert=True)
            c = client(); msg = incoming()
            m._reply_to_api = AsyncMock(return_value='Hello!')
            await m.secretary_business_message(c, msg)
            self.assertEqual(c.get_business_connection.await_count, 2)
            self.assertEqual(m._reply_to_api.await_args.args[0], 'Hello there')
            self.assertEqual(m._reply_to_api.await_args.kwargs['system_prompt'], m._SECRETARY_SYSTEM)
            c.send_message.assert_awaited_once_with(chat_id=18, text='Hello!',
                                                    business_connection_id='business-abc', parse_mode='disabled',
                                                    disable_web_page_preview=True)
            await m.secretary_business_message(c, msg)
            self.assertEqual(c.send_message.await_count, 1)

    async def test_denies_missing_optin_connection_permissions_and_self_or_bot_messages(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            c = client(); msg = incoming()
            m._reply_to_api = AsyncMock(return_value='Hi')
            await m.secretary_business_message(c, msg)
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True}}, upsert=True)
            await m.secretary_business_message(c, msg)
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            for conn in (connection(active=False), connection(can_reply=False), connection(connection_id='different')):
                c.get_business_connection.return_value = conn
                await m.secretary_business_message(c, msg)
            c.get_business_connection.return_value = connection()
            own = incoming(sender=17)
            outgoing = incoming(); outgoing.outgoing = True
            bot = incoming(); bot.from_user.is_bot = True
            forwarded = incoming(); forwarded.forward_date = 1
            stale = incoming(); stale.date = datetime.now() - timedelta(minutes=6)
            for invalid in (own, outgoing, bot, forwarded, stale):
                await m.secretary_business_message(c, invalid)
            m._reply_to_api.assert_not_awaited()
            c.send_message.assert_not_awaited()

    async def test_greeting_avoids_support_language(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client(); m._reply_to_api = AsyncMock(return_value='How can I help you today?')
            msg = incoming(); msg.text = 'Hii!'
            await m.secretary_business_message(c, msg)
            self.assertIn(c.send_message.await_args.kwargs['text'], ('Hey!', 'Hii!', 'Heyy :)'))

    async def test_canned_reply_is_rewritten_once_with_context(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True, 'business_memory':True}}, upsert=True)
            c = client(); m._reply_to_api = AsyncMock(side_effect=["What's up?", 'Hii!'])
            msg = incoming(); msg.text = 'hi'
            await m.secretary_business_message(c, msg)
            self.assertEqual(m._reply_to_api.await_count, 2)
            self.assertIn('Rewrite naturally', m._reply_to_api.await_args.kwargs['system_prompt'])
            self.assertEqual(c.send_message.await_args.kwargs['text'], 'Hii!')
            self.assertEqual(m._BUSINESS_MEMORY[(17, 'business-abc', 18)][-1]['content'], 'Hii!')

    async def test_greeting_rewrites_unsolicited_ai_introduction(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client(); m._reply_to_api = AsyncMock(side_effect=['Hey! I’m an AI secretary. 😊', 'Hii!'])
            msg = incoming(); msg.text = 'hi'
            await m.secretary_business_message(c, msg)
            self.assertEqual(m._reply_to_api.await_count, 2)
            self.assertEqual(c.send_message.await_args.kwargs['text'], 'Hii!')

    async def test_unformatted_reply_retries_stock_wellbeing(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client(); m._reply_to_api = AsyncMock(side_effect=['Hey! I’m doing great—thanks for asking.', '**Heyy!** Hope your day is going well.'])
            msg = incoming(); msg.text = 'How are you?'
            await m.secretary_business_message(c, msg)
            self.assertEqual(m._reply_to_api.await_count, 2)
            self.assertEqual(c.send_message.await_args.kwargs['text'], 'Heyy! Hope your day is going well.')
            self.assertEqual(c.send_message.await_args.kwargs['parse_mode'], 'disabled')

    async def test_failed_rewrite_falls_back_to_filtered_first_draft(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client()
            m._reply_to_api = AsyncMock(side_effect=['Hey! How can I help you today?', RuntimeError('unavailable')])
            msg = incoming(); msg.text = 'hi'
            await m.secretary_business_message(c, msg)
            self.assertEqual(m._reply_to_api.await_count, 2)
            self.assertEqual(c.send_message.await_args.kwargs['text'], 'Hey!')
            self.assertEqual(c.send_message.await_count, 1)

    async def test_disconnection_before_rewrite_prevents_another_provider_call(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client()
            async def revoke(*args, **kwargs):
                c.get_business_connection.return_value = connection(active=False)
                return 'How can I help you today?'
            m._reply_to_api = AsyncMock(side_effect=revoke)
            await m.secretary_business_message(c, incoming())
            self.assertEqual(m._reply_to_api.await_count, 1)
            c.send_message.assert_not_awaited()

    async def test_same_message_id_in_different_chats_is_not_a_duplicate(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True, 'business_enabled':True}}, upsert=True)
            c = client(); m._reply_to_api = AsyncMock(return_value='Hi')
            await m.secretary_business_message(c, incoming(sender=18, mid=101))
            await m.secretary_business_message(c, incoming(sender=19, mid=101))
            self.assertEqual(c.send_message.await_count, 2)
            self.assertEqual(c.send_message.await_args.kwargs['chat_id'], 19)

    async def test_typing_is_sent_during_generation_and_stops_before_delivery(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client(); started, release, typing = asyncio.Event(), asyncio.Event(), asyncio.Event()
            async def action(**kwargs):
                self.assertEqual(kwargs, {'chat_id':18, 'action':'typing', 'business_connection_id':'business-abc'})
                typing.set()
            c.send_chat_action = AsyncMock(side_effect=action)
            async def model(*args, **kwargs):
                started.set(); await release.wait(); return 'Hey!'
            m._reply_to_api = AsyncMock(side_effect=model)
            task = asyncio.create_task(m.secretary_business_message(c, incoming()))
            await asyncio.wait_for(started.wait(), 1)
            await asyncio.wait_for(typing.wait(), 1)
            release.set(); await task
            c.send_message.assert_awaited_once()
            self.assertEqual(c.send_chat_action.await_count, 1)
            self.assertFalse(m._BUSINESS_BUSY)

    async def test_typing_failure_does_not_block_reply(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client(); tried = asyncio.Event()
            async def fail(**kwargs):
                tried.set(); raise RuntimeError('unsupported')
            c.send_chat_action = AsyncMock(side_effect=fail)
            async def model(*args, **kwargs):
                await asyncio.wait_for(tried.wait(), 1); return 'Hey!'
            m._reply_to_api = AsyncMock(side_effect=model)
            await m.secretary_business_message(c, incoming())
            c.send_message.assert_awaited_once()

    async def test_typing_stops_after_opt_out_during_generation(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client(); c.send_chat_action = AsyncMock()
            started, release = asyncio.Event(), asyncio.Event()
            async def model(*args, **kwargs):
                started.set(); await release.wait(); return 'Hey!'
            m._reply_to_api = AsyncMock(side_effect=model)
            task = asyncio.create_task(m.secretary_business_message(c, incoming()))
            await started.wait()
            owner = _FakeMessage(command=['secretary','business','off'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(c, owner)
            release.set(); await task
            c.send_message.assert_not_awaited()
            before = c.send_chat_action.await_count
            await asyncio.sleep(0)
            self.assertEqual(c.send_chat_action.await_count, before)

    async def test_memory_is_opt_in_isolated_and_clearable(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'business_enabled':True}}, upsert=True)
            c = client(); m._reply_to_api = AsyncMock(return_value='Hello!')
            await m.secretary_business_message(c, incoming())
            self.assertEqual(m._reply_to_api.await_args.kwargs['history'], [])
            self.assertFalse(m._BUSINESS_MEMORY)
            owner = _FakeMessage(command=['secretary','business','memory','on'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(c, owner)
            m._BUSINESS_COOLDOWN.clear()
            await m.secretary_business_message(c, incoming(mid=102))
            m._BUSINESS_COOLDOWN.clear()
            await m.secretary_business_message(c, incoming(mid=103))
            history = m._reply_to_api.await_args.kwargs['history']
            self.assertEqual([x['content'] for x in history], ['Hello there', 'Hello!'])
            await m.secretary_business_message(c, incoming(sender=19, mid=104))
            self.assertEqual(m._reply_to_api.await_args.kwargs['history'], [])
            owner.command=['secretary','business','memory','clear']
            await m.secretary_command(c, owner)
            self.assertFalse(m._BUSINESS_MEMORY)
            self.assertTrue((await m._business_secretary_state(17))[3])
            owner.command=['secretary','business','memory','off']
            await m.secretary_command(c, owner)
            self.assertFalse((await m._business_secretary_state(17))[3])

    async def test_disabling_reenabling_or_disconnection_cancels_inflight_reply(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            owner = _FakeMessage(command=['secretary','on'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(None, owner)
            owner.command=['secretary','business','on']; await m.secretary_command(None, owner)
            c = client(); started, release = asyncio.Event(), asyncio.Event()
            async def wait(*args, **kwargs): started.set(); await release.wait(); return 'Hi'
            m._reply_to_api = AsyncMock(side_effect=wait)
            task = asyncio.create_task(m.secretary_business_message(c, incoming()))
            await started.wait()
            owner.command=['secretary','business','off']; await m.secretary_command(None, owner)
            owner.command=['secretary','business','on']; await m.secretary_command(None, owner)
            release.set(); await task
            c.send_message.assert_not_awaited()
            self.assertFalse(m._BUSINESS_BUSY)
            m._BUSINESS_COOLDOWN.clear(); m._BUSINESS_SEEN.clear()
            async def revoke(*args, **kwargs):
                c.get_business_connection.return_value = connection(active=False)
                return 'Hi'
            m._reply_to_api = AsyncMock(side_effect=revoke)
            await m.secretary_business_message(c, incoming(mid=102))
            c.send_message.assert_not_awaited()

    async def test_ambiguous_send_failure_not_retried_and_per_chat_budget(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True, 'business_enabled':True}}, upsert=True)
            c = client(); c.send_message.side_effect = TimeoutError()
            m._reply_to_api = AsyncMock(return_value='Hi')
            msg = incoming()
            await m.secretary_business_message(c, msg)
            m._BUSINESS_COOLDOWN.clear()
            await m.secretary_business_message(c, msg)
            self.assertEqual(c.send_message.await_count, 1)
            m._BUSINESS_BUDGET[(17, 18)] = m._BUSINESS_HOURLY_LIMIT
            await m.secretary_business_message(c, incoming(mid=102))
            self.assertEqual(c.send_message.await_count, 1)

"""Opt-in secretary replies are labeled, scoped and revoked safely."""
import asyncio
import types
import unittest
from unittest.mock import AsyncMock

from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


def make_client(target):
    async def member(chat_id, user_id):
        return types.SimpleNamespace(status=types.SimpleNamespace(value='member'))
    return types.SimpleNamespace(me=types.SimpleNamespace(id=900, username='NyxaBot'),
                                 get_users=AsyncMock(return_value=target), get_chat_member=member)


class SecretaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_opt_in_and_off_are_scoped_to_caller(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, db):
            msg = _FakeMessage(command=['secretary','on'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(None, msg)
            self.assertTrue(await m._secretary_enabled(17))
            self.assertFalse(await m._secretary_enabled(18))
            self.assertIn('not your words', msg.replies[-1][0])
            self.assertIn('configured AI provider', msg.replies[-1][0])
            self.assertIn("relay bot-chat requests", msg.replies[-1][0])
            msg.command=['secretary','off']
            await m.secretary_command(None, msg)
            self.assertFalse(await m._secretary_enabled(17))
            self.assertEqual(db['secretary_settings'].documents[17]['revision'], 2)
            group = _FakeMessage(command=['secretary','on'], user_id=18)
            await m.secretary_command(None, group)
            self.assertFalse(await m._secretary_enabled(18))

    async def test_group_reply_is_labeled_and_sends_only_the_current_message(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            target = types.SimpleNamespace(id=17, first_name='A < B', is_bot=False)
            c = make_client(target)
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True}, '$inc':{'revision':1}}, upsert=True)
            await m._set_enabled(-1001, True)
            replied = types.SimpleNamespace(from_user=target, text='private prior content')
            msg = _FakeMessage(command=['Hello', 'there'], user_id=18, reply_to=replied)
            m._reply_to_api = AsyncMock(return_value='Hello & welcome!')
            await m.secretary_group_message(c, msg)
            self.assertEqual(m._reply_to_api.await_args.args[0], 'Hello there')
            self.assertNotIn('private prior content', m._reply_to_api.await_args.args[0])
            self.assertEqual(m._reply_to_api.await_args.kwargs['system_prompt'], m._SECRETARY_SYSTEM)
            body = msg.replies[-1][0]
            self.assertIn('AI secretary for A &lt; B', body)
            self.assertNotIn("I can't access", body)
            self.assertNotIn("ask the user", body)
            self.assertIn('Hello &amp; welcome!', body)
            await m.secretary_group_message(c, msg)
            self.assertEqual(m._reply_to_api.await_count, 1)

    async def test_style_is_brief_truthful_and_bounds_long_responses(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            self.assertIn('thoughtful longer reply', m._SECRETARY_SYSTEM)
            self.assertIn('If asked about your identity, answer truthfully', m._SECRETARY_SYSTEM)
            self.assertIn('Do not impersonate', m._SECRETARY_SYSTEM)
            self.assertIn('Do not act like customer support', m._SECRETARY_SYSTEM)
            self.assertEqual(m._short_secretary_reply('Hi there! 😊 How can I help you today?'), 'Hi there! 😊')
            self.assertEqual(m._short_secretary_reply('How can I help you today?'), '')
            self.assertIn(m._short_secretary_reply('How can I help you today?', 'Hii!'), ('Hey!', 'Hii!', 'Heyy :)'))
            self.assertEqual(m._short_secretary_reply('How can I help you today?', 'I am sad'), '')
            self.assertIn(m._short_secretary_reply("What's up?", 'hi'), ('Hey!', 'Hii!', 'Heyy :)'))
            self.assertEqual(m._short_secretary_reply("What's up?", 'I have news'), "What's up?")
            self.assertEqual(m._short_secretary_reply("I can't see that sticker. Type it out so I can help you."), "I can't see that sticker.")
            self.assertIn("Only text messages reach you", m._SECRETARY_SYSTEM)
            self.assertEqual(m._short_secretary_reply("**Hey!** I’m doing great—thanks for asking.", 'How are you?'), 'Hey!')
            self.assertEqual(m._short_secretary_reply("Hey! I’m an AI secretary. 😊", 'How are you?'), 'Hey! 😊')
            self.assertEqual(m._short_secretary_reply("I'm doing great!", 'Tell me exactly what you said'), "I'm doing great!")
            self.assertTrue(m._secretary_needs_retry("Hey! I’m doing great—thanks for asking.", 'How are you?', []))
            self.assertEqual(m._short_secretary_reply("**Nice!** That's lovely."), "Nice! That's lovely.")
            self.assertEqual(m._short_secretary_reply("Hey! I’m an AI secretary. 😊", 'hi'), 'Hey! 😊')
            self.assertIn(m._short_secretary_reply("I'm an AI assistant.", 'hi'), ('Hey!', 'Hii!', 'Heyy :)'))
            self.assertEqual(m._short_secretary_reply("I'm an AI secretary.", 'Are you a bot?'), "I'm an AI secretary.")
            self.assertTrue(m._secretary_needs_retry("Hey! I’m an AI secretary. 😊", 'hi', []))
            self.assertFalse(m._secretary_needs_retry("I'm an AI secretary.", 'Who are you?', []))
            self.assertEqual(m._short_secretary_reply('🙂'), '🙂')
            self.assertEqual(m._short_secretary_reply('You asked how can I help you today?'), 'You asked how can I help you today?')
            self.assertEqual(m._short_secretary_reply('Hey! What can I do for you?'), 'Hey!')
            self.assertEqual(m._short_secretary_reply('I can help you move tomorrow.'), 'I can help you move tomorrow.')
            self.assertEqual(m._short_secretary_reply('  Hey!   How are you?  '), 'Hey! How are you?')
            self.assertEqual(m._short_secretary_reply('x' * 400), 'x' * 239 + '…')
            target = types.SimpleNamespace(id=17, first_name='Alice', is_bot=False)
            c = make_client(target)
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True}}, upsert=True)
            msg = _FakeMessage(command=['secretary','ask','17','Hello'], user_id=18, chat_id=18, chat_type='private')
            m._reply_to_api = AsyncMock(return_value='word ' * 100)
            await m.secretary_command(c, msg)
            self.assertEqual(m._reply_to_api.await_args.kwargs['max_tokens'], 128)
            body = msg.replies[-1][0]
            self.assertIn('AI secretary for Alice', body)
            answer = body.split('\n\n', 1)[1]
            self.assertLessEqual(len(answer), 240)
            self.assertTrue(answer.endswith('…'))

    async def test_group_mention_resolution_and_conflicting_targets(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            target = types.SimpleNamespace(id=17, first_name='Alice', is_bot=False)
            c = make_client(target)
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True}}, upsert=True)
            await m._set_enabled(-1001, True)
            m._reply_to_api = AsyncMock(return_value='Please ask Alice directly.')
            msg = _FakeMessage(command=['@alice17', 'Are', 'you', 'here?'], user_id=18)
            await m.secretary_group_message(c, msg)
            c.get_users.assert_awaited_once_with('@alice17')
            self.assertEqual(m._reply_to_api.await_count, 1)
            m._SECRETARY_SENDERS.clear(); m._SECRETARY_TARGETS.clear(); m._SECRETARY_LOOKUPS.clear()
            msg.reply_to_message = types.SimpleNamespace(from_user=types.SimpleNamespace(id=99, is_bot=False))
            await m.secretary_group_message(c, msg)
            self.assertEqual(m._reply_to_api.await_count, 1)

    async def test_private_ask_is_explicit_and_requires_target_consent(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            target = types.SimpleNamespace(id=17, first_name='Alice', is_bot=False)
            c = make_client(target)
            msg = _FakeMessage(command=['secretary','ask','@alice17','Hello'], user_id=18, chat_id=18, chat_type='private')
            m._reply_to_api = AsyncMock(return_value='Hello!')
            await m.secretary_command(c, msg)
            m._reply_to_api.assert_not_awaited()
            self.assertIn('unavailable', msg.replies[-1][0])
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True}}, upsert=True)
            await m.secretary_command(c, msg)
            self.assertEqual(m._reply_to_api.await_args.args[0], 'Hello')
            self.assertIn('AI secretary for Alice', msg.replies[-1][0])
            self.assertNotIn("I can't access", msg.replies[-1][0])

    async def test_revocation_and_reenable_cancel_inflight_reply(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            target = types.SimpleNamespace(id=17, first_name='Alice', is_bot=False)
            c = make_client(target)
            owner = _FakeMessage(command=['secretary','on'], user_id=17, chat_id=17, chat_type='private')
            await m.secretary_command(c, owner)
            msg = _FakeMessage(command=['secretary','ask','17','Hello'], user_id=18, chat_id=18, chat_type='private')
            started, release = asyncio.Event(), asyncio.Event()
            async def wait_for_model(*args, **kwargs):
                started.set(); await release.wait(); return 'Automated reply'
            m._reply_to_api = AsyncMock(side_effect=wait_for_model)
            task = asyncio.create_task(m.secretary_command(c, msg))
            await started.wait()
            owner.command=['secretary','off']; await m.secretary_command(c, owner)
            owner.command=['secretary','on']; await m.secretary_command(c, owner)
            release.set(); await task
            self.assertFalse(msg.replies)
            self.assertFalse(m._SECRETARY_BUSY)

    async def test_target_leaves_group_or_group_disables_chatbot_while_model_runs(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            target = types.SimpleNamespace(id=17, first_name='Alice', is_bot=False)
            c = make_client(target)
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True}}, upsert=True)
            await m._set_enabled(-1001, True)
            msg = _FakeMessage(command=['Hello'], user_id=18, reply_to=types.SimpleNamespace(from_user=target))
            async def disable_group(*args, **kwargs):
                await m._set_enabled(-1001, False)
                return 'Hello'
            m._reply_to_api = AsyncMock(side_effect=disable_group)
            await m.secretary_group_message(c, msg)
            self.assertFalse(msg.replies)
            m._SECRETARY_SENDERS.clear(); m._SECRETARY_TARGETS.clear()
            await m._set_enabled(-1001, True)
            count = 0
            async def member(chat_id, user_id):
                nonlocal count
                count += 1
                return types.SimpleNamespace(status=types.SimpleNamespace(value='member' if count == 1 else 'left'))
            c.get_chat_member = member
            m._reply_to_api = AsyncMock(return_value='Hello')
            await m.secretary_group_message(c, msg)
            self.assertFalse(msg.replies)

    async def test_forwarded_private_command_cannot_enable_or_send(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            msg = _FakeMessage(command=['secretary','on'], user_id=17, chat_id=17, chat_type='private')
            msg.forward_date = 1
            await m.secretary_command(None, msg)
            self.assertFalse(await m._secretary_enabled(17))
            self.assertFalse(msg.replies)

    async def test_group_skips_nonconsensual_forwarded_bot_and_disabled_chatbot(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            target = types.SimpleNamespace(id=17, first_name='Alice', is_bot=False)
            c = make_client(target)
            msg = _FakeMessage(command=['Hello'], user_id=18, reply_to=types.SimpleNamespace(from_user=target))
            m._reply_to_api = AsyncMock(return_value='Hi')
            await m.secretary_group_message(c, msg)
            await m._set_enabled(-1001, True)
            await m.secretary_group_message(c, msg)
            await m._SECRETARIES.update_one({'_id':17}, {'$set':{'enabled':True}}, upsert=True)
            msg.forward_date = 1
            await m.secretary_group_message(c, msg)
            msg.forward_date = None; msg.from_user.is_bot = True
            await m.secretary_group_message(c, msg)
            m._reply_to_api.assert_not_awaited()

    def test_secretary_preserves_simple_paragraphs(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _):
            self.assertEqual(m._short_secretary_reply('That sounds difficult.\n\n\nTake your time.', 'A serious message', limit=800),
                             'That sounds difficult.\n\nTake your time.')

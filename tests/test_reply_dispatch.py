"""Exercise reply recovery before command filters receive an update."""
import asyncio
import types
import unittest
from unittest.mock import AsyncMock, patch

from fiona_shared.reply_dispatch import install_reply_dispatch_recovery
from fiona_shared.replies import fetch_replied_message


class NewUpdate:
    def __init__(self, reply=None):
        self.message = types.SimpleNamespace(reply_to=reply)


class EditUpdate(NewUpdate):
    pass


class MessageHandler:
    pass


class EditedHandler:
    pass


class ReplyDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setup_dispatch(self, parser, fallback):
        dispatcher = types.SimpleNamespace(
            NEW_MESSAGE_UPDATES=(NewUpdate,), EDIT_MESSAGE_UPDATES=(EditUpdate,),
            update_parsers={NewUpdate: parser, EditUpdate: parser},
        )
        client = types.SimpleNamespace(dispatcher=dispatcher, get_messages=AsyncMock())
        message_type = types.SimpleNamespace(_parse=fallback)
        install_reply_dispatch_recovery(client, message_type, MessageHandler, EditedHandler)
        install_reply_dispatch_recovery(client, message_type, MessageHandler, EditedHandler)
        return client, dispatcher

    async def test_parse_failure_recovers_and_hydrates_for_all_command_handlers(self):
        original = AsyncMock(side_effect=ValueError("reply parsing failed"))
        message = types.SimpleNamespace(text="/ban", chat=types.SimpleNamespace(id=-123),
                                        reply_to_message_id=44, reply_to_message=None)
        fallback = AsyncMock(return_value=message)
        client, dispatcher = self.setup_dispatch(original, fallback)
        target = types.SimpleNamespace(from_user=types.SimpleNamespace(id=42))
        client.get_messages.return_value = target
        update = NewUpdate(types.SimpleNamespace(reply_to_peer_id=None))
        result, handler = await dispatcher.update_parsers[NewUpdate](update, {}, {})
        self.assertIs(result.reply_to_message, target)
        self.assertIs(handler, MessageHandler)
        self.assertEqual(fallback.await_args.kwargs["replies"], 0)
        client.get_messages.assert_awaited_once_with(-123, 44, replies=0)

    async def test_success_without_reply_and_cross_chat_does_not_fetch_wrong_target(self):
        parsed = types.SimpleNamespace(text="/ban", reply_to_message=None, reply_to_message_id=4,
                                       chat=types.SimpleNamespace(id=-123))
        parser = AsyncMock(return_value=(parsed, EditedHandler))
        client, dispatcher = self.setup_dispatch(parser, AsyncMock())
        update = EditUpdate(types.SimpleNamespace(reply_to_peer_id=object()))
        result, handler = await dispatcher.update_parsers[EditUpdate](update, {}, {})
        self.assertIs(result, parsed)
        self.assertIs(handler, EditedHandler)
        client.get_messages.assert_not_awaited()
        parsed.raw = types.SimpleNamespace(reply_to=update.message.reply_to)
        self.assertIsNone(await fetch_replied_message(client, parsed))
        client.get_messages.assert_not_awaited()

    async def test_raw_reply_id_survives_fallback_without_high_level_reply_metadata(self):
        parsed = types.SimpleNamespace(text="/save example", reply_to_message=None,
                                       chat=types.SimpleNamespace(id=-123))
        client, dispatcher = self.setup_dispatch(AsyncMock(side_effect=ValueError()), AsyncMock(return_value=parsed))
        target = types.SimpleNamespace(text="saved text")
        client.get_messages.return_value = target
        update = NewUpdate(types.SimpleNamespace(reply_to_msg_id=44, reply_to_peer_id=None))
        result, _ = await dispatcher.update_parsers[NewUpdate](update, {}, {})
        self.assertIs(result.reply_to_message, target)
        client.get_messages.assert_awaited_once_with(-123, 44, replies=0)

    async def test_cross_chat_header_stays_available_to_later_handlers(self):
        parsed = types.SimpleNamespace(text="/del", reply_to_message=None, reply_to_message_id=4,
                                       chat=types.SimpleNamespace(id=-123))
        client, dispatcher = self.setup_dispatch(AsyncMock(return_value=(parsed, MessageHandler)), AsyncMock())
        update = NewUpdate(types.SimpleNamespace(reply_to_msg_id=4, reply_to_peer_id=object()))
        result, _ = await dispatcher.update_parsers[NewUpdate](update, {}, {})
        self.assertIsNone(await fetch_replied_message(client, result))
        client.get_messages.assert_not_awaited()

    async def test_cross_chat_parsed_target_is_not_used_as_local_reply(self):
        parsed = types.SimpleNamespace(text="/del", reply_to_message=types.SimpleNamespace(id=4),
                                       chat=types.SimpleNamespace(id=-123))
        client, dispatcher = self.setup_dispatch(AsyncMock(return_value=(parsed, MessageHandler)), AsyncMock())
        update = NewUpdate(types.SimpleNamespace(reply_to_msg_id=4, reply_to_peer_id=object()))
        result, _ = await dispatcher.update_parsers[NewUpdate](update, {}, {})
        self.assertIsNone(await fetch_replied_message(client, result))
        client.get_messages.assert_not_awaited()

    async def test_empty_parsed_reply_is_hydrated(self):
        parsed = types.SimpleNamespace(text="/promote", reply_to_message=types.SimpleNamespace(empty=True),
                                       reply_to_message_id=44, chat=types.SimpleNamespace(id=-123))
        client, dispatcher = self.setup_dispatch(AsyncMock(return_value=(parsed, MessageHandler)), AsyncMock())
        target = types.SimpleNamespace(from_user=types.SimpleNamespace(id=9))
        client.get_messages.return_value = target
        result, _ = await dispatcher.update_parsers[NewUpdate](NewUpdate(types.SimpleNamespace()), {}, {})
        self.assertIs(result.reply_to_message, target)

    async def test_parser_timeout_retries_but_non_reply_errors_are_not_hidden(self):
        async def stalled(*args):
            await asyncio.Event().wait()
        fallback = AsyncMock(return_value=types.SimpleNamespace(text="hello", reply_to_message=None))
        client, dispatcher = self.setup_dispatch(stalled, fallback)
        with patch("fiona_shared.reply_dispatch._REPLY_PARSE_TIMEOUT", 0.01):
            result, _ = await dispatcher.update_parsers[NewUpdate](NewUpdate(object()), {}, {})
        self.assertEqual(result.text, "hello")
        client.get_messages.assert_not_awaited()

        parser = AsyncMock(side_effect=ValueError("not a reply"))
        _, dispatcher = self.setup_dispatch(parser, AsyncMock())
        with self.assertRaises(ValueError):
            await dispatcher.update_parsers[NewUpdate](NewUpdate(), {}, {})

    async def test_fetch_failure_still_dispatches_command(self):
        parsed = types.SimpleNamespace(text="/ban", reply_to_message=None, reply_to_message_id=4,
                                       chat=types.SimpleNamespace(id=-123))
        client, dispatcher = self.setup_dispatch(AsyncMock(return_value=(parsed, MessageHandler)), AsyncMock())
        client.get_messages.side_effect = RuntimeError("unavailable")
        result, handler = await dispatcher.update_parsers[NewUpdate](NewUpdate(object()), {}, {})
        self.assertIs(result, parsed)
        self.assertIs(handler, MessageHandler)
        self.assertIsNone(result.reply_to_message)


class ReplyRecoveryEdgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_nonfinite_reply_id_is_ignored(self):
        message = types.SimpleNamespace(reply_to_message_id=float("inf"), reply_to_message=None,
                                        chat=types.SimpleNamespace(id=-1))
        client = types.SimpleNamespace(get_messages=AsyncMock())
        self.assertIsNone(await fetch_replied_message(client, message))
        client.get_messages.assert_not_awaited()

    async def test_unexpected_hydration_error_still_dispatches(self):
        parsed = types.SimpleNamespace(text="/ban", reply_to_message=None,
                                       chat=types.SimpleNamespace(id=-1))
        parser = AsyncMock(return_value=(parsed, MessageHandler))
        dispatcher = types.SimpleNamespace(NEW_MESSAGE_UPDATES=(NewUpdate,), EDIT_MESSAGE_UPDATES=(),
                                           update_parsers={NewUpdate: parser})
        client = types.SimpleNamespace(dispatcher=dispatcher)
        install_reply_dispatch_recovery(client, types.SimpleNamespace(), MessageHandler, EditedHandler)
        with patch("fiona_shared.reply_dispatch.fetch_replied_message", side_effect=RuntimeError("unexpected")):
            result, handler = await dispatcher.update_parsers[NewUpdate](NewUpdate(object()), {}, {})
        self.assertIs(result, parsed)
        self.assertIs(handler, MessageHandler)

"""Consent and opt-in/privacy tests for the social and chatbot plugins."""
from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
FUN_PATH = ROOT / "waifu/aoiwaifu/plugins/fun/plugin.py"
CHATBOT_PATH = ROOT / "waifu/aoiwaifu/plugins/chatbot/plugin.py"


class _TTLCache(dict):
    def __init__(self, maxsize=0, ttl=0):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl


class _Filter:
    def __and__(self, _other):
        return self

    def __or__(self, _other):
        return self


class _Handler:
    def __init__(self, callback, filters):
        self.callback = callback
        self.filters = filters


class _ClientDecorator:
    @staticmethod
    def _decorator(filters=None, group=0):
        def decorate(function):
            registered = list(getattr(function, "handlers", []))
            registered.append((_Handler(function, filters), group))
            function.handlers = registered
            return function

        return decorate

    on_message = staticmethod(lambda filters=None, group=0: _ClientDecorator._decorator(filters, group))
    on_callback_query = staticmethod(lambda filters=None, group=0: _ClientDecorator._decorator(filters, group))


class _InlineKeyboardButton:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text = text
        self.callback_data = callback_data
        self.kwargs = kwargs


class _InlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


class _FakeCollection:
    def __init__(self):
        self.documents = {}
        self.find_count = 0

    async def find_one(self, query, projection=None):
        self.find_count += 1
        document = self.documents.get(query.get("_id"))
        return dict(document) if document is not None else None

    async def update_one(self, query, update, upsert=False):
        key = query["_id"]
        document = self.documents.get(key)
        if document is None:
            if not upsert:
                return types.SimpleNamespace(matched_count=0)
            document = {"_id": key}
            self.documents[key] = document
        document.update(update.get("$set", {}))
        return types.SimpleNamespace(matched_count=1)


class _FakeDatabase:
    def __init__(self):
        self.collections = {}

    def __getitem__(self, name):
        return self.collections.setdefault(name, _FakeCollection())


class _FakeMessage:
    def __init__(self, *, command, user_id=1, first_name="Sender", chat_id=-1001, chat_type="supergroup", reply_to=None):
        self.command = command
        self.text = " ".join(command)
        self.from_user = types.SimpleNamespace(id=user_id, first_name=first_name, is_bot=False)
        self.chat = types.SimpleNamespace(id=chat_id, type=types.SimpleNamespace(value=chat_type))
        self.reply_to_message = reply_to
        self.id = 555
        self.replies = []
        self.edits = []
        self.reply_markup = None

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        self.reply_markup = kwargs.get("reply_markup")
        return self

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))
        return self


class _FakeQuery:
    def __init__(self, message, data, user_id):
        self.message = message
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id)
        self.matches = [re.match(r"^fun:([a-f0-9]{12}):(accept|decline)$", data)]
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


class _FakeHTTPResponse:
    def raise_for_status(self):
        return None

    async def aiter_bytes(self, chunk_size=None):
        yield b'{"choices":[{"message":{"content":"<hello>"}}]}'


class _FakeHTTPStream:
    async def __aenter__(self):
        return _FakeHTTPResponse()

    async def __aexit__(self, *_args):
        return None


class _FakeHTTPClient:
    last_request = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.is_closed = False

    def stream(self, method, url, **kwargs):
        if method != "POST":
            raise AssertionError("chatbot should use POST")
        type(self).last_request = (url, kwargs)
        return _FakeHTTPStream()

    async def aclose(self):
        self.is_closed = True


class _FakeChatClient:
    me = types.SimpleNamespace(id=900, username="NyxaBot")

    async def get_chat_member(self, _chat_id, _user_id):
        return types.SimpleNamespace(status=types.SimpleNamespace(value="administrator"))


@contextmanager
def _plugin_environment(path: Path, *, chatbot=False):
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = _ClientDecorator
    pyrogram.filters = types.SimpleNamespace(
        command=lambda _commands: _Filter(),
        regex=lambda _pattern: _Filter(),
        group=_Filter(),
        private=_Filter(),
        text=_Filter(),
    )
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = object
    pyrogram_types.CallbackQuery = object
    pyrogram_types.InlineKeyboardButton = _InlineKeyboardButton
    pyrogram_types.InlineKeyboardMarkup = _InlineKeyboardMarkup
    pyrogram.types = pyrogram_types

    database = _FakeDatabase()
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.OWNER_ID = 1
    aoiwaifu.db = database
    unit = types.ModuleType("aoiwaifu.unit")
    unit.__path__ = []
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")

    async def reply_panel(message, content, **kwargs):
        return await message.reply_text(content, **kwargs)

    rich_ui.reply_panel = reply_panel
    rich_ui.rich_card = lambda title, body, emoji=None: f"{title}\n{body}"
    rich_ui.user_mention = lambda user, fallback="User": f"<user:{getattr(user, 'id', 0)}>"

    cachetools = types.ModuleType("cachetools")
    cachetools.TTLCache = _TTLCache
    stubs = {
        "pyrogram": pyrogram,
        "pyrogram.types": pyrogram_types,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit,
        "aoiwaifu.unit.rich_ui": rich_ui,
        "cachetools": cachetools,
    }
    if chatbot:
        httpx = types.ModuleType("httpx")
        httpx.AsyncClient = _FakeHTTPClient
        httpx.Timeout = lambda *_args, **_kwargs: object()

        class FakeHTTPStatusError(Exception):
            pass

        httpx.HTTPStatusError = FakeHTTPStatusError
        stubs["httpx"] = httpx
    module = types.ModuleType(f"{path.parent.name}_{'chatbot' if chatbot else 'fun'}_under_test")
    with patch.dict(sys.modules, stubs):
        if chatbot:
            with patch.dict(os.environ, {"CHATBOT_API_URL": "https://ai.example/v1/chat/completions"}):
                spec = importlib.util.spec_from_file_location(module.__name__, path)
                spec.loader.exec_module(module)
                yield module, database
        else:
            spec = importlib.util.spec_from_file_location(module.__name__, path)
            spec.loader.exec_module(module)
            yield module, database


class FunPluginTests(unittest.IsolatedAsyncioTestCase):
    async def test_hug_requires_recipient_acceptance_and_rejects_other_users(self):
        with _plugin_environment(FUN_PATH) as (module, _database):
            target = types.SimpleNamespace(id=2, first_name="Target", is_bot=False)
            message = _FakeMessage(
                command=["hug"],
                user_id=1,
                reply_to=types.SimpleNamespace(from_user=target),
            )
            await module.social_request_command(object(), message)

            self.assertEqual(len(message.replies), 1)
            self.assertIn("Accept only if you want to", message.replies[0][0])
            button = message.reply_markup.inline_keyboard[0][0]
            self.assertEqual(button.text, "Accept")
            self.assertTrue(button.callback_data.startswith("fun:"))
            token = button.callback_data.split(":")[1]
            self.assertIn(token, module._PENDING_REQUESTS)

            query = _FakeQuery(message, button.callback_data, user_id=3)
            await module.social_request_callback(None, query)
            self.assertTrue(query.answers[-1][1])
            self.assertIn(token, module._PENDING_REQUESTS)

            query = _FakeQuery(message, button.callback_data, user_id=2)
            await module.social_request_callback(None, query)
            self.assertEqual(query.answers[-1], ("Accepted 💛", False))
            self.assertNotIn(token, module._PENDING_REQUESTS)
            self.assertIn("accepted the hug", message.edits[-1][0])

            await module.shutdown()
            self.assertEqual(len(module._PENDING_REQUESTS), 0)


class ChatbotPluginTests(unittest.IsolatedAsyncioTestCase):
    async def test_reply_is_escaped_and_fits_telegram_utf16_limit(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (module, _database):
            escaped = module._escape_reply_text("<" * 2000 + "😀" * 1500 + "&")
            self.assertLessEqual(
                len(escaped.encode("utf-16-le")) // 2,
                module._MAX_REPLY_TELEGRAM_UTF16_UNITS,
            )
            self.assertTrue(escaped.endswith("…"))
            self.assertNotIn("<", escaped)
            self.assertNotIn("&<", escaped)
            self.assertIn("&lt;", escaped)
            self.assertNotIn("\ud800", module._escape_reply_text("ok\ud800"))

    async def test_provider_response_body_is_bounded(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (module, _database):
            with patch.object(module, "_MAX_PROVIDER_RESPONSE_BYTES", 8):
                with self.assertRaisesRegex(ValueError, "size limit"):
                    await module._reply_to_api("small prompt")
            await module.shutdown()

    async def test_shutdown_cancels_inflight_request_and_startup_reopens_plugin(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (module, _database):
            started = asyncio.Event()

            class BlockingResponse:
                def raise_for_status(self):
                    return None

                async def aiter_bytes(self, chunk_size=None):
                    started.set()
                    await asyncio.Event().wait()
                    yield b"never reached"

            class BlockingStream:
                async def __aenter__(self):
                    return BlockingResponse()

                async def __aexit__(self, *_args):
                    return None

            class BlockingHTTPClient(_FakeHTTPClient):
                def stream(self, _method, _url, **_kwargs):
                    return BlockingStream()

            client = BlockingHTTPClient()
            module._HTTP = client
            request = _FakeMessage(command=["ask", "wait"], user_id=3)
            task = asyncio.create_task(module._answer(request, "wait"))
            await asyncio.wait_for(started.wait(), timeout=1)
            self.assertIn(task, module._ACTIVE_REQUESTS)

            await module.shutdown()
            self.assertTrue(task.cancelled())
            self.assertTrue(client.is_closed)
            self.assertFalse(module._BUSY)
            self.assertTrue(module._SHUTTING_DOWN)

            await module.startup()
            self.assertFalse(module._SHUTTING_DOWN)

    async def test_group_admin_must_opt_in_and_prompt_is_sent_without_history(self):
        _FakeHTTPClient.last_request = None
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (module, database):
            client = _FakeChatClient()
            disabled = _FakeMessage(command=["ask", "hello"], user_id=2, chat_id=-1002)
            await module.chatbot_ask_command(client, disabled)
            self.assertIn("must turn on", disabled.replies[-1][0])
            self.assertIsNone(_FakeHTTPClient.last_request)

            settings = _FakeMessage(command=["chatbot", "on"], user_id=2, chat_id=-1002)
            await module.chatbot_settings_command(client, settings)
            self.assertTrue(database["chatbot_settings"].documents[-1002]["enabled"])

            question = _FakeMessage(command=["ask", "Can", "you", "help?"], user_id=2, chat_id=-1002)
            await module.chatbot_ask_command(client, question)
            url, request = _FakeHTTPClient.last_request
            self.assertEqual(url, "https://ai.example/v1/chat/completions")
            self.assertEqual(
                request["json"]["messages"],
                [
                    {"role": "system", "content": module._SYSTEM_PROMPT},
                    {"role": "user", "content": "Can you help?"},
                ],
            )
            self.assertEqual(database["chatbot_settings"].find_count, 1)
            reply_prompt = _FakeMessage(command=["ask"], reply_to=types.SimpleNamespace(text="Explain this sentence"))
            self.assertEqual(module._ask_prompt(reply_prompt), "Explain this sentence")
            self.assertEqual(question.replies[-1][0], "&lt;hello&gt;")
            self.assertEqual(question.replies[-1][1]["parse_mode"], "html")

            stop = _FakeMessage(command=["chatbot", "off"], user_id=2, chat_id=-1002)
            await module.chatbot_settings_command(client, stop)
            self.assertFalse(database["chatbot_settings"].documents[-1002]["enabled"])
            self.assertIn("Group setting: <code>off</code>", stop.replies[-1][0])
            self.assertFalse(await module._enabled(-1002))
            self.assertEqual(database["chatbot_settings"].find_count, 1)

            http_client = module._HTTP
            await module.shutdown()
            self.assertTrue(http_client.is_closed)
            self.assertFalse(module._BUSY)


if __name__ == "__main__":
    unittest.main()

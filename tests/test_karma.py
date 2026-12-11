"""Handler tests for Nyxa's group karma commands and exact-match vote messages."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "waifu/aoiwaifu/plugins/karma/plugin.py"


class _Filter:
    def __and__(self, other):
        return self


class _FakeApp:
    def __init__(self):
        self.handlers = []


class _FakeHandler:
    def __init__(self, callback, filters):
        self.callback = callback
        self.filters = filters


class _FakeClient:
    def _decorator(filters=None, group=0):
        def decorate(function):
            registered = list(getattr(function, "handlers", []))
            registered.append((_FakeHandler(function, filters), group))
            function.handlers = registered
            return function

        return decorate

    on_message = staticmethod(_decorator)
    on_callback_query = staticmethod(_decorator)


class _FakeStore(types.ModuleType):
    def __init__(self):
        super().__init__("aoiwaifu.unit.karma_store")
        self.score = 0
        self.scores = []
        self.vote_result = {"changed": True, "previous_vote": None, "vote": 1}
        self.get_calls = []
        self.top_calls = []
        self.vote_calls = []

    async def get_karma(self, **kwargs):
        self.get_calls.append(kwargs)
        return self.score

    async def top_karma(self, **kwargs):
        self.top_calls.append(kwargs)
        return list(self.scores)

    async def apply_vote(self, **kwargs):
        self.vote_calls.append(kwargs)
        return dict(self.vote_result)


class _FakeMessage:
    def __init__(self, *, text=None, command=None, user_id=12, first_name="Voter", target=None, target_id=None, target_name="Target", target_is_bot=False, chat_id=-10042, chat_type="supergroup", reply_id=None):
        self.text = text
        self.command = command or []
        self.chat = types.SimpleNamespace(id=chat_id, type=types.SimpleNamespace(value=chat_type))
        self.from_user = types.SimpleNamespace(id=user_id, first_name=first_name, is_bot=False)
        self.reply_to_message = None
        self.reply_to_message_id = reply_id
        self.reply_to = None
        if target is not None or target_id is not None:
            target_user = target or types.SimpleNamespace(id=target_id, first_name=target_name, is_bot=target_is_bot)
            self.reply_to_message = types.SimpleNamespace(from_user=target_user)
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return self


class _FakeReplyClient:
    def __init__(self, target):
        self.target = target
        self.calls = []

    async def get_messages(self, chat_id, message_id, *, replies):
        self.calls.append((chat_id, message_id, replies))
        return types.SimpleNamespace(from_user=self.target)


def _load_module():
    fake_app = _FakeApp()
    store = _FakeStore()
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = _FakeClient
    pyrogram.filters = types.SimpleNamespace(
        command=lambda command: _Filter(),
        regex=lambda pattern: _Filter(),
        group=_Filter(),
        text=_Filter(),
    )
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = object
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.app = fake_app
    unit = types.ModuleType("aoiwaifu.unit")
    unit.__path__ = []
    unit.karma_store = store
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")

    async def reply_panel(message, content, **kwargs):
        return await message.reply_text(content, **kwargs)

    rich_ui.reply_panel = reply_panel
    rich_ui.rich_card = lambda title, body, emoji=None: f"{title}\n{body}"
    rich_ui.rich_table = lambda headers, rows: f"{headers!r} {rows!r}"
    rich_ui.user_mention = lambda user: f"<user:{user.id}>"

    stubs = {
        "pyrogram": pyrogram,
        "pyrogram.types": pyrogram_types,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit,
        "aoiwaifu.unit.karma_store": store,
        "aoiwaifu.unit.rich_ui": rich_ui,
    }
    module = types.ModuleType("karma_handler_under_test")
    with patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location(module.__name__, MODULE_PATH)
        spec.loader.exec_module(module)
    return module, fake_app, store


class KarmaHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_vote_vocabulary_is_exact_and_directional(self):
        module, _, _ = _load_module()
        for token in ("+", "++", "+1", "👍", "Thanks", "thank you", "ty"):
            self.assertEqual(module._vote_value(token), 1)
        for token in ("-", "--", "-1", "👎"):
            self.assertEqual(module._vote_value(token), -1)
        for token in ("thanks a lot", "+1 for you", "", None):
            self.assertIsNone(module._vote_value(token))

    async def test_karma_command_defaults_to_the_sender_or_uses_a_reply(self):
        module, _, store = _load_module()
        store.score = 8
        self_message = _FakeMessage(command=["karma"], user_id=5)
        await module.karma_command(None, self_message)
        self.assertEqual(store.get_calls[-1], {"chat_id": -10042, "user_id": 5})
        self.assertIn("+8", self_message.replies[-1][0])

        target = types.SimpleNamespace(id=9, first_name="Member", is_bot=False)
        reply_message = _FakeMessage(command=["karma"], user_id=5, target=target)
        await module.karma_command(None, reply_message)
        self.assertEqual(store.get_calls[-1]["user_id"], 9)

        reply_id_message = _FakeMessage(command=["karma"], user_id=5, reply_id=88)
        reply_client = _FakeReplyClient(target)
        await module.karma_command(reply_client, reply_id_message)
        self.assertEqual(reply_client.calls, [(-10042, 88, 0)])
        self.assertEqual(store.get_calls[-1]["user_id"], 9)

    async def test_topkarma_renders_a_group_scoped_table(self):
        module, _, store = _load_module()
        store.scores = [{"user_id": 14, "name": "A & B", "karma": 3}]
        message = _FakeMessage(command=["topkarma"])
        await module.top_karma_command(None, message)
        self.assertEqual(store.top_calls, [{"chat_id": -10042, "limit": 10}])
        self.assertIn("A &amp; B", message.replies[-1][0])
        self.assertIn("tg://user?id=14", message.replies[-1][0])

    async def test_positive_and_negative_reply_messages_replace_the_vote(self):
        module, _, store = _load_module()
        target = types.SimpleNamespace(id=21, first_name="Target", is_bot=False)
        positive = _FakeMessage(text="++", user_id=12, target=target)
        await module.karma_vote_handler(None, positive)
        self.assertEqual(store.vote_calls[-1]["vote"], 1)
        self.assertEqual(store.vote_calls[-1]["target_id"], 21)

        store.vote_result = {"changed": True, "previous_vote": 1, "vote": -1}
        negative = _FakeMessage(text="-1", user_id=12, target=target)
        await module.karma_vote_handler(None, negative)
        self.assertEqual(store.vote_calls[-1]["vote"], -1)
        self.assertIn("−1", negative.replies[-1][0])

        id_only = _FakeMessage(text="++", user_id=12, reply_id=91)
        reply_client = _FakeReplyClient(target)
        await module.karma_vote_handler(reply_client, id_only)
        self.assertEqual(reply_client.calls, [(-10042, 91, 0)])
        self.assertEqual(store.vote_calls[-1]["target_id"], 21)

    async def test_self_vote_anonymous_sender_and_bot_target_are_ignored_safely(self):
        module, _, store = _load_module()
        self_vote = _FakeMessage(text="+1", user_id=12, target_id=12)
        await module.karma_vote_handler(None, self_vote)
        self.assertEqual(store.vote_calls, [])
        self.assertIn("own karma", self_vote.replies[-1][0])

        bot_target = _FakeMessage(text="👍", user_id=12, target_id=44, target_is_bot=True)
        await module.karma_vote_handler(None, bot_target)
        self.assertEqual(store.vote_calls, [])

        anonymous = _FakeMessage(text="thanks", user_id=12)
        anonymous.from_user = None
        anonymous.reply_to_message = types.SimpleNamespace(
            from_user=types.SimpleNamespace(id=77, first_name="Member", is_bot=False)
        )
        await module.karma_vote_handler(None, anonymous)
        self.assertEqual(store.vote_calls, [])

    async def test_repeated_vote_returns_no_extra_score(self):
        module, _, store = _load_module()
        store.vote_result = {"changed": False, "previous_vote": 1, "vote": 1}
        target = types.SimpleNamespace(id=21, first_name="Target", is_bot=False)
        message = _FakeMessage(text="+", user_id=12, target=target)
        await module.karma_vote_handler(None, message)
        self.assertIn("already cast", message.replies[-1][0])


if __name__ == "__main__":
    unittest.main()

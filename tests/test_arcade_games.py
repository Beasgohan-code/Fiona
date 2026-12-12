"""Wallet-safety and callback tests for trivia and casino-style mini-games."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LOGIC_PATH = ROOT / "waifu/aoiwaifu/unit/word_game_logic.py"
HANDLER_PATH = ROOT / "waifu/aoiwaifu/plugins/arcade/plugin.py"


def _load_logic():
    spec = importlib.util.spec_from_file_location("arcade_logic_under_test", LOGIC_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _TTLCache(dict):
    def __init__(self, maxsize=0, ttl=0):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl

    def __setitem__(self, key, value):
        if key not in self and self.maxsize and len(self) >= self.maxsize:
            self.pop(next(iter(self)))
        super().__setitem__(key, value)


class _Filter:
    def __and__(self, other):
        return self


class _FakeApp:
    def __init__(self):
        self.message_handlers = []
        self.callback_handlers = []


class _FakeHandler:
    def __init__(self, callback, filters):
        self.callback = callback
        self.filters = filters


class _DecoratorClient:
    def _decorator(filters=None, group=0):
        def decorate(function):
            registered = list(getattr(function, "handlers", []))
            registered.append((_FakeHandler(function, filters), group))
            function.handlers = registered
            return function

        return decorate

    on_message = staticmethod(_decorator)
    on_callback_query = staticmethod(_decorator)


class _FakeCollection:
    def __init__(self, balances=None):
        self.users = {
            int(user_id): {"id": int(user_id), "balance": int(balance)}
            for user_id, balance in (balances or {}).items()
        }

    @staticmethod
    def _condition(document, key, condition):
        value = document.get(key)
        if isinstance(condition, dict):
            for operator, expected in condition.items():
                if operator == "$gte" and not (value is not None and value >= expected):
                    return False
                if operator == "$lte" and not (value is not None and value <= expected):
                    return False
                if operator == "$exists" and ((key in document) != bool(expected)):
                    return False
            return True
        return value == condition

    def _matches(self, user_id, query):
        document = self.users.get(int(user_id), {})
        for key, condition in query.items():
            if key == "$or":
                if not any(self._matches(user_id, option) for option in condition):
                    return False
            elif not self._condition(document, key, condition):
                return False
        return True

    async def update_one(self, query, update, upsert=False):
        user_id = int(query["id"])
        document = self.users.get(user_id)
        if document is None:
            if not upsert:
                return types.SimpleNamespace(matched_count=0, upserted_id=None)
            document = {"id": user_id}
            self.users[user_id] = document
            for key, value in update.get("$setOnInsert", {}).items():
                document.setdefault(key, value)
        for key, value in update.get("$set", {}).items():
            document[key] = value
        for key, value in update.get("$inc", {}).items():
            document[key] = int(document.get(key, 0) or 0) + int(value)
        for key in update.get("$unset", {}):
            document.pop(key, None)
        return types.SimpleNamespace(matched_count=1, upserted_id=None)

    async def find_one(self, query, projection=None):
        document = self.users.get(int(query["id"]))
        if document is None:
            return None
        if projection is None:
            return dict(document)
        return {key: document[key] for key, include in projection.items() if include and key in document}

    async def find_one_and_update(self, query, update, return_document=None):
        user_id = int(query["id"])
        if not self._matches(user_id, query):
            return None
        document = self.users[user_id]
        for key, value in update.get("$set", {}).items():
            document[key] = value
        for key, value in update.get("$inc", {}).items():
            document[key] = int(document.get(key, 0) or 0) + int(value)
        for key in update.get("$unset", {}):
            document.pop(key, None)
        return dict(document)


class _FakeMessage:
    def __init__(self, *, command, user_id=7, first_name="Player", chat_id=-1007):
        self.command = command
        self.from_user = types.SimpleNamespace(id=user_id, first_name=first_name, is_bot=False)
        self.chat = types.SimpleNamespace(id=chat_id)
        self.replies = []
        self.edits = []
        self.reply_markup = None

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        self.reply_markup = kwargs.get("reply_markup")
        return self


class _FakeQuery:
    def __init__(self, message, data, user_id=7, first_name="Player"):
        self.message = message
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id, first_name=first_name)
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


class _FakeClient:
    def __init__(self, *, dice_value=3, dice_error=None):
        self.dice_value = dice_value
        self.dice_error = dice_error
        self.dice_calls = []

    async def send_dice(self, chat_id, emoji):
        self.dice_calls.append((chat_id, emoji))
        if self.dice_error:
            raise self.dice_error
        return types.SimpleNamespace(dice=types.SimpleNamespace(value=self.dice_value, emoji=emoji))


@contextmanager
def _load_handler(balances=None):
    logic = _load_logic()
    fake_app = _FakeApp()
    collection = _FakeCollection(balances)

    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = _DecoratorClient
    pyrogram.filters = types.SimpleNamespace(
        command=lambda commands: _Filter(),
        regex=lambda pattern: _Filter(),
    )
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.CallbackQuery = object
    pyrogram_types.InlineKeyboardMarkup = lambda buttons: types.SimpleNamespace(inline_keyboard=buttons)
    pyrogram_types.Message = object
    pyrogram.types = pyrogram_types

    pymongo = types.ModuleType("pymongo")
    pymongo.ReturnDocument = types.SimpleNamespace(AFTER="after")
    cachetools = types.ModuleType("cachetools")
    cachetools.TTLCache = _TTLCache

    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")

    async def fake_reply_panel(message, content, **kwargs):
        return await message.reply_text(content, **kwargs)

    async def fake_reply_notice(message, content, **kwargs):
        return await message.reply_text(content, **kwargs)

    async def fake_edit_panel(message, content, reply_markup=None):
        message.edits.append((content, reply_markup))
        return True

    rich_ui.edit_panel = fake_edit_panel
    rich_ui.premium_button = lambda text, **kwargs: types.SimpleNamespace(text=text, **kwargs)
    rich_ui.reply_notice = fake_reply_notice
    rich_ui.reply_panel = fake_reply_panel
    rich_ui.rich_card = lambda title, body, emoji=None: f"{title}\n{body}"
    rich_ui.rich_quote = lambda body: body
    rich_ui.rich_table = lambda headers, rows: repr((headers, rows))
    rich_ui.sans_bold = lambda text: text

    owner_alert = types.ModuleType("aoiwaifu.unit.owner_alert")

    async def fake_owner_alert(*_args, **_kwargs):
        return False

    owner_alert.notify_owner_alert = fake_owner_alert

    async def not_blocklisted(_user_id):
        return False

    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.app = fake_app
    aoiwaifu.user_collection = collection
    admin = types.ModuleType("aoiwaifu.admin")
    admin.__path__ = []
    blocklist = types.ModuleType("aoiwaifu.admin.blocklist")
    blocklist.is_user_blocklisted = not_blocklisted
    unit = types.ModuleType("aoiwaifu.unit")
    unit.__path__ = []
    unit.rich_ui = rich_ui
    unit.word_game_logic = logic

    stubs = {
        "pyrogram": pyrogram,
        "pyrogram.types": pyrogram_types,
        "pymongo": pymongo,
        "cachetools": cachetools,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.admin": admin,
        "aoiwaifu.admin.blocklist": blocklist,
        "aoiwaifu.unit": unit,
        "aoiwaifu.unit.rich_ui": rich_ui,
        "aoiwaifu.unit.owner_alert": owner_alert,
        "aoiwaifu.unit.word_game_logic": logic,
    }
    module = types.ModuleType("arcade_handler_under_test")
    with patch.dict(sys.modules, stubs):
        exec(compile(HANDLER_PATH.read_text(encoding="utf-8"), str(HANDLER_PATH), "exec"), module.__dict__)
        yield module, fake_app, collection


class ArcadeGameTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_game_state_and_lock_pools_are_bounded(self):
        with _load_handler() as (module, _app, _collection):
            self.assertEqual(module._TRIVIA_GAMES.maxsize, module._MAX_ACTIVE_TRIVIA_GAMES)
            self.assertEqual(module._TRIVIA_RECENT.maxsize, 4096)
            self.assertEqual(module._GAME_COOLDOWNS.maxsize, 50_000)
            self.assertEqual(len(module._USER_LOCKS), module._LOCK_STRIPES)
            self.assertEqual(len(module._TRIVIA_LOCKS), module._LOCK_STRIPES)
            self.assertIs(module._user_lock(7), module._user_lock(7))

    async def test_stakes_are_positive_and_bounded(self):
        with _load_handler({7: 900}) as (module, _app, _collection):
            self.assertEqual(module._parse_stake("25"), 25)
            self.assertEqual(module._parse_stake("*", 900), 900)
            self.assertEqual(module._parse_stake("*", 500_000), module.MAX_BET)
            self.assertIsNone(module._parse_stake("0"))
            self.assertIsNone(module._parse_stake("-4"))
            self.assertIsNone(module._parse_stake("100001"))

    async def test_successful_dice_wager_debits_then_pays_twice_the_stake(self):
        with _load_handler({7: 1_000}) as (module, _app, collection):
            message = _FakeMessage(command=["basket", "100"])
            await module.dice_wager_command(_FakeClient(dice_value=3), message)
            self.assertEqual(collection.users[7]["balance"], 1_100)
            self.assertIn("+200 coins", message.replies[-1][0])
            self.assertIn("Stake: <code>100</code>", message.replies[-1][0])

    async def test_losing_wager_keeps_only_the_stake_debit(self):
        with _load_handler({7: 1_000}) as (module, _app, collection):
            message = _FakeMessage(command=["dart", "250"])
            await module.dice_wager_command(_FakeClient(dice_value=2), message)
            self.assertEqual(collection.users[7]["balance"], 750)
            self.assertIn("lost <code>250 coins", message.replies[-1][0])

    async def test_failed_dice_roll_refunds_stake(self):
        with _load_handler({7: 1_000}) as (module, _app, collection):
            message = _FakeMessage(command=["bowl", "300"])
            client = _FakeClient(dice_error=RuntimeError("Telegram down"))
            await module.dice_wager_command(client, message)
            self.assertEqual(collection.users[7]["balance"], 1_000)
            self.assertIn("stake was refunded", message.replies[-1][0])
            self.assertNotIn((7, "bowl"), module._GAME_COOLDOWNS)

    async def test_trivia_awards_once_and_rejects_other_players(self):
        with _load_handler({7: 100, 9: 50}) as (module, _app, collection):
            message = _FakeMessage(command=["trivia"])
            await module.trivia_command(None, message)
            game_id, game = next(iter(module._TRIVIA_GAMES.items()))

            stranger = _FakeQuery(message, f"arcade:trivia:{game_id}:{game['answer_index']}", user_id=9)
            await module.trivia_callback(None, stranger)
            self.assertEqual(collection.users[7]["balance"], 100)
            self.assertTrue(stranger.answers[0][1])

            answer = _FakeQuery(message, f"arcade:trivia:{game_id}:{game['answer_index']}")
            await module.trivia_callback(None, answer)
            self.assertEqual(collection.users[7]["balance"], 600)
            self.assertIn("+500 coins", message.edits[-1][0])

            replay = _FakeQuery(message, f"arcade:trivia:{game_id}:{game['answer_index']}")
            await module.trivia_callback(None, replay)
            self.assertEqual(collection.users[7]["balance"], 600)
            self.assertIn("already been answered", replay.answers[0][0])

    async def test_trivia_cooldown_is_persisted_between_calls(self):
        with _load_handler({7: 100}) as (module, _app, _collection):
            first = _FakeMessage(command=["trivia"])
            await module.trivia_command(None, first)
            second = _FakeMessage(command=["trivia"])
            await module.trivia_command(None, second)
            self.assertIn("cooldown", second.replies[-1][0].lower())
            self.assertEqual(len(module._TRIVIA_GAMES), 1)


if __name__ == "__main__":
    unittest.main()

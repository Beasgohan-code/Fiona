"""Mechanics, command coverage, and chat-flow tests for Nyxa's word and XO games."""
from __future__ import annotations

import importlib.util
import random
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LOGIC_PATH = ROOT / "waifu/aoiwaifu/unit/word_game_logic.py"
HANDLER_PATH = ROOT / "waifu/aoiwaifu/plugins/wordgame/plugin.py"


class _TTLCache(dict):
    def __init__(self, maxsize=0, ttl=0):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl

    def __setitem__(self, key, value):
        if key not in self and self.maxsize and len(self) >= self.maxsize:
            self.pop(next(iter(self)))
        super().__setitem__(key, value)


def _load_logic():
    spec = importlib.util.spec_from_file_location("word_game_logic_under_test", LOGIC_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Filter:
    def __and__(self, other):
        return self


class FakeInlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


class _FakeApp:
    def __init__(self):
        self.decorated_handlers = []
        self.callback_handlers = []
        self.added_handlers = []

    def add_handler(self, handler, group=0):
        self.added_handlers.append((handler, group))


class _FakeHandler:
    def __init__(self, callback, filters):
        self.callback = callback
        self.filters = filters


class _FakeClient:
    @staticmethod
    def _decorator(handler_type, filters=None, group=0):
        def decorate(function):
            registered = list(getattr(function, "handlers", []))
            registered.append((handler_type(function, filters), group))
            function.handlers = registered
            return function

        return decorate

    on_message = staticmethod(lambda filters=None, group=0: _FakeClient._decorator(_FakeHandler, filters, group))
    on_callback_query = staticmethod(lambda filters=None, group=0: _FakeClient._decorator(_FakeHandler, filters, group))


@contextmanager
def _load_wordgame():
    logic = _load_logic()
    fake_app = _FakeApp()

    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = _FakeClient
    pyrogram.enums = types.ModuleType("pyrogram.enums")
    pyrogram.enums.ParseMode = types.SimpleNamespace(HTML="HTML")
    pyrogram.filters = types.SimpleNamespace(
        command=lambda commands: _Filter(),
        regex=lambda pattern: _Filter(),
        group=_Filter(),
        text=_Filter(),
    )

    handlers = types.ModuleType("pyrogram.handlers")

    class FakeMessageHandler:
        def __init__(self, callback, filters):
            self.callback = callback
            self.filters = filters

    handlers.MessageHandler = FakeMessageHandler
    types_module = types.ModuleType("pyrogram.types")
    types_module.Message = object
    types_module.CallbackQuery = object
    types_module.InlineKeyboardMarkup = FakeInlineKeyboardMarkup
    pyrogram.handlers = handlers
    pyrogram.types = types_module

    cachetools = types.ModuleType("cachetools")
    cachetools.TTLCache = _TTLCache
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.app = fake_app
    unit = types.ModuleType("aoiwaifu.unit")
    unit.__path__ = []
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")

    async def fake_reply_panel(message, content, **kwargs):
        return await message.reply_text(content, parse_mode="HTML", **kwargs)

    async def fake_edit_panel(message, content, reply_markup=None):
        message.edits.append((content, reply_markup))
        return True

    def fake_premium_button(text, emoji=None, **kwargs):
        return types.SimpleNamespace(text=text, emoji=emoji, **kwargs)

    rich_ui.edit_panel = fake_edit_panel
    rich_ui.pe = lambda key, custom_fallback=None: f"<emoji key='{key}'>{custom_fallback or key}</emoji>"
    rich_ui.premium_button = fake_premium_button
    rich_ui.rich_card = lambda title, body, emoji=None: f"<h4>{emoji or ''} {title}</h4>\\n{body}"
    rich_ui.rich_table = lambda headers, rows: "TABLE " + repr((headers, rows))
    rich_ui.sans_bold = lambda text: text
    rich_ui.reply_panel = fake_reply_panel
    unit.rich_ui = rich_ui

    stubs = {
        "pyrogram": pyrogram,
        "pyrogram.enums": pyrogram.enums,
        "pyrogram.handlers": handlers,
        "pyrogram.types": types_module,
        "cachetools": cachetools,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit,
        "aoiwaifu.unit.rich_ui": rich_ui,
        "aoiwaifu.unit.word_game_logic": logic,
    }
    module = types.ModuleType("wordgame_handler_under_test")
    source = HANDLER_PATH.read_text(encoding="utf-8")
    with patch.dict(sys.modules, stubs):
        exec(compile(source, str(HANDLER_PATH), "exec"), module.__dict__)
        yield module, fake_app


class _FakeMessage:
    def __init__(
        self,
        *,
        chat_id=42,
        chat_type="supergroup",
        user_id=7,
        first_name="Player",
        text=None,
        command=None,
        is_bot=False,
    ):
        self.chat = types.SimpleNamespace(
            id=chat_id,
            type=types.SimpleNamespace(value=chat_type),
        )
        self.from_user = types.SimpleNamespace(
            id=user_id,
            first_name=first_name,
            is_bot=is_bot,
        )
        self.text = text
        self.command = command
        self.id = 101
        self.replies = []
        self.edits = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


class _FakeCallbackQuery:
    def __init__(self, message, data, *, user_id, first_name="Player"):
        self.message = message
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id, first_name=first_name)
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))


class WordGameLogicTests(unittest.TestCase):
    def setUp(self):
        self.logic = _load_logic()

    def test_normalizes_case_unicode_whitespace_and_punctuation(self):
        self.assertEqual(self.logic.normalize_guess("  Ａ-PpLe!  "), "apple")
        self.assertEqual(self.logic.normalize_guess(None), "")
        self.assertTrue(self.logic.is_reserved_answer("Scores!!"))
        self.assertFalse(self.logic.is_reserved_answer("apple"))

    def test_scrambles_preserve_letters_without_leaving_answer_unchanged(self):
        rng = random.Random(42)
        for word, _ in self.logic.WORD_BANK:
            scrambled = self.logic.scramble_word(word, rng)
            self.assertCountEqual(scrambled, word)
            self.assertNotEqual(scrambled.casefold(), word.casefold())

    def test_round_deadline_is_explicit_and_testable(self):
        round_state = self.logic.new_round(random.Random(9), now=50)
        self.assertIn(round_state["answer"], {word for word, _ in self.logic.WORD_BANK})
        self.assertEqual(round_state["expires_at"], 50 + self.logic.WORDGAME_ROUND_SECONDS)
        self.assertFalse(self.logic.round_expired(round_state, now=139.99))
        self.assertTrue(self.logic.round_expired(round_state, now=140))
        self.assertFalse(round_state["hint_used"])

    def test_xo_detects_wins_draws_and_invalid_boards(self):
        self.assertEqual(self.logic.xo_result(["X", "X", "X", "O", None, "O", None, None, None]), "X")
        self.assertEqual(self.logic.xo_result(["X", "O", "X", "X", "O", "O", "O", "X", "X"]), "draw")
        self.assertIsNone(self.logic.xo_result(["X", "O", None, None, "X", "O", None, None, None]))
        with self.assertRaises(ValueError):
            self.logic.xo_result(["X"])


class WordGameHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_rounds_and_lock_pool_have_fixed_capacity(self):
        with _load_wordgame() as (module, _fake_app):
            self.assertEqual(module._ACTIVE_ROUNDS.maxsize, module._MAX_TRACKED_CHATS)
            self.assertEqual(module._XO_GAMES.maxsize, module._MAX_TRACKED_CHATS)
            self.assertEqual(module._SCORES.maxsize, module._MAX_SCORE_ROWS)
            self.assertEqual(len(module._CHAT_LOCKS), module._LOCK_STRIPES)
            self.assertIs(module._chat_lock(42), module._chat_lock(42))

    async def test_one_group_command_starts_round_accepts_text_and_keeps_score(self):
        with _load_wordgame() as (module, fake_app):
            def fixed_round(_rng, now):
                return {
                    "answer": "apple",
                    "scrambled": "paple",
                    "clue": "A crisp fruit.",
                    "hint_used": False,
                    "expires_at": now + 90,
                }

            module.new_round = fixed_round
            self.assertEqual(len(module.wordgame_command.handlers), 1)
            self.assertIs(module.wordgame_command.handlers[0][0].callback, module.wordgame_command)
            self.assertEqual(len(module.handle_xo_callback.handlers), 1)
            self.assertIs(module.handle_xo_callback.handlers[0][0].callback, module.handle_xo_callback)
            self.assertEqual(len(module.handle_wordgame_guess.handlers), 1)
            self.assertIs(module.handle_wordgame_guess.handlers[0][0].callback, module.handle_wordgame_guess)
            self.assertEqual(module.handle_wordgame_guess.handlers[0][1], 2)

            start = _FakeMessage(command=["wordgame"])
            await module.wordgame_command(None, start)
            self.assertIn("Unscramble", start.replies[0][0])
            self.assertEqual(start.replies[0][1]["parse_mode"], "HTML")
            self.assertIn(42, module._ACTIVE_ROUNDS)

            wrong_guess = _FakeMessage(text="banana")
            await module.handle_wordgame_guess(None, wrong_guess)
            self.assertEqual(wrong_guess.replies, [])
            self.assertIn(42, module._ACTIVE_ROUNDS)

            winner = _FakeMessage(text="Apple!", user_id=19, first_name="A & B")
            await module.handle_wordgame_guess(None, winner)
            self.assertNotIn(42, module._ACTIVE_ROUNDS)
            self.assertEqual(module._SCORES[(42, 19)]["points"], 1)
            self.assertIn("A &amp; B", winner.replies[0][0])

            scores = _FakeMessage(command=["wordgame", "scores"])
            await module.wordgame_command(None, scores)
            self.assertIn("A &amp; B", scores.replies[0][0])
            self.assertIn("<code>1</code>", scores.replies[0][0])

            # A correct answer sent after the round is closed cannot score twice.
            replay = _FakeMessage(text="apple", user_id=19, first_name="A & B")
            await module.handle_wordgame_guess(None, replay)
            self.assertEqual(replay.replies, [])
            self.assertEqual(module._SCORES[(42, 19)]["points"], 1)

    async def test_xo_lobby_enforces_turns_wins_and_allows_rematch(self):
        with _load_wordgame() as (module, _fake_app):
            lobby = _FakeMessage(command=["wordgame", "xo"], user_id=7, first_name="Alice")
            await module.wordgame_command(None, lobby)
            game = module._XO_GAMES[42]
            game_id = game["id"]
            self.assertEqual(game["status"], "waiting")
            self.assertIn("XO", lobby.replies[0][0])

            lobby_keyboard = lobby.replies[0][1]["reply_markup"].inline_keyboard
            join_button = lobby_keyboard[0][0]
            self.assertEqual(join_button.text, "Join as O")
            self.assertEqual(join_button.emoji, "WHITE_CIRCLE")

            def callback(action, user_id, first_name="Player"):
                return _FakeCallbackQuery(
                    lobby,
                    f"wordgame:xo:{game_id}:{action}",
                    user_id=user_id,
                    first_name=first_name,
                )

            join = callback("join", 19, "Bob")
            await module.handle_xo_callback(None, join)
            self.assertEqual(game["status"], "playing")
            self.assertEqual(game["o_id"], 19)

            wrong_turn = callback("move:0", 19, "Bob")
            await module.handle_xo_callback(None, wrong_turn)
            self.assertEqual(wrong_turn.answers, [("It's the other player's turn.", True)])
            self.assertIsNone(game["board"][0])

            for action, user_id in (
                ("move:0", 7),
                ("move:3", 19),
                ("move:1", 7),
                ("move:4", 19),
                ("move:2", 7),
            ):
                await module.handle_xo_callback(None, callback(action, user_id))

            self.assertEqual(game["status"], "finished")
            self.assertEqual(game["winner"], "X")
            self.assertIn("wins!", lobby.edits[-1][0])
            rematch_data = lobby.edits[-1][1].inline_keyboard[0][0].callback_data
            self.assertTrue(rematch_data.endswith(":new"))

            rematch = _FakeCallbackQuery(lobby, rematch_data, user_id=19, first_name="Bob")
            await module.handle_xo_callback(None, rematch)
            next_game = module._XO_GAMES[42]
            self.assertEqual(next_game["status"], "waiting")
            self.assertEqual(next_game["x_id"], 19)


class WordGameCommandRegistryTests(unittest.TestCase):
    def test_command_names_and_group_menu_have_no_duplicate_entry(self):
        from unified_commands import ADMIN_COMMANDS, GROUP_COMMANDS, PRIVATE_COMMANDS
        from tests.test_merged_commands import WAIFU, commands_in_tree

        registered = commands_in_tree(WAIFU, is_music=False)
        self.assertEqual(len(registered["wordgame"]), 1)
        self.assertEqual([name for name, _ in PRIVATE_COMMANDS].count("wordgame"), 0)
        self.assertEqual([name for name, _ in GROUP_COMMANDS].count("wordgame"), 1)
        # The admin scope intentionally includes the group menu because Telegram
        # prefers AllChatAdministrators over AllGroupChats for group admins.
        self.assertEqual([name for name, _ in ADMIN_COMMANDS].count("wordgame"), 1)


if __name__ == "__main__":
    unittest.main()

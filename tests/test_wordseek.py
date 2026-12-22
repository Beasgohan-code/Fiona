"""Pure mechanics and handler tests for the persistent group WordSeek game."""
from __future__ import annotations

import importlib.util
import random
import re
import sys
import time
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LOGIC_PATH = ROOT / "waifu/aoiwaifu/unit/word_game_logic.py"
HANDLER_PATH = ROOT / "waifu/aoiwaifu/plugins/wordseek/plugin.py"


def _load_logic():
    spec = importlib.util.spec_from_file_location("wordseek_logic_under_test", LOGIC_PATH)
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

    def __or__(self, other):
        return self


class _FakeInlineButton:
    def __init__(self, text, callback_data=None, **kwargs):
        self.text = text
        self.callback_data = callback_data
        self.kwargs = kwargs


class _FakeInlineMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


class _FakeApp:
    def __init__(self):
        self.message_handlers = []
        self.callback_handlers = []
        self.added_handlers = []
        self.sent_messages = []

    async def send_message(self, *args, **kwargs):
        self.sent_messages.append((args, kwargs))
        return types.SimpleNamespace(id=len(self.sent_messages))

    def on_message(self, filter_object=None, **kwargs):
        def decorate(function):
            self.message_handlers.append((function, filter_object, kwargs))
            return function

        return decorate

    def on_callback_query(self, filter_object=None, **kwargs):
        def decorate(function):
            self.callback_handlers.append((function, filter_object, kwargs))
            return function

        return decorate

    def add_handler(self, handler, group=0):
        self.added_handlers.append((handler, group))


class _FakeStore(types.ModuleType):
    def __init__(self):
        super().__init__("aoiwaifu.unit.word_game_store")
        self.history = {}
        self.events = []
        self.leaderboard_calls = []
        self.user_stats_calls = []
        self.user_stats_result = {"points": 0, "solves": 0, "average": 0.0, "best": 0}
        self.suggestions = {}
        self.suggestion_submissions = []
        self.suggestion_reviews = []
        self.approved_words = []

    async def submit_wordseek_suggestion(self, **suggestion):
        self.suggestion_submissions.append(suggestion)
        word = suggestion["word"]
        if word in self.suggestions:
            return {"created": False, "status": self.suggestions[word]["status"]}
        self.suggestions[word] = {**suggestion, "status": "pending"}
        return {"created": True, "status": "pending"}

    async def pending_wordseek_suggestions(self, limit=10):
        pending = [row for row in self.suggestions.values() if row["status"] == "pending"]
        return pending[:limit]

    async def review_wordseek_suggestion(self, **review):
        self.suggestion_reviews.append(review)
        row = self.suggestions.get(review["word"])
        if not row or row["status"] != "pending":
            return False
        row["status"] = review["status"]
        return True

    async def approved_wordseek_suggestions(self, length, limit=500):
        return [word for word in self.approved_words if len(word) == int(length)][:limit]

    async def wordseek_get_history(self, chat_id):
        return list(self.history.get(int(chat_id), []))

    async def wordseek_add_history(self, chat_id, word):
        self.history.setdefault(int(chat_id), []).append(word)

    async def record_score_event(self, **event):
        self.events.append(event)

    async def leaderboard(self, **kwargs):
        self.leaderboard_calls.append(kwargs)
        return []

    async def user_score(self, **kwargs):
        return 0

    async def user_stats(self, **kwargs):
        self.user_stats_calls.append(kwargs)
        return dict(self.user_stats_result)


class _FakeMessageHandler:
    def __init__(self, callback, filters):
        self.callback = callback
        self.filters = filters


class _FakeCallbackQueryHandler(_FakeMessageHandler):
    pass


class _FakeClient:
    @staticmethod
    def _decorator(handler_type, filter_object=None, group=0):
        def decorate(function):
            registered = list(getattr(function, "handlers", []))
            registered.append((handler_type(function, filter_object), group))
            function.handlers = registered
            return function

        return decorate

    on_message = staticmethod(lambda filters=None, group=0: _FakeClient._decorator(_FakeMessageHandler, filters, group))
    on_callback_query = staticmethod(lambda filters=None, group=0: _FakeClient._decorator(_FakeCallbackQueryHandler, filters, group))


@contextmanager
def _load_handler():
    logic = _load_logic()
    fake_app = _FakeApp()
    store = _FakeStore()

    pyrogram = types.ModuleType("pyrogram")
    pyrogram.Client = _FakeClient
    pyrogram.filters = types.SimpleNamespace(
        command=lambda commands: _Filter(),
        regex=lambda pattern: _Filter(),
        group=_Filter(),
        private=_Filter(),
        text=_Filter(),
    )
    handlers = types.ModuleType("pyrogram.handlers")
    handlers.MessageHandler = _FakeMessageHandler
    handlers.CallbackQueryHandler = _FakeCallbackQueryHandler
    pyrogram.handlers = handlers
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = object
    pyrogram_types.InlineKeyboardMarkup = _FakeInlineMarkup
    pyrogram_types.InlineKeyboardButton = _FakeInlineButton
    pyrogram_types.CallbackQuery = object
    pyrogram.types = pyrogram_types

    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")

    async def fake_reply_panel(message, content, **kwargs):
        return await message.reply_text(content, **kwargs)

    rich_ui.premium_button = lambda text, **kwargs: _FakeInlineButton(text, **kwargs)
    rich_ui.reply_panel = fake_reply_panel
    rich_ui.rich_card = lambda title, body, emoji=None: f"{title}\n{body}"
    rich_ui.rich_table = lambda headers, rows: repr((headers, rows))
    rich_ui.sans_bold = lambda text: text
    rich_ui.user_mention = lambda user, *args, **kwargs: f"<user:{user.id}>"

    cachetools = types.ModuleType("cachetools")
    cachetools.TTLCache = _TTLCache
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.app = fake_app
    aoiwaifu.OWNER_ID = 1
    unit = types.ModuleType("aoiwaifu.unit")
    unit.__path__ = []
    unit.rich_ui = rich_ui
    unit.word_game_logic = logic
    unit.word_game_store = store

    stubs = {
        "pyrogram": pyrogram,
        "pyrogram.handlers": handlers,
        "pyrogram.types": pyrogram_types,
        "cachetools": cachetools,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit,
        "aoiwaifu.unit.rich_ui": rich_ui,
        "aoiwaifu.unit.word_game_logic": logic,
        "aoiwaifu.unit.word_game_store": store,
    }
    module = types.ModuleType("wordseek_handler_under_test")
    with patch.dict(sys.modules, stubs):
        exec(compile(HANDLER_PATH.read_text(encoding="utf-8"), str(HANDLER_PATH), "exec"), module.__dict__)
        yield module, fake_app, store


class _FakeMessage:
    def __init__(self, *, command=None, text=None, user_id=12, first_name="Player", chat_id=-10042, chat_type="supergroup"):
        self.command = command
        self.text = text
        self.chat = types.SimpleNamespace(id=chat_id, type=types.SimpleNamespace(value=chat_type))
        self.from_user = types.SimpleNamespace(id=user_id, first_name=first_name, is_bot=False)
        self.reply_to_message = None
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return self


class WordSeekMechanicsTests(unittest.TestCase):
    def setUp(self):
        self.logic = _load_logic()

    def test_difficulty_levels_advance_after_three_and_seven_wins(self):
        self.assertEqual([self.logic.wordseek_level(wins) for wins in (0, 2, 3, 6, 7, 99)], [1, 1, 2, 2, 3, 3])

    def test_answers_match_supported_lengths_and_avoid_recent_words(self):
        rng = random.Random(3)
        for length in (4, 5, 6):
            for words in self.logic.WORDSEEK_ANSWER_BANKS[length].values():
                self.assertTrue(all(len(word) == length for word in words))
            answer = self.logic.wordseek_answer(length, 1, rng=rng)
            self.assertEqual(len(answer), length)
            bank = self.logic.WORDSEEK_ANSWER_BANKS[length][1]
            available = [word for word in bank if word != answer]
            self.assertIn(self.logic.wordseek_answer(length, 1, [answer], rng), available)

    def test_approved_suggestions_can_enter_the_answer_pool_without_repeats(self):
        bank = self.logic.WORDSEEK_ANSWER_BANKS[5][1]
        answer = self.logic.wordseek_answer(
            5,
            1,
            recent=bank,
            rng=random.Random(7),
            extra_words=("caper", "cafés", "toolong"),
        )
        self.assertEqual(answer, "caper")

    def test_duplicate_letters_are_marked_without_overcounting(self):
        self.assertEqual(
            self.logic.wordseek_feedback("allee", "apple"),
            ("correct", "present", "absent", "absent", "correct"),
        )

    def test_dictionary_rejects_bad_shape_and_accepts_answer_words(self):
        self.assertTrue(self.logic.is_wordseek_guess("apple", 5))
        self.assertFalse(self.logic.is_wordseek_guess("applé", 5))
        self.assertFalse(self.logic.is_wordseek_guess("qzxv", 4))
        self.assertFalse(self.logic.is_wordseek_guess("apple", 4))
        self.assertFalse(self.logic.is_wordseek_guess("12345", 5))

    def test_scoring_charges_five_points_per_hint(self):
        self.assertEqual(self.logic.wordseek_points(1, 0), 29)
        self.assertEqual(self.logic.wordseek_points(4, 2), 16)
        self.assertEqual(self.logic.wordseek_points(99, 99), 1)


class WordSeekHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_requested_commands_start_expected_lengths_and_stop_safely(self):
        for name, length in [('new', 5), ('new4', 4), ('new5', 5), ('new6', 6)]:
            with self.subTest(name=name), _load_handler() as (module, fake_app, _):
                msg = _FakeMessage(command=[name])
                await module.wordseek_command(fake_app, msg)
                self.assertEqual(module._ACTIVE_GAMES[-10042]['length'], length)
                hint = _FakeMessage(command=['hint'])
                await module.wordseek_command(fake_app, hint)
                self.assertEqual(len(module._ACTIVE_GAMES[-10042]['hints']), 1)
                end = _FakeMessage(command=['wordend'])
                await module.wordseek_command(fake_app, end)
                self.assertNotIn(-10042, module._ACTIVE_GAMES)
                self.assertIn('Puzzle ended', end.replies[-1][0])

    async def test_score_and_leaderboard_aliases(self):
        with _load_handler() as (module, fake_app, _):
            score = _FakeMessage(command=['myscore'])
            await module.wordseek_command(fake_app, score)
            self.assertIn('score', score.replies[-1][0].lower())
            board = _FakeMessage(command=['leaderboard', 'week'])
            await module.wordseek_command(fake_app, board)
            self.assertTrue(board.replies)

    async def test_private_wordseek_shows_help_and_explains_music_end(self):
        with _load_handler() as (module, fake_app, _):
            msg = _FakeMessage(command=['wordseek'], chat_type='private')
            await module.wordseek_command(fake_app, msg)
            self.assertIn('/new4', msg.replies[-1][0])
            self.assertIn('/wordend', msg.replies[-1][0])
            self.assertIn('reserved for music', msg.replies[-1][0])

    async def test_approved_answer_outside_dictionary_is_guessable(self):
        with _load_handler() as (module, fake_app, store):
            msg = _FakeMessage(command=['new'])
            store.approved_words = ['zzzzz']
            with patch.object(module, 'wordseek_answer', return_value='zzzzz') as choose:
                await module.wordseek_command(fake_app, msg)
            self.assertIn('zzzzz', choose.call_args.kwargs['extra_words'])
            guess = _FakeMessage(text='zzzzz', user_id=8)
            with patch.object(module, 'is_wordseek_guess', return_value=False):
                await module.handle_wordseek_guess(None, guess)
            self.assertNotIn(-10042, module._ACTIVE_GAMES)
            self.assertEqual(store.events[-1]['user_id'], 8)

    async def test_prefix_free_registered_command_is_not_a_guess(self):
        with _load_handler() as (module, fake_app, _):
            await module.wordseek_command(fake_app, _FakeMessage(command=['new4']))
            game = module._ACTIVE_GAMES[-10042]
            with patch.object(module, 'is_plain_command', return_value=True):
                await module.handle_wordseek_guess(None, _FakeMessage(text='hint'))
            self.assertEqual(game['guesses'], [])

    async def test_transient_chat_state_and_lock_pool_are_bounded(self):
        with _load_handler() as (module, _fake_app, _store):
            self.assertEqual(module._ACTIVE_GAMES.maxsize, module._MAX_TRACKED_CHATS)
            self.assertEqual(module._CHAT_PROGRESS.maxsize, module._MAX_TRACKED_CHATS)
            self.assertEqual(module._RECENT_WORDS.maxsize, module._MAX_TRACKED_CHATS)
            self.assertEqual(module._SUGGESTION_LAST_SUBMITTED.maxsize, 8192)
            self.assertEqual(len(module._CHAT_LOCKS), module._LOCK_STRIPES)
            self.assertIs(module._lock_for(-10042), module._lock_for(-10042))

    async def test_board_shows_legend_progress_and_recent_guesses_without_answer_leak(self):
        with _load_handler() as (module, _fake_app, _store):
            game = {"word": "apple", "length": 5, "level": 2, "guesses": [], "hints": set(), "status": "active"}
            card = module._game_card(game)
            self.assertIn("0/30", card)
            self.assertIn("Right spot", card)
            self.assertIn("Wrong spot", card)
            self.assertNotIn("APPLE", card)
            game["guesses"] = ["grape"] * 12
            game["hints"] = {0}
            card = module._game_card(game)
            self.assertIn("12/30", card)
            self.assertIn("<code>03</code>", card)
            self.assertNotIn("<code>02</code>", card)
            self.assertIn("latest 10 guesses", card)
            self.assertIn("#1 <b>A</b>", card)
            self.assertNotIn("APPLE", card)
            game["status"] = "solved"
            self.assertIn("Solved", module._game_card(game))

    async def test_new_board_shows_only_earned_letters_and_score(self):
        with _load_handler() as (module, _fake_app, _store):
            game = {"word": "apple", "length": 5, "level": 1, "guesses": ["grape"], "hints": {1}, "status": "active"}
            card = module._game_card(game)
            self.assertIn("Known letters", card)
            self.assertIn("<code>· P · · E</code>", card)
            self.assertIn("<code>23</code> points", card)
            self.assertNotIn("APPLE", card)
            self.assertIn("<code>🟥", card)
            self.assertIn("<code>🟩</code> Right spot", card)

    async def test_hint_button_is_round_bound_and_replay_safe(self):
        with _load_handler() as (module, fake_app, _store):
            start = _FakeMessage(command=["new"])
            await module.wordseek_command(fake_app, start)
            game = module._ACTIVE_GAMES[-10042]
            buttons = start.replies[-1][1]["reply_markup"].inline_keyboard[0]
            self.assertEqual(buttons[0].text, "Hint · −5")
            self.assertNotIn(game["word"], buttons[0].callback_data)
            class Query:
                def __init__(self, message, data):
                    self.message = message
                    self.data = data
                    self.from_user = types.SimpleNamespace(id=21, is_bot=False)
                    self.answers = []
                async def answer(self, text, **kwargs):
                    self.answers.append((text, kwargs))
            query = Query(start, buttons[0].callback_data)
            await module.wordseek_controls_callback(None, query)
            self.assertEqual(len(game['hints']), 1)
            self.assertIn("Hint revealed", query.answers[-1][0])
            updated = start.replies[-1][1]['reply_markup'].inline_keyboard[0][0].callback_data
            self.assertNotEqual(buttons[0].callback_data, updated)
            await module.wordseek_controls_callback(None, query)
            self.assertEqual(len(game['hints']), 1)
            self.assertIn("already used", query.answers[-1][0])
            game['token'] = 'abcdef123456'
            await module.wordseek_controls_callback(None, Query(start, updated))
            self.assertEqual(len(game['hints']), 1)

    async def test_hint_button_checks_chat_and_expired_games(self):
        with _load_handler() as (module, fake_app, _):
            start = _FakeMessage(command=['new'])
            await module.wordseek_command(fake_app, start)
            game = module._ACTIVE_GAMES[-10042]
            data = start.replies[-1][1]['reply_markup'].inline_keyboard[0][0].callback_data
            class Query:
                def __init__(self, message):
                    self.message, self.data = message, data
                    self.from_user = types.SimpleNamespace(id=21, is_bot=False)
                    self.answers = []
                async def answer(self, text, **kwargs): self.answers.append((text, kwargs))
            wrong_chat = Query(_FakeMessage(chat_id=-999))
            await module.wordseek_controls_callback(None, wrong_chat)
            self.assertEqual(game['hints'], set())
            game['last_activity'] = time.monotonic() - module.GAME_IDLE_TIMEOUT_SECONDS - 1
            expired = Query(start)
            await module.wordseek_controls_callback(None, expired)
            self.assertIn("ended", expired.answers[-1][0])
            self.assertEqual(game['hints'], set())

    async def test_rules_button_is_read_only(self):
        with _load_handler() as (module, fake_app, _):
            class Query:
                data = 'wordseek:rules'
                async def answer(self, text, **kwargs):
                    self.text, self.kwargs = text, kwargs
            q = Query()
            await module.wordseek_controls_callback(None, q)
            self.assertIn('30 guesses', q.text)
            self.assertTrue(q.kwargs['show_alert'])
            self.assertFalse(module._ACTIVE_GAMES)

    async def test_score_card_escapes_player_names(self):
        with _load_handler() as (module, _fake_app, _store):
            card = module._scores_card([{"name": "A < B", "points": 25}], "Weekly")
            self.assertIn("A &lt; B", card)
            self.assertIn("Top players", card)

    async def test_single_command_starts_and_scores_a_shared_word_puzzle(self):
        with _load_handler() as (module, fake_app, store):
            self.assertEqual(len(module.wordseek_command.handlers), 1)
            self.assertIs(module.wordseek_command.handlers[0][0].callback, module.wordseek_command)
            self.assertEqual(len(module.handle_wordseek_guess.handlers), 1)
            self.assertIs(module.handle_wordseek_guess.handlers[0][0].callback, module.handle_wordseek_guess)
            self.assertEqual(module.handle_wordseek_guess.handlers[0][1], 3)
            self.assertEqual(len(module.wordseek_suggestion_callback.handlers), 1)

            start = _FakeMessage(command=["wordseek"])
            await module.wordseek_command(None, start)
            game = module._ACTIVE_GAMES[-10042]
            self.assertEqual(game["length"], 5)
            logic = _load_logic()
            self.assertIn(game["word"], {word for level in logic.WORDSEEK_ANSWER_BANKS[5].values() for word in level})

            winner = _FakeMessage(text=game["word"], user_id=27, first_name="A & B")
            await module.handle_wordseek_guess(None, winner)
            self.assertNotIn(-10042, module._ACTIVE_GAMES)
            self.assertEqual(len(store.events), 1)
            self.assertEqual(store.events[0]["game"], "wordseek")
            self.assertEqual(store.events[0]["user_id"], 27)
            self.assertIn("A &amp; B", winner.replies[-1][0])

    async def test_invalid_words_do_not_consume_attempts_and_hints_count(self):
        with _load_handler() as (module, _fake_app, _store):
            start = _FakeMessage(command=["wordseek", "4"])
            await module.wordseek_command(None, start)
            game = module._ACTIVE_GAMES[-10042]
            await module.handle_wordseek_guess(None, _FakeMessage(text="qzxv"))
            self.assertEqual(game["guesses"], [])

            await module.wordseek_command(None, _FakeMessage(command=["wordseek", "hint"]))
            self.assertEqual(len(game["hints"]), 1)
            self.assertEqual(game["length"], 4)

    async def test_group_progression_and_leaderboard_command(self):
        with _load_handler() as (module, _fake_app, store):
            module._CHAT_PROGRESS[-10042] = {"wins": 3, "last_played": 10000000000}
            await module.wordseek_command(None, _FakeMessage(command=["wordseek", "6"]))
            self.assertEqual(module._ACTIVE_GAMES[-10042]["level"], 2)

            leaderboard = _FakeMessage(command=["wordseek", "leaderboard", "week", "global", "6"])
            await module.wordseek_command(None, leaderboard)
            self.assertEqual(store.leaderboard_calls[0]["period"], "week")
            self.assertEqual(store.leaderboard_calls[0]["scope"], "global")
            self.assertEqual(store.leaderboard_calls[0]["length"], 6)
            self.assertIn("No scores yet", leaderboard.replies[0][0])

    async def test_stats_command_shows_persistent_solve_metrics(self):
        with _load_handler() as (module, _fake_app, store):
            store.user_stats_result = {"points": 47, "solves": 3, "average": 15.666, "best": 24}
            message = _FakeMessage(command=["wordseek", "stats", "5"], user_id=27)
            await module.wordseek_command(None, message)

            self.assertEqual(
                store.user_stats_calls,
                [{"chat_id": -10042, "user_id": 27, "game": "wordseek", "length": 5}],
            )
            self.assertIn("puzzles solved:</b> <code>3", message.replies[0][0])
            self.assertIn("Total points:</b> <code>47", message.replies[0][0])
            self.assertIn("15.7", message.replies[0][0])
            self.assertIn("Best solve:</b> <code>24", message.replies[0][0])

    async def test_stats_fall_back_to_local_events_and_handle_empty_history(self):
        with _load_handler() as (module, _fake_app, _store):
            module._LOCAL_SCORE_EVENTS.extend(
                [
                    {"chat_id": -10042, "user_id": 27, "length": 5, "points": 20},
                    {"chat_id": -10042, "user_id": 27, "length": 5, "points": 10},
                    {"chat_id": -10042, "user_id": 27, "length": 4, "points": 99},
                ]
            )
            message = _FakeMessage(command=["wordseek", "stats", "5"], user_id=27)
            await module.wordseek_command(None, message)
            self.assertIn("puzzles solved:</b> <code>2", message.replies[0][0])
            self.assertIn("Total points:</b> <code>30", message.replies[0][0])

        with _load_handler() as (module, _fake_app, _store):
            message = _FakeMessage(command=["wordseek", "stats"], user_id=27)
            await module.wordseek_command(None, message)
            self.assertIn("No solved puzzles yet", message.replies[0][0])

    async def test_idle_puzzle_expires_and_a_new_command_reopens_the_game(self):
        with _load_handler() as (module, _fake_app, _store):
            stale_game = {
                "word": "apple",
                "length": 5,
                "level": 1,
                "guesses": [],
                "hints": set(),
                "status": "active",
                "last_activity": time.monotonic() - module.GAME_IDLE_TIMEOUT_SECONDS - 1,
            }
            module._ACTIVE_GAMES[-10042] = stale_game
            message = _FakeMessage(command=["wordseek"])
            await module.wordseek_command(None, message)

            self.assertEqual(stale_game["status"], "expired")
            self.assertIsNot(module._ACTIVE_GAMES[-10042], stale_game)
            self.assertIn("expired after an hour", message.replies[0][0])
            self.assertIn("5-letter mode", message.replies[-1][0])

    async def test_expired_puzzle_is_cleared_when_the_next_guess_arrives(self):
        with _load_handler() as (module, _fake_app, store):
            stale_game = {
                "word": "apple",
                "length": 5,
                "level": 1,
                "guesses": [],
                "hints": set(),
                "status": "active",
                "last_activity": time.monotonic() - module.GAME_IDLE_TIMEOUT_SECONDS - 1,
            }
            module._ACTIVE_GAMES[-10042] = stale_game
            message = _FakeMessage(text="apple", user_id=27)
            await module.handle_wordseek_guess(None, message)

            self.assertNotIn(-10042, module._ACTIVE_GAMES)
            self.assertEqual(stale_game["status"], "expired")
            self.assertIn("expired after an hour", message.replies[0][0])
            self.assertEqual(store.events, [])

    async def test_dictionary_word_suggestion_is_saved_and_sent_to_owner_privately(self):
        with _load_handler() as (module, fake_app, store):
            message = _FakeMessage(
                command=["wordseek", "suggest", "caper"],
                user_id=27,
                first_name="A & B",
            )
            with patch.object(module, "is_wordseek_guess", return_value=True):
                await module.wordseek_command(fake_app, message)

            self.assertEqual(store.suggestion_submissions, [{"word": "caper", "user_id": 27}])
            self.assertEqual(len(fake_app.sent_messages), 1)
            self.assertEqual(fake_app.sent_messages[0][0][0], 1)
            self.assertIn("user ID 27", fake_app.sent_messages[0][0][1])
            self.assertIn("saved", message.replies[-1][0])

    async def test_suggestion_accepts_new_words_for_review_and_rejects_duplicate_answers(self):
        with _load_handler() as (module, fake_app, store):
            new = _FakeMessage(command=["suggestword", "caper"], user_id=27)
            with patch.object(module, "is_wordseek_guess", return_value=False):
                await module.wordseek_command(fake_app, new)
            self.assertEqual(store.suggestion_submissions, [{"word": "caper", "user_id": 27}])
            self.assertIn("saved", new.replies[-1][0])

            duplicate = _FakeMessage(command=["suggestword", "apple"], user_id=28)
            await module.wordseek_command(fake_app, duplicate)
            self.assertEqual(len(store.suggestion_submissions), 1)
            self.assertIn("already in the answer pool", duplicate.replies[-1][0])

    async def test_owner_can_review_suggestions_from_private_queue_and_approve_callback(self):
        with _load_handler() as (module, fake_app, store):
            store.suggestions["caper"] = {"word": "caper", "length": 5, "suggested_by": 27, "status": "pending"}
            owner_message = _FakeMessage(
                command=["wordseek", "suggestions"],
                user_id=1,
                chat_type="private",
            )
            await module.wordseek_command(None, owner_message)
            self.assertIn("Pending WordSeek suggestion", owner_message.replies[0][0])
            markup = owner_message.replies[0][1]["reply_markup"]
            self.assertEqual(markup.inline_keyboard[0][0].callback_data, "wordseek:suggestion:approve:caper")

            edited = []

            class _ReviewMessage:
                async def edit_text(self, text, **kwargs):
                    edited.append((text, kwargs))

            class _Query:
                from_user = types.SimpleNamespace(id=1)
                data = "wordseek:suggestion:approve:caper"
                matches = [re.match(r"^wordseek:suggestion:(approve|reject):([a-z]{4,6})$", data)]
                message = _ReviewMessage()

                async def answer(self, text=None, **kwargs):
                    self.answer_text = text
                    self.answer_kwargs = kwargs

            query = _Query()
            with patch.object(module, "is_wordseek_guess", return_value=True):
                await module.wordseek_suggestion_callback(None, query)
            self.assertEqual(store.suggestion_reviews[0]["status"], "approved")
            self.assertEqual(store.suggestions["caper"]["status"], "approved")
            self.assertEqual(edited[0][0], "Approved: caper")
            self.assertEqual(query.answer_text, "Approved.")
            self.assertEqual(len(module.wordseek_suggestion_callback.handlers), 1)

    async def test_non_owner_cannot_review_and_private_chat_does_not_start_a_game(self):
        with _load_handler() as (module, _fake_app, store):
            store.suggestions["caper"] = {"word": "caper", "length": 5, "suggested_by": 27, "status": "pending"}
            owner_queue = _FakeMessage(command=["wordseek", "suggestions"], user_id=27, chat_type="private")
            await module.wordseek_command(None, owner_queue)
            self.assertIn("Only the configured bot owner", owner_queue.replies[0][0])

            class _Query:
                from_user = types.SimpleNamespace(id=27)
                data = "wordseek:suggestion:approve:caper"
                matches = [re.match(r"^wordseek:suggestion:(approve|reject):([a-z]{4,6})$", data)]

                async def answer(self, text=None, **kwargs):
                    self.answer_text = text
                    self.answer_kwargs = kwargs

            query = _Query()
            await module.wordseek_suggestion_callback(None, query)
            self.assertEqual(query.answer_kwargs.get("show_alert"), True)
            self.assertEqual(store.suggestion_reviews, [])

            await module.wordseek_command(None, _FakeMessage(command=["wordseek"], chat_type="private"))
            self.assertEqual(module._ACTIVE_GAMES, {})

    async def test_private_chat_does_not_start_a_group_game(self):
        with _load_handler() as (module, _fake_app, _store):
            await module.wordseek_command(None, _FakeMessage(command=["wordseek"], chat_type="private"))
            self.assertEqual(module._ACTIVE_GAMES, {})


if __name__ == "__main__":
    unittest.main()

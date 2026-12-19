"""Regression tests for the AoiMusic AFK slash-command shortcuts."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
AFK_PATH = ROOT / "music/AoiMusic/plugins/manage/afk.py"


class _Filter:
    def __and__(self, _other):
        return self

    def __or__(self, _other):
        return self

    def __invert__(self):
        return self


class _FakeApp:
    def __init__(self):
        self.handlers = []

    def on_message(self, _filter, group=0):
        def decorate(function):
            self.handlers.append((function, group))
            return function

        return decorate


class _FakeMessage:
    def __init__(self, text):
        self.text = text
        self.from_user = types.SimpleNamespace(id=1234, first_name="Away", is_bot=False)
        self.command = ["brb", "lunch"]
        self.replies = []


class AfkShortcutTests(unittest.IsolatedAsyncioTestCase):
    def _load(self):
        app = _FakeApp()
        afk_status = {}
        lookups = []

        async def set_afk(user_id, reason):
            afk_status[user_id] = {"reason": reason, "since": 1}

        async def get_afk(user_id):
            lookups.append(user_id)
            return afk_status.get(user_id)

        async def clear_afk(user_id):
            return afk_status.pop(user_id, None)

        async def mgmt_reply(message, text):
            message.replies.append(text)

        pyrogram = types.ModuleType("pyrogram")
        pyrogram.filters = types.SimpleNamespace(
            command=lambda *_args, **_kwargs: _Filter(),
            regex=lambda *_args, **_kwargs: _Filter(),
            group=_Filter(),
            service=_Filter(),
        )
        pyrogram_types = types.ModuleType("pyrogram.types")
        pyrogram_types.Message = object
        config = types.ModuleType("config")
        config.BANNED_USERS = _Filter()
        aoi_music = types.ModuleType("AoiMusic")
        aoi_music.__path__ = []
        aoi_music.app = app
        utils = types.ModuleType("AoiMusic.utils")
        utils.__path__ = []
        manage_db = types.ModuleType("AoiMusic.utils.manage_db")
        manage_db.set_afk = set_afk
        manage_db.get_afk = get_afk
        manage_db.clear_afk = clear_afk
        manage_helpers = types.ModuleType("AoiMusic.utils.manage_helpers")
        manage_helpers.esc = lambda value: str(value)
        manage_helpers.format_duration = lambda _seconds: "1 second"
        manage_helpers.mgmt_reply = mgmt_reply
        manage_helpers.user_mention = lambda user: str(user.first_name)
        premium_emoji = types.ModuleType("AoiMusic.utils.premium_emoji")
        premium_emoji.pe = lambda _name: ""
        stubs = {
            "pyrogram": pyrogram,
            "pyrogram.types": pyrogram_types,
            "config": config,
            "AoiMusic": aoi_music,
            "AoiMusic.utils": utils,
            "AoiMusic.utils.manage_db": manage_db,
            "AoiMusic.utils.manage_helpers": manage_helpers,
            "AoiMusic.utils.premium_emoji": premium_emoji,
        }
        module = types.ModuleType("afk_plugin_under_test")
        with patch.dict(sys.modules, stubs):
            spec = importlib.util.spec_from_file_location(module.__name__, AFK_PATH)
            spec.loader.exec_module(module)
        return module, app, afk_status, lookups

    async def test_slash_brb_sets_afk_without_immediately_clearing_it(self):
        module, app, afk_status, lookups = self._load()
        self.assertTrue(any(group == 3 for _handler, group in app.handlers))
        message = _FakeMessage("/brb lunch")

        await module.set_afk_cmd(None, message)
        self.assertEqual(afk_status[1234]["reason"], "lunch")

        await module.afk_watcher(None, message)
        self.assertEqual(afk_status[1234]["reason"], "lunch")
        self.assertEqual(lookups, [])

    async def test_afk_set_message_match_is_case_insensitive_and_token_bounded(self):
        module, _app, _status, _lookups = self._load()
        for text in ("/afk lunch", "/BRB lunch", "/brb@NyxaBot lunch", "brb lunch"):
            with self.subTest(text=text):
                self.assertTrue(module._is_afk_set_message(text))
        for text in ("/afkward", "brbfoo", "hello /brb lunch"):
            with self.subTest(text=text):
                self.assertFalse(module._is_afk_set_message(text))


if __name__ == "__main__":
    unittest.main()

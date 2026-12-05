"""Behavioral tests for fail-closed per-group feature access gates."""
from types import SimpleNamespace
import logging
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from tests.waifu_test_helpers import load_symbols

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "music/AoiMusic/plugins/manage/groupconfig.py"


class _StopPropagation(Exception):
    pass


def _load_access(settings, *, admin=False, settings_error=None):
    read_settings = AsyncMock(return_value=settings, side_effect=settings_error)
    is_admin = AsyncMock(return_value=admin)
    reply = AsyncMock()
    namespace = load_symbols(MODULE, {
        "Message": object,
        "StopPropagation": _StopPropagation,
        "logger": logging.getLogger(__name__),
        "get_chat_settings": read_settings,
        "is_user_admin": is_admin,
        "mgmt_reply": reply,
        "pe": lambda _key: "🔒",
    }, "_ACCESS_MODES", "_ACCESS_LABELS", "_FEATURES",
       "MUSIC_GROUP_COMMANDS", "COLLECTION_GROUP_COMMANDS", "ECONOMY_GROUP_COMMANDS",
       "_command_name", "_feature_for_command", "_normalize_mode", "enforce_group_feature_access")
    return namespace, read_settings, is_admin, reply


def _message(text="/play song"):
    return SimpleNamespace(
        text=text,
        caption=None,
        command=["play", "song"],
        chat=SimpleNamespace(id=-100123, title="Group"),
        from_user=SimpleNamespace(id=7),
        sender_chat=None,
    )


class GroupAccessTests(unittest.IsolatedAsyncioTestCase):
    def test_command_parser_handles_mentions_prefixes_and_nyxa_alias(self):
        namespace, *_ = _load_access({})
        self.assertEqual(namespace["_command_name"](_message("/play@NyxaBot song")), "play")
        self.assertEqual(namespace["_command_name"](_message("!queue")), "queue")
        self.assertEqual(namespace["_command_name"](_message("nyxa resumequeue")), "resumequeue")

    async def test_disabled_music_feature_stops_handler_chain(self):
        namespace, read, _admin, reply = _load_access({"music_access": "off"})
        with self.assertRaises(_StopPropagation):
            await namespace["enforce_group_feature_access"](None, _message())
        read.assert_awaited_once_with(-100123)
        reply.assert_awaited_once()
        self.assertIn("disabled", reply.await_args.args[1])

    async def test_admin_only_mode_allows_admin_and_blocks_member(self):
        namespace, _read, is_admin, reply = _load_access({"music_access": "admins"}, admin=False)
        with self.assertRaises(_StopPropagation):
            await namespace["enforce_group_feature_access"](None, _message())
        is_admin.assert_awaited_once_with(None, -100123, 7)
        self.assertIn("administrators", reply.await_args.args[1])

        namespace, _read, is_admin, reply = _load_access({"music_access": "admins"}, admin=True)
        self.assertIsNone(await namespace["enforce_group_feature_access"](None, _message()))
        is_admin.assert_awaited_once_with(None, -100123, 7)
        reply.assert_not_awaited()

    async def test_unreadable_settings_fail_closed(self):
        namespace, _read, _admin, reply = _load_access({}, settings_error=RuntimeError("database down"))
        with self.assertRaises(_StopPropagation):
            await namespace["enforce_group_feature_access"](None, _message())
        self.assertIn("can't verify", reply.await_args.args[1])

    async def test_unknown_feature_command_is_not_intercepted(self):
        namespace, read, _admin, reply = _load_access({})
        self.assertIsNone(await namespace["enforce_group_feature_access"](None, _message("/unrelated")))
        read.assert_not_awaited()
        reply.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

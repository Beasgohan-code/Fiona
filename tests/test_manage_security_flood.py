"""Behavior tests for the bounded timed anti-flood sliding window."""
from __future__ import annotations

import ast
import unittest
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SECURITY = ROOT / "music/AoiMusic/plugins/manage/security.py"


class _FakeTTLCache(dict):
    def __init__(self, *, maxsize, ttl):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl

    def __setitem__(self, key, value):
        if key not in self and len(self) >= self.maxsize:
            del self[next(iter(self))]
        super().__setitem__(key, value)


def _load_window_tracker():
    tree = ast.parse(SECURITY.read_text(encoding="utf-8"))
    cache_names = {
        "_FLOOD_WINDOWS",
        "_FLOOD_WINDOW_IDS",
        "_FLOOD_STREAK_IDS",
        "_FLOOD_ALBUMS",
    }
    helper_names = {
        "_record_flood_window",
        "_record_flood_message_ids",
        "_record_flood_streak_ids",
        "_skip_duplicate_flood_album",
    }
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in cache_names
            for target in node.targets
        ):
            nodes.append(node)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in helper_names:
            nodes.append(node)
    namespace = {"TTLCache": _FakeTTLCache, "deque": deque, "Message": object}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SECURITY), "exec"), namespace)
    return namespace


def _load_flood_timer_command():
    tree = ast.parse(SECURITY.read_text(encoding="utf-8"))
    handler = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "set_flood_timer_cmd"
    )
    handler.decorator_list = []
    writes = []
    replies = []
    admin_allowed = [True]

    async def check_admin_and_bot(*_args):
        return admin_allowed[0]

    async def set_flood_timer(*args):
        writes.append(args)

    async def mgmt_reply(_message, text, **_kwargs):
        replies.append(text)

    namespace = {
        "Message": object,
        "check_admin_and_bot": check_admin_and_bot,
        "set_flood_timer": set_flood_timer,
        "mgmt_reply": mgmt_reply,
        "pe": lambda *_args: "",
    }
    exec(compile(ast.Module(body=[handler], type_ignores=[]), str(SECURITY), "exec"), namespace)
    return namespace["set_flood_timer_cmd"], writes, replies, admin_allowed


def _load_flood_action_commands():
    tree = ast.parse(SECURITY.read_text(encoding="utf-8"))
    names = {"set_flood_mode_cmd", "clear_flood_cmd"}
    handlers = [
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name in names
    ]
    for handler in handlers:
        handler.decorator_list = []
    writes = []
    replies = []
    admin_allowed = [True]
    config = {"mode": "mute", "mode_secs": 0, "clear": False}

    async def check_admin_and_bot(*_args):
        return admin_allowed[0]

    async def get_flood_config(_chat_id):
        return dict(config)

    async def set_flood_mode(chat_id, mode, seconds=0):
        writes.append(("mode", chat_id, mode, seconds))
        config.update(mode=mode, mode_secs=seconds)

    async def set_flood_clear(chat_id, enabled):
        writes.append(("clear", chat_id, enabled))
        config["clear"] = enabled

    async def mgmt_reply(_message, text, **_kwargs):
        replies.append(text)

    def parse_time(value):
        import re
        match = re.fullmatch(r"(\d+)([smhdw])", value.strip().lower())
        if not match:
            return None, 0, ""
        number = int(match.group(1))
        seconds = number * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[match.group(2)]
        return None, max(35, seconds), f"{number}{match.group(2)}"

    namespace = {
        "Message": object,
        "check_admin_and_bot": check_admin_and_bot,
        "get_flood_config": get_flood_config,
        "set_flood_mode": set_flood_mode,
        "set_flood_clear": set_flood_clear,
        "mgmt_reply": mgmt_reply,
        "parse_time": parse_time,
        "pe": lambda *_args: "",
        "esc": str,
        "_flood_mode_label": lambda cfg: cfg.get("mode", "mute"),
    }
    exec(compile(ast.Module(body=handlers, type_ignores=[]), str(SECURITY), "exec"), namespace)
    return namespace, writes, replies, admin_allowed


def _load_flood_action():
    tree = ast.parse(SECURITY.read_text(encoding="utf-8"))
    helper = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_apply_flood_action"
    )
    replies = []

    async def mgmt_reply(_message, text, **_kwargs):
        replies.append(text)

    namespace = {
        "Message": object,
        "datetime": datetime,
        "timedelta": timedelta,
        "timezone": timezone,
        "ChatPermissions": type("ChatPermissions", (), {}),
        "mgmt_reply": mgmt_reply,
        "pe": lambda *_args: "warning",
        "user_mention": lambda user: f"<user {user.id}>",
    }
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(SECURITY), "exec"), namespace)
    return namespace["_apply_flood_action"], replies


class FloodWindowTests(unittest.TestCase):
    def setUp(self):
        self.module = _load_window_tracker()

    def test_counts_messages_from_one_user_inside_sliding_window(self):
        record = self.module["_record_flood_window"]
        key = (-1001, 7)
        self.assertEqual(record(key, 1.0, 10), 1)
        self.assertEqual(record(key, 4.0, 10), 2)
        self.assertEqual(record(key, 8.0, 10), 3)

    def test_old_timestamps_fall_out_of_the_window(self):
        record = self.module["_record_flood_window"]
        key = (-1001, 7)
        self.assertEqual(record(key, 1.0, 10), 1)
        self.assertEqual(record(key, 5.0, 10), 2)
        self.assertEqual(record(key, 15.1, 10), 1)

    def test_window_state_is_isolated_by_chat_and_user(self):
        record = self.module["_record_flood_window"]
        self.assertEqual(record((-1001, 7), 1.0, 10), 1)
        self.assertEqual(record((-1001, 8), 1.1, 10), 1)
        self.assertEqual(record((-1002, 7), 1.2, 10), 1)
        self.assertEqual(len(self.module["_FLOOD_WINDOWS"]), 3)

    def test_window_tracker_uses_a_finite_cache(self):
        cache = self.module["_FLOOD_WINDOWS"]
        self.assertEqual(cache.maxsize, 50_000)
        self.assertGreater(cache.ttl, 60)

    def test_streak_message_ids_are_isolated_and_reset_for_a_new_author(self):
        record = self.module["_record_flood_streak_ids"]
        self.assertEqual(record(-1001, 7, 1.0, 101, False), [101])
        self.assertEqual(record(-1001, 7, 2.0, 102, True), [101, 102])
        self.assertEqual(record(-1001, 8, 2.1, 103, False), [103])
        self.assertEqual(record(-1001, 7, 2.2, 104, False), [104])

    def test_timed_message_ids_expire_outside_the_sliding_window(self):
        record = self.module["_record_flood_message_ids"]
        key = (-1001, 7)
        self.assertEqual(record(key, 1.0, 10, 101), [101])
        self.assertEqual(record(key, 5.0, 10, 102), [101, 102])
        self.assertEqual(record(key, 12.0, 10, 103), [102, 103])
        self.assertEqual(record(key, 15.1, 10, 104), [103, 104])


class FloodTimerCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.handler, self.writes, self.replies, self.admin_allowed = _load_flood_timer_command()
        self.message = SimpleNamespace(chat=SimpleNamespace(id=-1001))

    async def test_command_sets_a_per_member_window(self):
        self.message.command = ["setfloodtimer", "5", "10"]
        await self.handler(object(), self.message)
        self.assertEqual(self.writes, [(-1001, 5, 10)])
        self.assertIn("<code>5</code>", self.replies[-1])
        self.assertIn("<code>10</code>", self.replies[-1])

    async def test_off_only_writes_the_disabled_window(self):
        self.message.command = ["setfloodtimer", "off"]
        await self.handler(object(), self.message)
        self.assertEqual(self.writes, [(-1001, 0, 0)])

    async def test_invalid_ranges_and_missing_arguments_do_not_write(self):
        for command in (
            ["setfloodtimer"],
            ["setfloodtimer", "1", "10"],
            ["setfloodtimer", "5", "61"],
            ["setfloodtimer", "five", "10"],
        ):
            self.message.command = command
            await self.handler(object(), self.message)
        self.assertEqual(self.writes, [])
        self.assertEqual(len(self.replies), 4)

    async def test_non_admin_cannot_change_the_window(self):
        self.admin_allowed[0] = False
        self.message.command = ["setfloodtimer", "5", "10"]
        await self.handler(object(), self.message)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.replies, [])


class FloodAlbumTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module = _load_window_tracker()
        self.deleted = []

        async def delete_messages(chat_id, message_id):
            self.deleted.append((chat_id, message_id))

        self.client = SimpleNamespace(delete_messages=delete_messages)

    async def test_album_is_counted_once_and_deletes_following_parts_after_cleanup(self):
        skip = self.module["_skip_duplicate_flood_album"]
        first = SimpleNamespace(media_group_id="album-1", id=10)
        following = SimpleNamespace(media_group_id="album-1", id=11)
        self.assertFalse(await skip(self.client, first, -1001))
        self.assertTrue(await skip(self.client, following, -1001))
        self.assertEqual(self.deleted, [])

        self.module["_FLOOD_ALBUMS"][(-1001, "album-1")] = True
        next_part = SimpleNamespace(media_group_id="album-1", id=12)
        self.assertTrue(await skip(self.client, next_part, -1001))
        self.assertEqual(self.deleted, [(-1001, 12)])

    async def test_messages_without_media_group_are_not_deduplicated(self):
        skip = self.module["_skip_duplicate_flood_album"]
        message = SimpleNamespace(media_group_id=None, id=10)
        self.assertFalse(await skip(self.client, message, -1001))
        self.assertFalse(await skip(self.client, message, -1001))


class _RecordingFloodClient:
    def __init__(self):
        self.bans = []
        self.unbans = []
        self.restrictions = []
        self.deletions = []

    async def ban_chat_member(self, *args, **kwargs):
        self.bans.append((args, kwargs))

    async def unban_chat_member(self, *args, **kwargs):
        self.unbans.append((args, kwargs))

    async def restrict_chat_member(self, *args, **kwargs):
        self.restrictions.append((args, kwargs))

    async def delete_messages(self, *args, **kwargs):
        self.deletions.append((args, kwargs))


class FloodResponseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.apply, self.replies = _load_flood_action()
        self.client = _RecordingFloodClient()
        self.message = SimpleNamespace(id=12, from_user=SimpleNamespace(id=7))

    async def test_temporary_ban_uses_configured_expiry(self):
        action, deleted = await self.apply(
            self.client, self.message, -1001, 7, {"mode": "tban", "mode_secs": 60}, {10, 11}
        )
        self.assertEqual(action, "ᴛᴇᴍᴘᴏʀᴀʀɪʟʏ ʙᴀɴɴᴇᴅ")
        self.assertFalse(deleted)
        args, kwargs = self.client.bans[0]
        self.assertEqual(args, (-1001, 7))
        self.assertGreater(kwargs["until_date"], datetime.now(timezone.utc))
        self.assertEqual(self.client.deletions, [])

    async def test_temporary_mute_and_clear_messages(self):
        action, deleted = await self.apply(
            self.client,
            self.message,
            -1001,
            7,
            {"mode": "tmute", "mode_secs": 600, "clear": True},
            {10, 11},
        )
        self.assertEqual(action, "ᴛᴇᴍᴘᴏʀᴀʀɪʟʏ ᴍᴜᴛᴇᴅ")
        self.assertTrue(deleted)
        args, kwargs = self.client.restrictions[0]
        self.assertEqual(args[:2], (-1001, 7))
        self.assertGreater(kwargs["until_date"], datetime.now(timezone.utc))
        self.assertEqual(self.client.deletions[0][0], (-1001, [10, 11, 12]))

    async def test_delete_mode_cleans_up_without_restricting_user(self):
        action, deleted = await self.apply(
            self.client, self.message, -1001, 7, {"mode": "delete"}, {10, 11}
        )
        self.assertIsNone(action)
        self.assertTrue(deleted)
        self.assertEqual(self.client.deletions[0][0], (-1001, [10, 11, 12]))
        self.assertEqual(self.client.bans, [])
        self.assertEqual(self.client.restrictions, [])
        self.assertIn("ᴛʀɪɢɢᴇʀ ᴍᴇssᴀɢᴇs ᴅᴇʟᴇᴛᴇᴅ", self.replies[-1])

    async def test_kick_bans_then_unbans_member(self):
        action, deleted = await self.apply(
            self.client, self.message, -1001, 7, {"mode": "kick"}, set()
        )
        self.assertEqual(action, "ᴋɪᴄᴋᴇᴅ")
        self.assertFalse(deleted)
        self.assertEqual(len(self.client.bans), 1)
        self.assertEqual(self.client.unbans[0][0], (-1001, 7))


class FloodActionCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module, self.writes, self.replies, self.admin_allowed = _load_flood_action_commands()
        self.message = SimpleNamespace(chat=SimpleNamespace(id=-1001))

    async def test_temporary_flood_mode_persists_its_duration(self):
        self.message.command = ["setfloodmode", "tban", "10m"]
        await self.module["set_flood_mode_cmd"](object(), self.message)
        self.assertEqual(self.writes, [("mode", -1001, "tban", 600)])
        self.assertIn("tban", self.replies[-1])

    async def test_flood_modes_validate_mode_and_duration(self):
        for command in (
            ["setfloodmode", "unknown"],
            ["setfloodmode", "tmute"],
            ["setfloodmode", "tban", "367d"],
            ["setfloodmode", "tmute", "bad"],
        ):
            self.message.command = command
            await self.module["set_flood_mode_cmd"](object(), self.message)
        self.assertEqual(self.writes, [])
        self.assertEqual(len(self.replies), 4)

    async def test_normal_mode_uses_zero_duration(self):
        self.message.command = ["setfloodmode", "delete"]
        await self.module["set_flood_mode_cmd"](object(), self.message)
        self.assertEqual(self.writes, [("mode", -1001, "delete", 0)])

    async def test_non_admin_cannot_change_flood_action(self):
        self.admin_allowed[0] = False
        self.message.command = ["setfloodmode", "ban"]
        await self.module["set_flood_mode_cmd"](object(), self.message)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.replies, [])

    async def test_clear_flood_toggle_persists_and_reports_status(self):
        handler = self.module["clear_flood_cmd"]
        self.message.command = ["clearflood", "on"]
        await handler(object(), self.message)
        self.message.command = ["clearflood", "off"]
        await handler(object(), self.message)
        self.assertEqual(self.writes, [("clear", -1001, True), ("clear", -1001, False)])

        self.message.command = ["clearflood"]
        await handler(object(), self.message)
        self.assertIn("/clearflood on", self.replies[-1])

    async def test_non_admin_cannot_change_clear_flood(self):
        self.admin_allowed[0] = False
        self.message.command = ["clearflood", "on"]
        await self.module["clear_flood_cmd"](object(), self.message)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.replies, [])


if __name__ == "__main__":
    unittest.main()

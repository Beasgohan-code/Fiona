"""Contract tests for Guardian delay parsing, privilege gates, and watcher wiring."""

from __future__ import annotations

import ast
import copy
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "music/AoiMusic/utils/manage_helpers.py"
GUARDIAN = ROOT / "music/AoiMusic/plugins/manage/guardian.py"
PURGE = ROOT / "music/AoiMusic/plugins/manage/purge.py"
SECURITY = ROOT / "music/AoiMusic/plugins/manage/security.py"


def _load_function(path: Path, name: str, namespace: dict | None = None):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(
        item for item in tree.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name
    )
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    values = dict(namespace or {})
    exec(compile(module, str(path), "exec"), values)
    return values[name]


def _load_async_handler(path: Path, name: str, namespace: dict):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(
        item for item in tree.body
        if isinstance(item, ast.AsyncFunctionDef) and item.name == name
    )
    node = copy.deepcopy(node)
    node.decorator_list = []
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    values = dict(namespace)
    exec(compile(module, str(path), "exec"), values)
    return values[name]


class GuardianParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse(HELPERS.read_text(encoding="utf-8"))
        delay_regex = next(
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(getattr(target, "id", None) == "_GUARDIAN_DELAY_RE" for target in node.targets)
        )
        parser = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "parse_guardian_delay"
        )
        module = ast.Module(body=[delay_regex, parser], type_ignores=[])
        ast.fix_missing_locations(module)
        namespace = {"re": re, "Optional": Optional}
        exec(compile(module, str(HELPERS), "exec"), namespace)
        cls.parse_delay = staticmethod(namespace["parse_guardian_delay"])

    def test_accepts_one_minute_through_six_hours_and_off(self):
        self.assertEqual(self.parse_delay("1m"), 60)
        self.assertEqual(self.parse_delay("30M"), 1800)
        self.assertEqual(self.parse_delay("6h"), 21600)
        self.assertEqual(self.parse_delay("360m"), 21600)
        self.assertEqual(self.parse_delay("off"), 0)

    def test_rejects_out_of_range_or_malformed_delays(self):
        for value in ("", "0m", "59s", "7h", "361m", "1h30m", "-1m", "1.5h"):
            with self.subTest(value=value):
                self.assertIsNone(self.parse_delay(value))


class GuardianPermissionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.can_manage = staticmethod(_load_function(
            HELPERS,
            "can_manage_guardian",
            {
                "config": SimpleNamespace(OWNER_ID=[100]),
                "ChatMemberStatus": SimpleNamespace(OWNER="owner", ADMINISTRATOR="administrator"),
                "Client": object,
                "Message": object,
            },
        ))

    async def test_bot_owner_can_configure_without_chat_admin_lookup(self):
        class Client:
            async def get_chat_member(self, *_args):
                raise AssertionError("bot owner should not need membership lookup")

        message = SimpleNamespace(
            from_user=SimpleNamespace(id=100),
            sender_chat=None,
            chat=SimpleNamespace(id=-1001),
        )
        self.assertTrue(await self.can_manage(Client(), message))

    async def test_chat_owner_is_allowed(self):
        class Client:
            async def get_chat_member(self, _chat_id, _user_id):
                return SimpleNamespace(status="owner", privileges=None)

        message = SimpleNamespace(
            from_user=SimpleNamespace(id=201),
            sender_chat=None,
            chat=SimpleNamespace(id=-1001),
        )
        self.assertTrue(await self.can_manage(Client(), message))

    async def test_admin_requires_both_ban_and_add_admin_rights(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=202),
            sender_chat=None,
            chat=SimpleNamespace(id=-1001),
        )

        class Client:
            privileges = SimpleNamespace(can_restrict_members=True, can_promote_members=True)

            async def get_chat_member(self, _chat_id, _user_id):
                return SimpleNamespace(status="administrator", privileges=self.privileges)

        self.assertTrue(await self.can_manage(Client(), message))
        Client.privileges = SimpleNamespace(can_restrict_members=True, can_promote_members=False)
        self.assertFalse(await self.can_manage(Client(), message))
        Client.privileges = SimpleNamespace(can_restrict_members=False, can_promote_members=True)
        self.assertFalse(await self.can_manage(Client(), message))

    async def test_regular_member_and_anonymous_admin_are_denied(self):
        class Client:
            async def get_chat_member(self, _chat_id, _user_id):
                return SimpleNamespace(status="member", privileges=None)

        message = SimpleNamespace(
            from_user=SimpleNamespace(id=203),
            sender_chat=None,
            chat=SimpleNamespace(id=-1001),
        )
        self.assertFalse(await self.can_manage(Client(), message))
        message.sender_chat = SimpleNamespace(id=-1001)
        self.assertFalse(await self.can_manage(Client(), message))


class GuardianWatcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_media_watcher_schedules_configured_delay_and_skips_permitted_user(self):
        get_settings = AsyncMock(
            return_value={"guardian_on": True, "guardian_media_delay": 600}
        )
        is_exempt = AsyncMock(return_value=False)
        schedule = AsyncMock()
        delay_seconds = _load_function(
            GUARDIAN,
            "_delay_seconds",
            {"_DEFAULT_DELAY_SECONDS": 60, "_MAX_DELAY_SECONDS": 21600},
        )
        has_media = _load_function(
            GUARDIAN,
            "_has_guardian_media",
            {"Message": object, "_MEDIA_FIELDS": ("photo", "video", "voice", "audio", "document")},
        )
        watcher = _load_async_handler(
            GUARDIAN,
            "guardian_media_watcher",
            {
                "Message": object,
                "get_chat_settings": get_settings,
                "_has_guardian_media": has_media,
                "_is_exempt": is_exempt,
                "_delay_seconds": delay_seconds,
                "_GUARDIAN_MEDIA_DELAY": "guardian_media_delay",
                "schedule_message_deletion": schedule,
            },
        )
        client = object()
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=42, is_bot=False),
            chat=SimpleNamespace(id=-1001),
            id=73,
            photo=object(),
        )
        await watcher(client, message)
        schedule.assert_awaited_once_with(client, -1001, 73, 600)

        schedule.reset_mock()
        is_exempt.return_value = True
        await watcher(client, message)
        schedule.assert_not_awaited()

    async def test_edit_watcher_schedules_edit_delay_and_is_guard_scoped(self):
        settings = {"guardian_on": True, "guardian_edit_delay": 3600}
        get_settings = AsyncMock(return_value=settings)
        is_exempt = AsyncMock(return_value=False)
        schedule = AsyncMock()
        delay_seconds = _load_function(
            GUARDIAN,
            "_delay_seconds",
            {"_DEFAULT_DELAY_SECONDS": 60, "_MAX_DELAY_SECONDS": 21600},
        )
        watcher = _load_async_handler(
            GUARDIAN,
            "guardian_edit_watcher",
            {
                "Message": object,
                "get_chat_settings": get_settings,
                "_is_exempt": is_exempt,
                "_delay_seconds": delay_seconds,
                "_GUARDIAN_EDIT_DELAY": "guardian_edit_delay",
                "schedule_message_deletion": schedule,
            },
        )
        client = object()
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=42, is_bot=False),
            chat=SimpleNamespace(id=-1001),
            id=74,
        )
        await watcher(client, message)
        schedule.assert_awaited_once_with(client, -1001, 74, 3600)

        schedule.reset_mock()
        settings["guardian_on"] = False
        await watcher(client, message)
        schedule.assert_not_awaited()


class GuardianIntegrationTests(unittest.TestCase):
    def test_commands_have_slash_and_dot_prefixes_and_use_durable_scheduler(self):
        source = GUARDIAN.read_text(encoding="utf-8")
        for command in (
            "guard",
            "setdelay",
            "mediadelay",
            "permit",
            "unpermit",
            "permitlist",
        ):
            with self.subTest(command=command):
                self.assertIn(f'filters.command("{command}", prefixes=_GUARDIAN_PREFIXES)', source)
        self.assertIn('_GUARDIAN_PREFIXES = ["/", "."]', source)
        self.assertIn("schedule_message_deletion(client, chat_id, message.id, delay)", source)
        self.assertIn('"guardian_permitted"', source)
        self.assertIn('"photo"', source)
        self.assertIn('"video"', source)
        self.assertIn('"voice"', source)
        self.assertIn('"audio"', source)
        self.assertIn('"document"', source)
        self.assertIn("is_user_admin(client, chat_id, user_id)", source)

    def test_combined_delays_edit_only_and_media_only_updates(self):
        guardian = GUARDIAN.read_text(encoding="utf-8")
        purge = PURGE.read_text(encoding="utf-8")
        setdelay = guardian.split("async def setdelay_cmd", 1)[1].split("@app.on_message", 1)[0]
        mediadelay = guardian.split("async def mediadelay_cmd", 1)[1].split("@app.on_message", 1)[0]
        editdelay = purge.split("async def editdelay_cmd", 1)[1].split("@app.on_message", 1)[0]
        self.assertIn("_GUARDIAN_EDIT_DELAY: seconds", setdelay)
        self.assertIn("_GUARDIAN_MEDIA_DELAY: seconds", setdelay)
        self.assertIn("_GUARDIAN_MEDIA_DELAY, seconds", mediadelay)
        self.assertNotIn("_GUARDIAN_EDIT_DELAY", mediadelay)
        self.assertIn('"guardian_edit_delay": seconds', editdelay)
        self.assertNotIn('"guardian_media_delay"', editdelay)

    def test_legacy_watchers_defer_to_guardian_and_allowlist(self):
        purge = PURGE.read_text(encoding="utf-8")
        security = SECURITY.read_text(encoding="utf-8")
        self.assertIn('if s.get("guardian_on") and is_media:', purge)
        self.assertIn('s.get("guardian_permitted")', purge)
        antiedit = security.split("async def antiedit_watcher", 1)[1].split("@app.on_message", 1)[0]
        self.assertIn('if s.get("guardian_on"):', antiedit)


if __name__ == "__main__":
    unittest.main()

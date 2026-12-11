"""Tests for the opt-in group channel-profile ban guard."""
from __future__ import annotations

import ast
import html
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SECURITY = ROOT / "music/AoiMusic/plugins/manage/security.py"


class _FakeLogger:
    def __init__(self):
        self.warnings = []

    def warning(self, message, *args):
        self.warnings.append((message, args))


def _load_antichannel():
    tree = ast.parse(SECURITY.read_text(encoding="utf-8"))
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_is_unlinked_channel_profile":
            nodes.append(node)
        elif isinstance(node, ast.AsyncFunctionDef) and node.name == "antichannel_watcher":
            node.decorator_list = []
            nodes.append(node)
    state = {"enabled": True, "logged": [], "settings_reads": 0}
    logger = _FakeLogger()

    async def get_chat_settings(_chat_id):
        state["settings_reads"] += 1
        return {"antichannel": state["enabled"]}

    async def log_mgmt_action(_client, _chat_id, text):
        state["logged"].append(text)

    namespace = {
        "Message": object,
        "get_chat_settings": get_chat_settings,
        "log_mgmt_action": log_mgmt_action,
        "logger": logger,
        "esc": html.escape,
        "pe": lambda *_args: "warning",
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SECURITY), "exec"), namespace)
    return namespace, state, logger


class AntichannelGuardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module, self.state, self.logger = _load_antichannel()
        self.banned = []
        self.deleted = []
        self.group = SimpleNamespace(linked_chat=None)

        async def get_chat(_chat_id):
            return self.group

        async def ban_chat_sender_chat(chat_id, sender_chat_id):
            self.banned.append((chat_id, sender_chat_id))

        self.client = SimpleNamespace(
            get_chat=get_chat,
            ban_chat_sender_chat=ban_chat_sender_chat,
        )
        self.message = SimpleNamespace(
            chat=SimpleNamespace(id=-1001),
            sender_chat=SimpleNamespace(id=-2002, title="External Channel"),
        )

        async def delete():
            self.deleted.append(self.message.sender_chat.id)

        self.message.delete = delete

    def test_group_and_linked_channel_profiles_are_exempt(self):
        should_ban = self.module["_is_unlinked_channel_profile"]
        self.assertFalse(should_ban(-1001, -1001))
        self.assertFalse(should_ban(-1001, -2002, -2002))
        self.assertTrue(should_ban(-1001, -3003, -2002))
        self.assertFalse(should_ban(-1001, "bad-id"))

    async def test_unlinked_channel_profile_is_banned_and_logged(self):
        await self.module["antichannel_watcher"](self.client, self.message)
        self.assertEqual(self.banned, [(-1001, -2002)])
        self.assertEqual(self.deleted, [-2002])
        self.assertEqual(len(self.state["logged"]), 1)
        self.assertIn("External Channel", self.state["logged"][0])

    async def test_linked_discussion_channel_is_not_banned(self):
        self.group.linked_chat = SimpleNamespace(id=-2002)
        await self.module["antichannel_watcher"](self.client, self.message)
        self.assertEqual(self.banned, [])
        self.assertEqual(self.deleted, [])

    async def test_disabled_guard_does_not_fetch_or_ban(self):
        self.state["enabled"] = False
        await self.module["antichannel_watcher"](self.client, self.message)
        self.assertEqual(self.state["settings_reads"], 1)
        self.assertEqual(self.banned, [])
        self.assertEqual(self.deleted, [])

    async def test_missing_sender_chat_api_falls_back_to_deleting_the_message(self):
        self.client.ban_chat_sender_chat = None
        await self.module["antichannel_watcher"](self.client, self.message)
        self.assertEqual(self.banned, [])
        self.assertEqual(self.deleted, [-2002])
        self.assertTrue(self.logger.warnings)


if __name__ == "__main__":
    unittest.main()

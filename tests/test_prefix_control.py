"""Owner-only controls for persistent prefix-free command mode."""
import ast
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

OWNER = Path(__file__).resolve().parents[1] / "waifu/aoiwaifu/modules/owner.py"


def load_handlers(control):
    tree = ast.parse(OWNER.read_text(encoding="utf-8"))
    names = {"prefix_control_command", "prefix_control_callback"}
    nodes = [node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name in names]
    for node in nodes:
        node.decorator_list = []
        node.returns = None
        for arg in node.args.args:
            arg.annotation = None
    scope = {"OWNER_ID": 123, "plain_command_control": control, "logger": logging.getLogger("owner-test"),
             "reply_panel": AsyncMock(), "edit_panel": AsyncMock(return_value=True),
             "rich_card": lambda title, body, emoji: body,
             "_prefix_control_text": lambda notice="": notice,
             "_prefix_control_markup": lambda: "keyboard"}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(OWNER), "exec"), scope)
    return scope


class OwnerPrefixTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_owner_can_change_and_buttons_set_explicit_state(self):
        control = SimpleNamespace(enabled=True, set_enabled=AsyncMock())
        module = load_handlers(control)
        query = SimpleNamespace(from_user=SimpleNamespace(id=99), data="ownerprefix:off",
                                message=object(), answer=AsyncMock())
        await module["prefix_control_callback"](None, query)
        control.set_enabled.assert_not_awaited()
        self.assertTrue(query.answer.await_args.kwargs["show_alert"])
        query.from_user.id = 123
        await module["prefix_control_callback"](None, query)
        control.set_enabled.assert_awaited_once_with(False)
        module["edit_panel"].assert_awaited_once()

    async def test_failed_save_does_not_report_success(self):
        control = SimpleNamespace(enabled=True, set_enabled=AsyncMock(side_effect=RuntimeError("db")))
        module = load_handlers(control)
        query = SimpleNamespace(from_user=SimpleNamespace(id=123), data="ownerprefix:off",
                                message=object(), answer=AsyncMock())
        with self.assertLogs("owner-test", level="ERROR"):
            await module["prefix_control_callback"](None, query)
        self.assertIn("Couldn't save", query.answer.await_args.args[0])
        module["edit_panel"].assert_not_awaited()

    async def test_edit_failure_reports_saved_setting_and_reopen_hint(self):
        control = SimpleNamespace(enabled=True, set_enabled=AsyncMock())
        module = load_handlers(control)
        module["edit_panel"].return_value = False
        query = SimpleNamespace(from_user=SimpleNamespace(id=123), data="ownerprefix:off",
                                message=object(), answer=AsyncMock())
        await module["prefix_control_callback"](None, query)
        control.set_enabled.assert_awaited_once_with(False)
        self.assertIn("Setting saved", query.answer.await_args.args[0])
        self.assertIn("/prefixcontrol", query.answer.await_args.args[0])
        self.assertTrue(query.answer.await_args.kwargs["show_alert"])

    async def test_private_command_accepts_direct_on_and_status(self):
        control = SimpleNamespace(enabled=False, set_enabled=AsyncMock())
        module = load_handlers(control)
        message = SimpleNamespace(from_user=SimpleNamespace(id=123), command=["prefixcontrol", "on"])
        await module["prefix_control_command"](None, message)
        control.set_enabled.assert_awaited_once_with(True)
        message.command = ["prefixcontrol"]
        await module["prefix_control_command"](None, message)
        self.assertEqual(control.set_enabled.await_count, 1)
        self.assertEqual(module["reply_panel"].await_count, 2)

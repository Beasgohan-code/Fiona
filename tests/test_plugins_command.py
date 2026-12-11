"""Owner authorization and command routing for `/plugins` controls."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
COMMAND_PATH = ROOT / "waifu/aoiwaifu/modules/plugins.py"


class _Filter:
    def __and__(self, _other):
        return self

    def __or__(self, _other):
        return self


class _App:
    def on_message(self, *_args, **_kwargs):
        return lambda function: function


class _FakeManager:
    def __init__(self):
        self.calls = []

    def summary(self):
        return [
            {
                "name": "fun",
                "version": "1.0.0",
                "description": "Social interactions",
                "commands": ("hug", "kiss"),
                "enabled": True,
                "loaded": True,
                "error": "",
            }
        ]

    async def enable(self, name):
        self.calls.append(("enable", name))
        return True

    async def disable(self, name):
        self.calls.append(("disable", name))
        return True

    async def reload_plugin(self, name):
        self.calls.append(("reload", name))
        return True


class _FakeMessage:
    def __init__(self, command, user_id):
        self.command = command
        self.from_user = types.SimpleNamespace(id=user_id)
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return self


def _load_command():
    fake_manager = _FakeManager()
    manager_errors = types.ModuleType("aoiwaifu.unit.plugin_manager")
    manager_errors.PluginManagerError = type("PluginManagerError", (RuntimeError,), {})
    manager_errors.plugin_manager = fake_manager
    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.__path__ = []
    aoiwaifu.OWNER_ID = 42
    aoiwaifu.app = _App()
    unit = types.ModuleType("aoiwaifu.unit")
    unit.__path__ = []
    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")

    async def reply_panel(message, content, **kwargs):
        return await message.reply_text(content, **kwargs)

    rich_ui.reply_panel = reply_panel
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.filters = types.SimpleNamespace(
        command=lambda _commands: _Filter(),
        private=_Filter(),
        group=_Filter(),
    )
    pyrogram_enums = types.ModuleType("pyrogram.enums")
    pyrogram_enums.ParseMode = types.SimpleNamespace(HTML="HTML")
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = object
    stubs = {
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit,
        "aoiwaifu.unit.plugin_manager": manager_errors,
        "aoiwaifu.unit.rich_ui": rich_ui,
        "pyrogram": pyrogram,
        "pyrogram.enums": pyrogram_enums,
        "pyrogram.types": pyrogram_types,
    }
    module = types.ModuleType("plugins_command_under_test")
    with patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location(module.__name__, COMMAND_PATH)
        spec.loader.exec_module(module)
    return module, fake_manager


class PluginCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_owner_can_start_and_stop_a_plugin(self):
        module, manager = _load_command()
        stranger = _FakeMessage(["plugins", "start", "fun"], 99)
        await module.plugin_manager_command(None, stranger)
        self.assertEqual(manager.calls, [])
        self.assertIn("Only the configured bot owner", stranger.replies[-1][0])

        owner = _FakeMessage(["plugins", "start", "fun"], 42)
        await module.plugin_manager_command(None, owner)
        self.assertEqual(manager.calls, [("enable", "fun")])
        self.assertIn("started", owner.replies[-1][0])
        self.assertIn("/plugins stop", owner.replies[-1][0])

        owner.command = ["plugin", "stop", "fun"]
        await module.plugin_manager_command(None, owner)
        self.assertEqual(manager.calls[-1], ("disable", "fun"))
        self.assertIn("stopped", owner.replies[-1][0])

    async def test_list_and_info_escape_plugin_metadata(self):
        module, _manager = _load_command()
        owner = _FakeMessage(["plugins"], 42)
        await module.plugin_manager_command(None, owner)
        self.assertIn("<b>fun</b>", owner.replies[-1][0])
        self.assertIn("/hug, /kiss", owner.replies[-1][0])

        owner.command = ["plugins", "info", "fun"]
        await module.plugin_manager_command(None, owner)
        self.assertIn("Social interactions", owner.replies[-1][0])
        self.assertIn("Lifecycle: <code>running</code>", owner.replies[-1][0])


if __name__ == "__main__":
    unittest.main()

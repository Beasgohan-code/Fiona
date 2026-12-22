"""Owner authorization and interactive table/keyboard controls for `/plugins`."""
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


class _Markup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


class _App:
    def on_message(self, *_args, **_kwargs):
        return lambda function: function

    def on_callback_query(self, *_args, **_kwargs):
        return lambda function: function


class _FakeManager:
    def __init__(self):
        self.calls = []
        self.items = [
            {
                "name": "fun",
                "version": "1.0.0",
                "description": "Social interactions",
                "entry": "plugin.py",
                "commands": ("hug", "kiss"),
                "enabled_by_default": True,
                "tags": ("social",),
                "enabled": True,
                "loaded": True,
                "error": "",
                "optional_env": (),
            }
        ]

    def summary(self):
        return [dict(item) for item in self.items]

    async def enable(self, name):
        self.calls.append(("enable", name))
        item = next(item for item in self.items if item["name"] == name)
        item.update(enabled=True, loaded=True, error="")
        return True

    async def disable(self, name):
        self.calls.append(("disable", name))
        item = next(item for item in self.items if item["name"] == name)
        item.update(enabled=False, loaded=False)
        return True

    async def reload_plugin(self, name):
        self.calls.append(("reload", name))
        return True


class _FakeMessage:
    def __init__(self, command, user_id):
        self.command = command
        self.from_user = types.SimpleNamespace(id=user_id)
        self.chat = types.SimpleNamespace(id=-10042)
        self.id = 77
        self.replies = []
        self.edits = []
        self.markup_edits = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        return self

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))
        return self

    async def edit_reply_markup(self, **kwargs):
        self.markup_edits.append(kwargs)
        return self


class _FakeQuery:
    def __init__(self, data, user_id, message=None):
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id)
        self.message = message or _FakeMessage(["plugins"], user_id)
        self.answers = []

    async def answer(self, text="", **kwargs):
        self.answers.append((text, kwargs))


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

    async def edit_panel(message, content, reply_markup=None):
        await message.edit_text(content, reply_markup=reply_markup)
        return True

    def rich_card(title, body, emoji=None):
        return f"<h4>{emoji or ''} {title}</h4>\n{body}"

    def rich_table(headers, rows):
        header = " | ".join(headers)
        values = "\n".join(" | ".join(str(cell) for cell in row) for row in rows)
        return f"<table><thead>{header}</thead><tbody>{values}</tbody></table>"

    def premium_button(text, **kwargs):
        return types.SimpleNamespace(text=text, **kwargs)

    rich_ui.reply_panel = reply_panel
    rich_ui.edit_panel = edit_panel
    rich_ui.rich_card = rich_card
    rich_ui.rich_table = rich_table
    rich_ui.premium_button = premium_button

    pyrogram = types.ModuleType("pyrogram")
    pyrogram.filters = types.SimpleNamespace(
        command=lambda _commands: _Filter(),
        private=_Filter(),
        group=_Filter(),
        regex=lambda _pattern: _Filter(),
    )
    pyrogram_enums = types.ModuleType("pyrogram.enums")
    pyrogram_enums.ParseMode = types.SimpleNamespace(HTML="HTML")
    pyrogram_types = types.ModuleType("pyrogram.types")
    pyrogram_types.Message = object
    pyrogram_types.CallbackQuery = object
    pyrogram_types.InlineKeyboardMarkup = _Markup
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
    async def test_plugin_buttons_use_one_icon_and_accessible_state_text(self):
        module, manager = _load_command()
        buttons = module._plugin_list_markup().inline_keyboard[0]
        self.assertEqual([button.text for button in buttons], ["fun · Running", "Info"])
        details = module._plugin_info_markup("fun").inline_keyboard[0]
        self.assertEqual([button.text for button in details], ["Disable", "Reload"])
        manager.items[0]["enabled"] = False
        self.assertEqual(module._plugin_list_markup().inline_keyboard[0][0].text, "fun · Stopped")
        self.assertEqual(module._plugin_info_markup("fun").inline_keyboard[0][0].text, "Enable")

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
        self.assertIn("/plugins start|stop|reload", owner.replies[-1][0])

        owner.command = ["plugin", "stop", "fun"]
        await module.plugin_manager_command(None, owner)
        self.assertEqual(manager.calls[-1], ("disable", "fun"))
        self.assertIn("stopped", owner.replies[-1][0])

    async def test_list_and_info_escape_plugin_metadata(self):
        module, manager = _load_command()
        manager.items[0]["version"] = "1<&"
        manager.items[0]["description"] = "Social <b>interactions</b>"
        manager.items[0]["commands"] = ("hug<&", "kiss")
        owner = _FakeMessage(["plugins"], 42)
        await module.plugin_manager_command(None, owner)
        self.assertIn("<table>", owner.replies[-1][0])
        self.assertIn("Plugin | Ver | State | Commands", owner.replies[-1][0])
        self.assertIn("<b>fun</b>", owner.replies[-1][0])
        self.assertIn("v1&lt;&amp;", owner.replies[-1][0])
        self.assertIn("/hug&lt;&amp;", owner.replies[-1][0])
        self.assertIn("/kiss", owner.replies[-1][0])
        markup = owner.replies[-1][1]["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].text, "fun · Running")
        self.assertEqual(markup.inline_keyboard[0][0].style, "SUCCESS")
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, "pluginmgr:toggle:fun:0:list")
        self.assertEqual(markup.inline_keyboard[0][1].callback_data, "pluginmgr:info:fun:0")

        owner.command = ["plugins", "info", "fun"]
        await module.plugin_manager_command(None, owner)
        self.assertIn("Social &lt;b&gt;interactions&lt;/b&gt;", owner.replies[-1][0])
        self.assertIn("Lifecycle", owner.replies[-1][0])
        self.assertIn("<code>loaded</code>", owner.replies[-1][0])
        self.assertIn("Manifest default", owner.replies[-1][0])
        self.assertIn("social", owner.replies[-1][0])
        self.assertIn("<table>", owner.replies[-1][0])

    async def test_non_owner_cannot_use_inline_plugin_controls(self):
        module, manager = _load_command()
        query = _FakeQuery("pluginmgr:toggle:fun:0:list", 99)

        await module.plugin_manager_callback(None, query)

        self.assertEqual(manager.calls, [])
        self.assertEqual(query.answers[-1][1], {"show_alert": True})
        self.assertIn("Only the configured bot owner", query.answers[-1][0])

    async def test_owner_toggle_callback_updates_state_and_table(self):
        module, manager = _load_command()
        panel = _FakeMessage(["plugins"], 42)
        query = _FakeQuery("pluginmgr:toggle:fun:0:list", 42, panel)

        await module.plugin_manager_callback(None, query)

        self.assertEqual(manager.calls, [("disable", "fun")])
        self.assertTrue(query.answers)
        self.assertIn("<table>", panel.edits[-1][0])
        self.assertIn("🔴 Stopped", panel.edits[-1][0])
        self.assertEqual(panel.edits[-1][1]["reply_markup"].inline_keyboard[0][0].callback_data, "pluginmgr:toggle:fun:0:list")

    async def test_info_reload_and_back_controls_are_interactive(self):
        module, manager = _load_command()
        panel = _FakeMessage(["plugins"], 42)
        query = _FakeQuery("pluginmgr:info:fun:0", 42, panel)

        await module.plugin_manager_callback(None, query)

        self.assertIn("Social interactions", panel.edits[-1][0])
        self.assertIn("Lifecycle", panel.edits[-1][0])
        self.assertIn("<code>loaded</code>", panel.edits[-1][0])
        markup = panel.edits[-1][1]["reply_markup"].inline_keyboard
        self.assertEqual(markup[0][1].callback_data, "pluginmgr:reload:fun:0:info")
        self.assertEqual(markup[1][0].callback_data, "pluginmgr:list:0")
        self.assertEqual(manager.calls, [])

    async def test_info_actions_keep_the_detail_view_and_report_results(self):
        module, manager = _load_command()
        panel = _FakeMessage(["plugins"], 42)
        reload_query = _FakeQuery("pluginmgr:reload:fun:0:info", 42, panel)

        await module.plugin_manager_callback(None, reload_query)

        self.assertEqual(manager.calls, [("reload", "fun")])
        self.assertIn("✅ fun reloaded.", panel.edits[-1][0])
        self.assertIn("Social interactions", panel.edits[-1][0])
        self.assertEqual(
            panel.edits[-1][1]["reply_markup"].inline_keyboard[0][0].callback_data,
            "pluginmgr:toggle:fun:0:info",
        )

        stop_query = _FakeQuery("pluginmgr:toggle:fun:0:info", 42, panel)
        await module.plugin_manager_callback(None, stop_query)

        self.assertEqual(manager.calls[-1], ("disable", "fun"))
        self.assertIn("<code>not loaded</code>", panel.edits[-1][0])
        self.assertIn("✅ fun stopped.", panel.edits[-1][0])

    async def test_close_and_invalid_callbacks_are_handled(self):
        module, manager = _load_command()
        panel = _FakeMessage(["plugins"], 42)
        close_query = _FakeQuery("pluginmgr:close", 42, panel)

        await module.plugin_manager_callback(None, close_query)

        self.assertEqual(panel.markup_edits[-1], {"reply_markup": None})
        self.assertEqual(manager.calls, [])

        invalid_query = _FakeQuery("pluginmgr:toggle:fun:invalid:list", 42, panel)
        await module.plugin_manager_callback(None, invalid_query)
        self.assertEqual(invalid_query.answers[-1][1], {"show_alert": True})
        self.assertEqual(manager.calls, [])

    async def test_list_paginates_and_clamps_stale_page_callbacks(self):
        module, manager = _load_command()
        manager.items = [
            {
                "name": f"plugin{i}",
                "version": "1.0.0",
                "description": "fixture",
                "commands": ("status",),
                "enabled": False,
                "loaded": False,
                "error": "",
                "optional_env": (),
            }
            for i in range(14)
        ]
        panel = _FakeMessage(["plugins"], 42)
        query = _FakeQuery("pluginmgr:list:999", 42, panel)

        await module.plugin_manager_callback(None, query)

        self.assertIn("page <code>2/2</code>", panel.edits[-1][0])
        self.assertEqual(panel.edits[-1][1]["reply_markup"].inline_keyboard[0][0].callback_data, "pluginmgr:toggle:plugin12:1:list")
        self.assertIsNone(module._parse_callback("pluginmgr:toggle:fun:nope:list"))


if __name__ == "__main__":
    unittest.main()

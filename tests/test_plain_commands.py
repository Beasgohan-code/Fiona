"""Prefix-free commands use normal filters and never swallow wizard replies."""
import ast
import logging
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fiona_shared.plain_commands import PlainCommandControl, is_plain_command, plain_command_control, register_commands
from fiona_shared.replies import is_wizard_reply

ROOT = Path(__file__).resolve().parents[1]


class PlainCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_multilingual_filter_matches_english_and_checks_mentions(self):
        tree = ast.parse((ROOT / "music/strings/__init__.py").read_text())
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "command")

        class FakeFilters:
            @staticmethod
            def create(func, name, **kwargs):
                return SimpleNamespace(func=func, **kwargs)

        tables = {"en": {"PLAY": ["play", "vplay"]}, "es": {"PLAY": ["reproducir"]}}
        ns = {"Union": object(), "List": __import__("typing").List, "Client": object,
              "Message": object, "filters": FakeFilters, "commands": tables,
              "register_commands": register_commands, "plain_command_control": plain_command_control, "EXTRA_COMMAND_PREFIXES": ("!", "nyxa "),
              "get_lang": AsyncMock(return_value="en"), "get_string": lambda _: {},
              "is_maintenance_active": AsyncMock(return_value=False), "SUDOERS": set(),
              "get_command": lambda lang: tables[lang], "ChatType": SimpleNamespace(PRIVATE="private"),
              "LOGGER": logging.getLogger("plain-test"), "re": re}
        # Annotation evaluation is not relevant to the filter itself.
        fn.returns = None
        for arg in fn.args.args:
            arg.annotation = None
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "strings", "exec"), ns)
        flt = ns["command"]("PLAY")
        client = SimpleNamespace(me=SimpleNamespace(username="NyxaBot"))
        msg = SimpleNamespace(text="play some song", caption=None, chat=SimpleNamespace(id=1, type="group"),
                              from_user=SimpleNamespace(id=2), command=None)
        self.assertTrue(await flt.func(flt, client, msg))
        self.assertEqual(msg.command, ["play", "some", "song"])
        msg.text = "play@other song"
        self.assertFalse(await flt.func(flt, client, msg))
        msg.text = "playing song"
        self.assertFalse(await flt.func(flt, client, msg))
        msg.text = "/play@NyxaBot song"
        self.assertTrue(await flt.func(flt, client, msg))
        self.assertEqual(msg.command, ["play", "song"])
        self.assertTrue(is_plain_command("reproducir canción"))
        try:
            plain_command_control.enabled = False
            msg.text = "play song"
            self.assertFalse(await flt.func(flt, client, msg))
            msg.text = "/play song"
            self.assertTrue(await flt.func(flt, client, msg))
            msg.text = "!play song"
            self.assertTrue(await flt.func(flt, client, msg))
        finally:
            plain_command_control.enabled = True

    async def test_wizards_do_not_consume_registered_bare_commands(self):
        import time
        register_commands(["play", "start"])
        sessions = {1: {"step": "name", "prompt_id": 4, "user_id": 7, "chat_id": 8,
                        "created": time.monotonic()}}
        msg = SimpleNamespace(text="play song", caption=None, reply_to_message_id=4,
                              from_user=SimpleNamespace(id=7), chat=SimpleNamespace(id=8))
        self.assertFalse(is_wizard_reply(msg, sessions, {"name"}, 60))
        msg.text = "new name"
        self.assertTrue(is_wizard_reply(msg, sessions, {"name"}, 60))

    async def test_real_cbgram_filter_when_installed(self):
        try:
            import pyrogram.filters as filters
        except ImportError:
            self.skipTest("cbgram not installed")
        import importlib.util
        spec = importlib.util.spec_from_file_location("plain_compat_test", ROOT / "music/AoiMusic/errors_compat.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        # The unified runtime installs both wrappers; exercise their real order.
        fix_path = ROOT / "waifu/aoiwaifu/unit/aoi_parse_fix.py"
        tree = ast.parse(fix_path.read_text(encoding="utf-8"))
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "install_command_prefix_patch")
        scope = {"_PREFIX_PATCHED": False, "EXTRA_COMMAND_PREFIXES": ("!", "nyxa "),
                 "logger": logging.getLogger("plain-test")}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(fix_path), "exec"), scope)
        scope["install_command_prefix_patch"]()
        flt = filters.command(["plaincheck"])
        bare = filters.command(["plaincheck"], prefixes="")
        msg = SimpleNamespace(text="plaincheck example", caption=None, command=None)
        self.assertTrue(await flt(SimpleNamespace(me=SimpleNamespace(username="NyxaBot")), msg))
        self.assertEqual(msg.command, ["plaincheck", "example"])
        try:
            plain_command_control.enabled = False
            self.assertFalse(await flt(SimpleNamespace(me=SimpleNamespace(username="NyxaBot")), msg))
            self.assertFalse(await bare(SimpleNamespace(me=SimpleNamespace(username="NyxaBot")), msg))
            msg.text = "/plaincheck example"
            self.assertTrue(await flt(SimpleNamespace(me=SimpleNamespace(username="NyxaBot")), msg))
            self.assertEqual(msg.command, ["plaincheck", "example"])
            msg.text = "!plaincheck example"
            self.assertTrue(await flt(SimpleNamespace(me=SimpleNamespace(username="NyxaBot")), msg))
            plain_command_control.enabled = True
            msg.text = "plaincheck example"
            self.assertTrue(await flt(SimpleNamespace(me=SimpleNamespace(username="NyxaBot")), msg))
        finally:
            plain_command_control.enabled = True

    async def test_persisted_setting_and_failed_write(self):
        store = SimpleNamespace(find_one=AsyncMock(return_value={"enabled": False}), update_one=AsyncMock())
        control = PlainCommandControl()
        await control.initialize(store)
        self.assertFalse(control.enabled)
        await control.set_enabled(True)
        store.update_one.assert_awaited_once_with({"_id": "plain_commands"}, {"$set": {"enabled": True}}, upsert=True)
        self.assertTrue(control.enabled)
        store.update_one.side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            await control.set_enabled(False)
        self.assertTrue(control.enabled)
        other = PlainCommandControl()
        store.find_one.side_effect = RuntimeError("offline")
        with self.assertLogs("fiona_shared.plain_commands", level="WARNING"):
            await other.initialize(store)
        self.assertFalse(other.enabled)

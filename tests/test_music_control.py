"""Music control transitions must not leave enabled state on failures."""
import asyncio
import unittest

from fiona_shared.music_control import MusicController


class Store:
    def __init__(self, enabled=None):
        self.value = enabled
        self.fail_write = False

    async def find_one(self, query):
        return None if self.value is None else {"enabled": self.value}

    async def update_one(self, query, update, upsert=False):
        if self.fail_write:
            raise RuntimeError("database unavailable")
        self.value = update["$set"]["enabled"]


class MusicControlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.controller = MusicController()
        self.store = Store(False)
        self.events = []

        async def start():
            self.events.append("start")

        async def stop():
            self.events.append("stop")

        self.controller.configure(start, stop, self.store)

    async def test_persisted_off_and_live_toggle(self):
        await self.controller.initialize()
        self.assertFalse(self.controller.enabled)
        await self.controller.set_enabled(True)
        self.assertTrue(self.controller.enabled)
        self.assertTrue(self.store.value)
        await self.controller.set_enabled(False)
        self.assertFalse(self.controller.enabled)
        self.assertFalse(self.store.value)
        self.assertEqual(self.events, ["start", "stop"])

    async def test_failed_persistence_does_not_enable_music(self):
        self.store.fail_write = True
        with self.assertRaises(RuntimeError):
            await self.controller.set_enabled(True)
        self.assertFalse(self.controller.enabled)
        self.assertEqual(self.events, ["start", "stop"])

    async def test_failed_start_cleans_up(self):
        async def broken():
            raise RuntimeError("assistant failed")
        self.controller.configure(broken, self.controller._stop, self.store)
        with self.assertRaises(RuntimeError):
            await self.controller.set_enabled(True)
        self.assertFalse(self.controller.enabled)
        self.assertEqual(self.events, ["stop"])
        self.assertFalse(self.store.value)

    async def test_failed_off_persistence_keeps_music_running(self):
        await self.controller.set_enabled(True)
        self.store.fail_write = True
        with self.assertRaises(RuntimeError):
            await self.controller.set_enabled(False)
        self.assertTrue(self.controller.enabled)
        self.assertEqual(self.events, ["start"])

    async def test_initialize_defaults_to_off_if_saved_state_unavailable(self):
        async def broken(_query):
            raise RuntimeError("offline")
        self.store.find_one = broken
        await self.controller.initialize()
        self.assertFalse(self.controller.enabled)
        self.assertFalse(self.controller.desired)
        self.assertEqual(self.events, [])

    async def test_off_waits_for_inflight_playback_and_blocks_new_starts(self):
        await self.controller.set_enabled(True)
        async with self.controller.playback() as first:
            async with self.controller.playback() as second:
                self.assertTrue(first and second)
                task = asyncio.create_task(self.controller.set_enabled(False))
                await asyncio.sleep(0)
                self.assertFalse(self.controller.enabled)
                self.assertFalse(task.done())
                async with self.controller.playback() as allowed:
                    self.assertFalse(allowed)
        await task
        self.assertFalse(self.controller.enabled)

    async def test_already_on_does_not_stop_music_if_database_is_unavailable(self):
        await self.controller.set_enabled(True)
        self.store.fail_write = True
        await self.controller.set_enabled(True)
        self.assertTrue(self.controller.enabled)
        self.assertEqual(self.events, ["start"])



class OwnerCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_owner_can_toggle(self):
        import importlib.util
        import sys
        import types
        from pathlib import Path
        from unittest.mock import AsyncMock, patch

        class Filter:
            pass

        class App:
            def on_message(self, _filter):
                return lambda fn: fn

        pyrogram = types.ModuleType("pyrogram")
        pyrogram.filters = types.SimpleNamespace(command=lambda _: Filter())
        pyrogram_types = types.ModuleType("pyrogram.types")
        pyrogram_types.Message = object
        package = types.ModuleType("aoiwaifu")
        package.__path__ = []
        package.OWNER_ID = 123
        package.app = App()
        unit = types.ModuleType("aoiwaifu.unit")
        unit.__path__ = []
        ui = types.ModuleType("aoiwaifu.unit.rich_ui")
        ui.reply_panel = AsyncMock()
        ui.rich_card = lambda title, body, emoji: body
        modules = {"pyrogram": pyrogram, "pyrogram.types": pyrogram_types, "aoiwaifu": package,
                   "aoiwaifu.unit": unit, "aoiwaifu.unit.rich_ui": ui}
        path = Path(__file__).resolve().parents[1] / "waifu/aoiwaifu/modules/music_control.py"
        with patch.dict(sys.modules, modules):
            spec = importlib.util.spec_from_file_location("music_control_command_test", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with patch.object(module.music_control, "set_enabled", new_callable=AsyncMock) as toggle:
                message = types.SimpleNamespace(from_user=types.SimpleNamespace(id=99), command=["musiccontrol", "off"])
                await module.music_control_command(None, message)
                toggle.assert_not_awaited()
                self.assertIn("Only the bot owner", ui.reply_panel.await_args.args[1])
                message.from_user.id = 123
                await module.music_control_command(None, message)
                toggle.assert_awaited_once_with(False)


class AssistantLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_preserves_assistant_handlers_for_restart(self):
        import importlib.util
        import sys
        import types
        from pathlib import Path
        from unittest.mock import AsyncMock, patch

        pyrogram = types.ModuleType("pyrogram")
        pyrogram.Client = object
        pyrogram.enums = types.SimpleNamespace()
        errors = types.ModuleType("pyrogram.errors")
        errors.ChatWriteForbidden = type("ChatWriteForbidden", (Exception,), {})
        config = types.ModuleType("config")
        logger = types.ModuleType("fake_music.logging")
        logger.LOGGER = lambda _: None
        package = types.ModuleType("fake_music")
        package.__path__ = []
        core = types.ModuleType("fake_music.core")
        core.__path__ = []
        modules = {"pyrogram": pyrogram, "pyrogram.errors": errors, "config": config,
                   "fake_music": package, "fake_music.core": core, "fake_music.logging": logger}
        path = Path(__file__).resolve().parents[1] / "music/AoiMusic/core/userbot.py"
        with patch.dict(sys.modules, modules):
            spec = importlib.util.spec_from_file_location("fake_music.core.userbot", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            userbot = module.Userbot.__new__(module.Userbot)
            client = types.SimpleNamespace(stop=AsyncMock())
            userbot.clients = [client]
            await userbot.stop()
            client.stop.assert_awaited_once_with(clear_handlers=False)

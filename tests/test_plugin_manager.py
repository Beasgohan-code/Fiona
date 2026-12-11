"""Lifecycle and handler-isolation tests for the built-in plugin manager."""
from __future__ import annotations

import importlib
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_MANAGER_PATH = ROOT / "waifu/aoiwaifu/unit/plugin_manager.py"

_spec = importlib.util.spec_from_file_location("plugin_manager_under_test", PLUGIN_MANAGER_PATH)
_plugin_manager_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _plugin_manager_module
_spec.loader.exec_module(_plugin_manager_module)
PluginManager = _plugin_manager_module.PluginManager


class _AsyncCursor:
    def __init__(self, rows):
        self._rows = iter(rows)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._rows)
        except StopIteration:
            raise StopAsyncIteration


class _FakeCollection:
    def __init__(self, documents=()):
        self.documents = {row["_id"]: dict(row) for row in documents}

    def find(self, _query):
        return _AsyncCursor(list(self.documents.values()))

    async def update_one(self, query, update, upsert=False):
        key = query["_id"]
        document = self.documents.get(key)
        if document is None:
            if not upsert:
                return types.SimpleNamespace(matched_count=0)
            document = {"_id": key}
            self.documents[key] = document
        document.update(update.get("$set", {}))
        return types.SimpleNamespace(matched_count=1)


class _FakeClient:
    def __init__(self):
        self.dispatcher = types.SimpleNamespace(groups={})
        self.lifecycle = []

    def add_handler(self, handler, group=0):
        self.dispatcher.groups.setdefault(group, []).append(handler)

    def remove_handler(self, handler, group=0):
        handlers = self.dispatcher.groups[group]
        handlers.remove(handler)
        if not handlers:
            del self.dispatcher.groups[group]

    def registered_handlers(self):
        return [handler for handlers in self.dispatcher.groups.values() for handler in handlers]


class PluginManagerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fiona-plugins-")
        self.root = Path(self.temporary.name)
        self.prefix = f"fixture_plugins_{id(self):x}"
        self.package = self.root / self.prefix
        self.plugins_dir = self.package
        self.plugins_dir.mkdir(parents=True)
        (self.package / "__init__.py").write_text("", encoding="utf-8")
        sys.path.insert(0, str(self.root))
        importlib.invalidate_caches()
        for name, enabled in (("alpha", True), ("beta", False)):
            folder = self.plugins_dir / name
            folder.mkdir()
            (folder / "__init__.py").write_text("", encoding="utf-8")
            (folder / "plugin.yaml").write_text(
                f"name: {name}\nversion: 1.0.0\ndescription: Fixture {name}\n"
                f"entry: plugin.py\nenabled_by_default: {'true' if enabled else 'false'}\n"
                "commands:\n  - name: fixture\n",
                encoding="utf-8",
            )
            (folder / "plugin.py").write_text(
                "class Handler:\n"
                "    def __init__(self, callback):\n"
                "        self.callback = callback\n"
                "def handle(_client, _update):\n"
                "    return None\n"
                "handle.handlers = [(Handler(handle), 4)]\n"
                "async def startup(client):\n"
                f"    client.lifecycle.append(('startup', '{name}'))\n"
                "async def shutdown(client):\n"
                f"    client.lifecycle.append(('shutdown', '{name}'))\n",
                encoding="utf-8",
            )

    def tearDown(self):
        sys.path.remove(str(self.root))
        for name in list(sys.modules):
            if name == self.prefix or name.startswith(self.prefix + "."):
                sys.modules.pop(name, None)
        self.temporary.cleanup()

    def _manager(self, database=None):
        return PluginManager(
            plugins_dir=self.plugins_dir,
            database=database or _FakeCollection(),
            module_prefix=self.prefix,
        )

    async def test_persisted_state_controls_registration_and_start_stop_reload(self):
        database = _FakeCollection(
            [
                {"_id": "alpha", "enabled": False},
                {"_id": "beta", "enabled": True},
            ]
        )
        manager = self._manager(database)
        client = _FakeClient()

        self.assertEqual(await manager.initialize(client), 1)
        summary = manager.summary()
        self.assertEqual([row["name"] for row in summary if row["loaded"]], ["beta"])
        beta = next(row for row in summary if row["name"] == "beta")
        self.assertEqual(beta["entry"], "plugin.py")
        self.assertFalse(beta["enabled_by_default"])
        self.assertEqual(beta["tags"], ())
        self.assertEqual(len(client.registered_handlers()), 1)
        self.assertEqual(client.lifecycle, [("startup", "beta")])

        self.assertTrue(await manager.disable("beta"))
        self.assertEqual(client.registered_handlers(), [])
        self.assertEqual(client.lifecycle[-1], ("shutdown", "beta"))
        self.assertFalse(database.documents["beta"]["enabled"])

        self.assertTrue(await manager.enable("alpha"))
        alpha_handler = client.registered_handlers()[0]
        self.assertEqual(alpha_handler.callback.__module__, f"{self.prefix}.alpha.plugin")
        self.assertTrue(database.documents["alpha"]["enabled"])

        self.assertTrue(await manager.reload_plugin("alpha"))
        self.assertEqual(len(client.registered_handlers()), 1)
        self.assertIsNot(client.registered_handlers()[0], alpha_handler)
        self.assertEqual(client.lifecycle[-2:], [("shutdown", "alpha"), ("startup", "alpha")])

        self.assertEqual(await manager.unload_all(), 1)
        self.assertEqual(client.registered_handlers(), [])

    async def test_builtin_manifest_inventory_contains_the_integrated_repo_features(self):
        manager = PluginManager()
        found = manager.discover()
        self.assertTrue(
            {
                "wordseek",
                "wordgame",
                "arcade",
                "karma",
                "fun",
                "chatbot",
                "wordfilter",
                "stickers",
                "media_downloader",
            }.issubset(found)
        )

    async def test_manifest_validation_skips_mismatched_or_unsafe_folder_names(self):
        folder = self.plugins_dir / "broken"
        folder.mkdir()
        (folder / "plugin.py").write_text("raise AssertionError('must not import')\n", encoding="utf-8")
        (folder / "plugin.yaml").write_text(
            "name: ../outside\nentry: plugin.py\ncommands: [oops]\n", encoding="utf-8"
        )

        manager = self._manager()
        found = manager.discover()

        self.assertEqual(set(found), {"alpha", "beta"})
        self.assertIn("broken", manager.load_errors)
        self.assertFalse(any(name.startswith(self.prefix + ".broken") for name in sys.modules))


if __name__ == "__main__":
    unittest.main()

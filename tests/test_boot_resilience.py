"""Boot-resilience pins: one bad plugin must never take down the whole bot.

A deployment can go fully silent in DM while the process stays "up".
The module loaders imported every plugin with no error handling, so a single
import-time exception unwound startup and Render restarted into the same failure.
The runtime now imports plugins independently and logs failures loudly;
these tests pin that.
"""

import ast
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MERGED = (ROOT / "fiona_shared" / "runtime.py").read_text(encoding="utf-8")
REHEARSAL = (ROOT / "scripts/rehearse_deploy_imports.py").read_text(encoding="utf-8")


def _disabled_set(src: str, name: str) -> set:
    m = re.search(rf"{name}\s*=\s*({{[^}}]*}})", src)
    assert m, f"{name} not found"
    return ast.literal_eval(m.group(1))


class BootResilienceTest(unittest.TestCase):
    def test_music_loader_imports_independently(self):
        body = MERGED.split("def _install_music_modules", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("try:", body)
        self.assertIn("importlib.import_module(module_name)", body)
        self.assertIn("FAILED TO LOAD", body)
        self.assertIn("MUSIC MODULES FAILED TO LOAD", body)
        # No bare, unguarded import loop is left behind.
        self.assertNotIn("module = importlib.import_module(module_name)\n        if getattr", body)

    def test_waifu_loader_imports_independently(self):
        body = MERGED.split("def _install_waifu_modules", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("try:", body)
        self.assertIn("COLLECTION MODULES FAILED TO LOAD", body)
        self.assertEqual(body.count("importlib.import_module(module)"), 2)

    def test_waifu_help_import_is_guarded(self):
        body = MERGED.split('importlib.import_module("AoiMusic.plugins.waifu_help")', 1)[0]
        self.assertIn("try:", body.split("# Help gets one combined", 1)[-1])

    def test_merged_runtime_initializes_and_unloads_manifest_plugins(self):
        self.assertIn("from aoiwaifu.unit.plugin_manager import plugin_manager", MERGED)
        self.assertIn("feature_plugins_loaded = await plugin_manager.initialize(app)", MERGED)
        self.assertLess(
            MERGED.index("plugin_manager.initialize(app)"),
            MERGED.index("await app.start()"),
        )
        self.assertIn('"feature_plugins_loaded": feature_plugins_loaded', MERGED)
        self.assertIn('"built-in feature plugins", plugin_manager.unload_all', MERGED)
        self.assertLess(
            MERGED.index("plugin_manager.unload_all"),
            MERGED.index('await shutdown_step("Telegram bot client"'),
        )

    def test_ci_rehearsal_loads_bundled_plugins_without_mongo(self):
        self.assertIn("_OfflinePluginSettings", REHEARSAL)
        self.assertIn("plugin_manager.initialize(music_app)", REHEARSAL)
        self.assertIn("manifest-driven bundled feature plugins", REHEARSAL)

    def test_ci_rehearsal_disabled_sets_match_boot(self):
        # If CI and boot disagree on which modules are disabled, the gate
        # rehearses a different universe than the deployment runs.
        for name in ("DISABLED_MUSIC_MODULES", "DISABLED_WAIFU_MODULES"):
            self.assertEqual(_disabled_set(REHEARSAL, name), _disabled_set(MERGED, name))

    def test_rehearsal_overrides_live_credentials_and_disables_external_plugins(self):
        tree = ast.parse(REHEARSAL)
        configure = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_configure_rehearsal_environment"
        )
        namespace = {"os": os}
        isolated = ast.Module(body=[configure], type_ignores=[])
        ast.fix_missing_locations(isolated)
        exec(compile(isolated, "rehearsal-env-test", "exec"), namespace)

        with patch.dict(
            os.environ,
            {
                "EXTRA_PLUGINS": "true",
                "EXTRA_PLUGINS_REPO": "https://example.invalid/untrusted.git",
                "SET_CMDS": "true",
                "BOT_TOKEN": "live-token",
                "MONGO_DB_URI": "mongodb://prod.invalid/production",
            },
            clear=True,
        ):
            namespace["_configure_rehearsal_environment"]()
            self.assertEqual(os.environ["EXTRA_PLUGINS"], "False")
            self.assertEqual(os.environ["EXTRA_PLUGINS_REPO"], "")
            self.assertEqual(os.environ["SET_CMDS"], "False")
            self.assertNotEqual(os.environ["BOT_TOKEN"], "live-token")
            self.assertNotEqual(os.environ["MONGO_DB_URI"], "mongodb://prod.invalid/production")
            self.assertTrue(os.environ["MONGO_DB_URI"].endswith("/nyxa-import-rehearsal"))
            self.assertEqual(os.environ["TEMP_MONGO_DB_URI"], os.environ["MONGO_DB_URI"])

    def test_eval_is_disabled_by_default_and_requires_explicit_opt_in(self):
        music_disabled = _disabled_set(MERGED, "DISABLED_MUSIC_MODULES")
        waifu_disabled = _disabled_set(MERGED, "DISABLED_WAIFU_MODULES")
        self.assertIn("AoiMusic.plugins.sudo.dev", music_disabled)
        self.assertNotIn("aoiwaifu.admin.eval", waifu_disabled)
        config = (ROOT / "waifu/aoiwaifu/config.py").read_text(encoding="utf-8")
        self.assertIn("ENABLE_TRUSTED_EXECUTION", config)
        self.assertIn("EVAL_USERS", config)
        self.assertIn('"ENABLE_TRUSTED_EXECUTION": "false"', REHEARSAL)
        self.assertIn("trusted /eval and /sh disabled by default", REHEARSAL)
        self.assertEqual(
            music_disabled,
            _disabled_set(REHEARSAL, "DISABLED_MUSIC_MODULES"),
        )
        self.assertEqual(
            waifu_disabled,
            _disabled_set(REHEARSAL, "DISABLED_WAIFU_MODULES"),
        )

    def test_plugin_universe_is_nontrivial(self):
        # Sanity: the plugin universe must not silently empty itself.
        from pathlib import Path as _P
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "aoi_plugins_bootstrap", ROOT / "music/AoiMusic/plugins/__init__.py"
        )
        self.assertIsNotNone(spec)
        # Don't execute the module (it may pull pyrogram); count source files instead.
        plugin_files = list((ROOT / "music/AoiMusic/plugins").rglob("*.py"))
        self.assertGreaterEqual(len(plugin_files), 60)


if __name__ == "__main__":
    unittest.main()

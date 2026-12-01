"""Boot-resilience pins: one bad plugin must never take down the whole bot.

Incident (2026-12-01, repeat): the deployment can go fully silent in DM
while the process stays "up". The module loaders imported every plugin
with no error handling, so a single import-time exception unwound startup
and Render restarted straight into the same failure. merged.py now imports
plugins independently and logs failures loudly; these tests pin that.
"""

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MERGED = (ROOT / "merged.py").read_text(encoding="utf-8")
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

    def test_ci_rehearsal_disabled_sets_match_boot(self):
        # If CI and boot disagree on which modules are disabled, the gate
        # rehearses a different universe than the deployment runs.
        for name in ("DISABLED_MUSIC_MODULES", "DISABLED_WAIFU_MODULES"):
            self.assertEqual(_disabled_set(REHEARSAL, name), _disabled_set(MERGED, name))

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

"""Fail-closed and bounded parsing for optional runtime settings."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUSIC_CONFIG = ROOT / "music" / "config" / "config.py"
WAIFU_CONFIG = ROOT / "waifu" / "aoiwaifu" / "config.py"


def _assigned_names(node):
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    else:
        return set()
    return {target.id for target in targets if isinstance(target, ast.Name)}


def _load_music_settings(env):
    tree = ast.parse(MUSIC_CONFIG.read_text(encoding="utf-8"))
    optional_int = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_optional_int"
    )
    setting_names = {
        "STORE_ID",
        "BOT_WORKERS",
        "BOT_MAX_TRANSMISSIONS",
        "ASSISTANT_WORKERS",
        "ASSISTANT_MAX_TRANSMISSIONS",
        "ASYNCIFY_WORKERS",
    }
    assignments = [
        node for node in tree.body if _assigned_names(node) & setting_names
    ]
    namespace = {"getenv": lambda name, default="": env.get(name, default)}
    module = ast.Module(body=[optional_int, *assignments], type_ignores=[])
    exec(compile(module, str(MUSIC_CONFIG), "exec"), namespace)
    return {name: namespace[name] for name in setting_names}


def _load_waifu_int_parser():
    tree = ast.parse(WAIFU_CONFIG.read_text(encoding="utf-8"))
    parser = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_parse_int"
    )
    namespace = {}
    exec(compile(ast.Module(body=[parser], type_ignores=[]), str(WAIFU_CONFIG), "exec"), namespace)
    return namespace["_parse_int"]


class OptionalRuntimeSettingTests(unittest.TestCase):
    def test_negative_telegram_store_channel_id_is_preserved(self):
        settings = _load_music_settings({"STORE_ID": "-1001234567890"})
        self.assertEqual(settings["STORE_ID"], -1001234567890)

    def test_blank_or_invalid_store_channel_id_stays_disabled(self):
        for value in ("", "not-a-chat-id"):
            with self.subTest(value=value):
                self.assertEqual(_load_music_settings({"STORE_ID": value})["STORE_ID"], 0)

    def test_worker_settings_fall_back_and_are_bounded(self):
        settings = _load_music_settings(
            {
                "BOT_WORKERS": "oops",
                "BOT_MAX_TRANSMISSIONS": "0",
                "ASSISTANT_WORKERS": "999",
                "ASSISTANT_MAX_TRANSMISSIONS": "2",
                "ASYNCIFY_WORKERS": "-4",
            }
        )
        self.assertEqual(settings["BOT_WORKERS"], 8)
        self.assertEqual(settings["BOT_MAX_TRANSMISSIONS"], 1)
        self.assertEqual(settings["ASSISTANT_WORKERS"], 32)
        self.assertEqual(settings["ASSISTANT_MAX_TRANSMISSIONS"], 2)
        self.assertEqual(settings["ASYNCIFY_WORKERS"], 1)

    def test_music_clients_use_the_validated_worker_settings(self):
        bot = (ROOT / "music" / "AoiMusic" / "core" / "bot.py").read_text(encoding="utf-8")
        userbot = (ROOT / "music" / "AoiMusic" / "core" / "userbot.py").read_text(encoding="utf-8")
        asyncify = (ROOT / "music" / "AoiMusic" / "utils" / "decorators" / "asyncify.py").read_text(encoding="utf-8")
        self.assertIn("workers=config.BOT_WORKERS", bot)
        self.assertIn("max_concurrent_transmissions=config.BOT_MAX_TRANSMISSIONS", bot)
        self.assertIn("workers=config.ASSISTANT_WORKERS", userbot)
        self.assertIn("max_concurrent_transmissions=config.ASSISTANT_MAX_TRANSMISSIONS", userbot)
        self.assertIn("from config import ASYNCIFY_WORKERS", asyncify)

    def test_malformed_optional_extra_admin_id_fails_closed(self):
        parse_int = _load_waifu_int_parser()
        self.assertEqual(parse_int("not-an-id", 0), 0)
        self.assertEqual(parse_int("-100123", 0), -100123)
        config_source = WAIFU_CONFIG.read_text(encoding="utf-8")
        sudo_source = (ROOT / "waifu" / "aoiwaifu" / "unit" / "aoi_sudo.py").read_text(encoding="utf-8")
        package_source = (ROOT / "waifu" / "aoiwaifu" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('EXTRA_ADMIN_ID: int = _parse_int(os.getenv("EXTRA_ADMIN_ID", "0"), 0)', config_source)
        self.assertIn("EXTRA_ADMIN_ID,", package_source)
        self.assertIn("x = EXTRA_ADMIN_ID", sudo_source)
        self.assertNotIn('int(os.getenv("EXTRA_ADMIN_ID"', sudo_source)


if __name__ == "__main__":
    unittest.main()

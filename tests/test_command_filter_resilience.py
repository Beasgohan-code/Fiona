"""Dead-in-DM hardening: blocking Mongo reads must never silence a command.

Standing incident (2026-11): the owner typed /waifusudolist, /list, /start,
/help and /ping in the bot DM — nothing came back except the /search usage
error, the only reply path that does no blocking database work first. The
root cause class is blocking Mongo reads executed before any reply, with no
error handling: one unreachable/degraded database kills every command that
shares the filter/decorator/handler path, and pyrogram sees a filter/handler
exception, so the user gets silence.

These tests pin the fail-visible/fail-open fallbacks so the commands answer
(or fail loudly in the logs) instead of vanishing.
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STRINGS = ROOT / "music/strings/__init__.py"
DECORATORS = ROOT / "music/AoiMusic/utils/decorators/language.py"
MEMORYDB = ROOT / "music/AoiMusic/utils/database/memorydatabase.py"
START = ROOT / "music/AoiMusic/plugins/bot/start.py"
SUDO = ROOT / "waifu/aoiwaifu/admin/sudo.py"
LISTS = ROOT / "waifu/aoiwaifu/admin/lists.py"


def source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class CommandFilterResilienceTest(unittest.TestCase):
    def test_command_filter_degrades_lang_and_maintenance_on_db_failure(self):
        src = source(STRINGS)
        self.assertIn("lang_code = await get_lang(message.chat.id)", src)
        self.assertIn('lang_code = "en"', src)
        self.assertIn("command(): get_lang failed", src)
        self.assertIn("maintenance = await is_maintenance()", src)
        self.assertIn("command(): is_maintenance failed", src)
        self.assertIn("maintenance = False", src)
        # The blocking reads must be inside try/except blocks.
        self.assertNotIn(
            "    async def func(flt, client: Client, message: Message):\n        lang_code",
            src,
        )
        ast.parse(src)

    def test_memorydatabase_get_lang_and_maintenance_survive_mongo_outage(self):
        src = source(MEMORYDB)
        # get_lang falls back to "en" without caching, so recovery is immediate.
        self.assertIn("get_lang: Mongo read failed", src)
        self.assertIn('return "en"', src)
        # is_maintenance fails open (False) instead of raising into the filter.
        self.assertIn("is_maintenance: Mongo read failed", src)
        ast.parse(src)

    def test_language_decorators_guard_maintenance_and_commanddelete(self):
        src = source(DECORATORS)
        self.assertEqual(src.count("maintenance = await is_maintenance()"), 2)
        self.assertEqual(src.count("maintenance = False"), 2)
        self.assertIn("commanddelete_on = await is_commanddelete_on(message.chat.id)", src)
        self.assertIn("commanddelete_on = False", src)
        ast.parse(src)

    def test_start_handler_stats_never_block_start(self):
        src = source(START)
        self.assertIn("is_first_start = await add_served_user(message.from_user.id)", src)
        self.assertIn("add_served_user failed", src)
        self.assertIn("async def _is_log_on()", src)
        self.assertNotIn("if await is_on_off(config.LOG):\n            return await send_rich(\n                config.LOGGER_ID,\n                f\"<p>{pemoji('👋')}", src)
        ast.parse(src)

    def test_waifu_admin_commands_reply_on_db_failure(self):
        sudo = source(SUDO)
        lists = source(LISTS)
        self.assertIn("waifusudolist: database read failed", sudo)
        self.assertIn("list: database read failed", lists)
        self.assertIn("groups: database read failed", lists)
        self.assertIn("the database is unreachable", sudo)
        self.assertIn("the database is unreachable", lists)
        ast.parse(sudo)
        ast.parse(lists)


if __name__ == "__main__":
    unittest.main()

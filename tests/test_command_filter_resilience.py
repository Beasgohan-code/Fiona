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
        self.assertIn("maintenance_active = await is_maintenance_active()", src)
        self.assertIn("command(): maintenance check failed", src)
        # A database error means "not under maintenance" — never block the whole
        # bot, including the owner when SUDOERS is empty. Only the on_off=1 doc
        # means maintenance is really on.
        self.assertIn("maintenance_active = False", src)
        self.assertNotIn("maintenance_active = True", src)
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
        # The explicit state helper preserves unknown while the active-check
        # helper fails open, so a Mongo outage cannot lock out every user.
        self.assertIn("async def get_maintenance_state() -> bool | None", src)
        self.assertIn("async def is_maintenance_active() -> bool", src)
        self.assertIn("get_maintenance_state: Mongo read failed", src)
        self.assertIn("return (await get_maintenance_state()) is True", src)
        ast.parse(src)

    def test_language_decorators_guard_maintenance_and_commanddelete(self):
        src = source(DECORATORS)
        self.assertEqual(src.count("maintenance_active = await is_maintenance_active()"), 2)
        self.assertEqual(src.count("maintenance_active = False"), 2)
        self.assertNotIn("maintenance_active = True", src)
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

class LastResortBubbleTest(unittest.TestCase):
    """send_rich must never ship an empty bubble again.

    Incident (2026-12): /start, /help, /autoplay and the sᴜɢɢᴇsᴛ button were
    reported silent — the formatted bubble was rejected somewhere in the
    send pipeline and the failure path returned None, so pyrogram saw no
    error and the user saw nothing. The outer catch now retries with a
    tag-stripped, parse-mode-disabled plain message; only then may it give up.
    """

    def test_send_rich_has_plain_last_resort(self):
        src = source(ROOT / "music/AoiMusic/utils/rich_msg.py")
        self.assertIn("send_rich plain last-resort also failed", src)
        marker = 'log.warning("send_rich (normal message) failed in %s"'
        self.assertIn(marker, src)
        tail = src.split(marker, 1)[1]
        self.assertIn('_ANY_TAG_RE.sub("", raw_html', tail)
        self.assertIn("disable_web_page_preview=True", tail)
        self.assertIn("return int(msg.id)", tail)

    def test_autoplay_and_suggestions_report_db_failures(self):
        src = source(ROOT / "music/AoiMusic/plugins/play/autoplay.py")
        self.assertIn("_autoplay_panel", src)
        self.assertIn("autoplay_command failed", src)
        self.assertIn("Autoplay settings are unreachable", src)
        self.assertIn("get_suggestions_cb state check failed", src)
        self.assertIn("Could not fetch suggestions", src)
        self.assertIn("autoplay_toggle_cb failed", src)

    def test_maintenance_gate_fails_open_on_db_errors(self):
        # Only the on_off=1 doc means maintenance is really on; unknown state
        # must not lock every music command (or an empty-SUDOERS owner) out.
        strings = source(STRINGS)
        self.assertIn("maintenance_active = False", strings)
        self.assertNotIn("maintenance_active = True", strings)
        deco = source(DECORATORS)
        self.assertEqual(deco.count("maintenance_active = False"), 2)
        self.assertNotIn("maintenance_active = True", deco)

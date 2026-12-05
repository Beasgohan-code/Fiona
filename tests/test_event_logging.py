import ast
import asyncio
import html
import logging
import types
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EVENT_LOGGER_FILE = ROOT / "waifu/aoiwaifu/unit/event_logger.py"
TREE = ast.parse(EVENT_LOGGER_FILE.read_text(encoding="utf-8"))
NAMESPACE = {"html": html, "logging": logging, "Any": Any}
exec(compile(TREE, str(EVENT_LOGGER_FILE), "exec"), NAMESPACE)

MERGED_TREE = ast.parse((ROOT / "merged.py").read_text(encoding="utf-8"))
MERGED_HELPERS = ast.Module(
    body=[
        node for node in MERGED_TREE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in {"_configured_owner_ids", "_event_log_destinations"}
    ],
    type_ignores=[],
)
MERGED_NAMESPACE = {}
exec(compile(MERGED_HELPERS, "merged.py:log helpers", "exec"), MERGED_NAMESPACE)


class EventLoggerTests(unittest.TestCase):
    def test_actor_identity_is_html_escaped_and_includes_user_id(self):
        class User:
            id = 73
            first_name = "<Nyxa>"
            last_name = "& Bot"
            username = "name_test"

        rendered = NAMESPACE["actor_details"](User())
        self.assertIn("&lt;Nyxa&gt; &amp; Bot", rendered)
        self.assertIn("@name_test", rendered)
        self.assertIn("<code>73</code>", rendered)
        self.assertNotIn("<Nyxa>", rendered)

    def test_owner_ids_are_normalized_deduplicated_and_fail_closed(self):
        self.assertEqual(
            NAMESPACE["configured_owner_ids"](123, ["0", "456", "123", "-7", "bad"]),
            [123, 456],
        )
        self.assertEqual(NAMESPACE["configured_owner_ids"]("invalid", None), [])

    def test_lifecycle_destinations_include_owner_dms_without_duplicates(self):
        waifu = types.SimpleNamespace(GLOG="-10055", OWNER_ID=123)
        music = types.SimpleNamespace(LOGGER_ID=-10066, OWNER_ID=[123, 456])
        self.assertEqual(
            MERGED_NAMESPACE["_event_log_destinations"](waifu, music),
            [-10055, -10066, 123, 456],
        )

    def test_log_sender_normalizes_numeric_chat_ids_and_survives_api_errors(self):
        class Client:
            def __init__(self, fail=False):
                self.fail = fail
                self.sent = []

            async def send_message(self, **kwargs):
                if self.fail:
                    raise RuntimeError("no access")
                self.sent.append(kwargs)

        async def run_checks():
            client = Client()
            self.assertTrue(
                await NAMESPACE["send_event_log"](client, "-100123", "<b>event</b>")
            )
            self.assertEqual(client.sent[0]["chat_id"], -100123)
            self.assertTrue(client.sent[0]["disable_web_page_preview"])
            self.assertEqual(client.sent[0]["parse_mode"], "html")
            await NAMESPACE["send_event_logs"](
                client, ["-100123", -100123, "@logchat", "@logchat"], "event"
            )
            self.assertEqual(len(client.sent), 3)
            self.assertEqual(client.sent[1]["chat_id"], -100123)
            self.assertEqual(client.sent[2]["chat_id"], "@logchat")

            failing = Client(fail=True)
            self.assertFalse(
                await NAMESPACE["send_event_log"](failing, "@logchat", "event")
            )
            self.assertFalse(await NAMESPACE["send_event_log"](client, "", "event"))

        asyncio.run(run_checks())

    def test_lifecycle_and_first_user_start_events_are_wired(self):
        merged = (ROOT / "merged.py").read_text(encoding="utf-8")
        music_start = (ROOT / "music/AoiMusic/plugins/bot/start.py").read_text(encoding="utf-8")
        self.assertIn("Nyxa started", merged)
        self.assertIn("Nyxa stopping", merged)
        self.assertIn("is_first_start = await add_served_user", music_start)
        self.assertIn("New user started Nyxa", music_start)

    def test_group_join_and_leave_events_are_logged_once_to_both_configured_loggers(self):
        music_handler = (ROOT / "music/AoiMusic/plugins/misc/bot_add_left.py").read_text(encoding="utf-8")
        waifu_handler = (ROOT / "waifu/aoiwaifu/modules/joinlog.py").read_text(encoding="utf-8")
        self.assertIn("Nyxa added to a group", music_handler)
        self.assertIn("Nyxa left a group", music_handler)
        merged = (ROOT / "merged.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(merged.count("_event_log_destinations(aoiwaifu, config)"), 2)
        self.assertIn("GLOG", music_handler)
        self.assertIn("LOGGER_ID", music_handler)
        self.assertIn("configured_owner_ids", music_handler)
        self.assertIn('"active": False', waifu_handler)
        self.assertNotIn("send_log_message(GLOG", waifu_handler)
        self.assertIn("mark_group_active(message.chat)", music_handler)
        self.assertIn("mark_group_inactive(message.chat.id)", music_handler)
        self.assertEqual(music_handler.count("filters.new_chat_members"), 1)
        self.assertEqual(music_handler.count("filters.left_chat_member"), 1)
        self.assertNotIn("@app.on_message", waifu_handler)


if __name__ == "__main__":
    unittest.main()

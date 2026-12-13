import ast
import asyncio
import html
import logging
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EVENT_LOGGER_FILE = ROOT / "waifu/aoiwaifu/unit/event_logger.py"
TREE = ast.parse(EVENT_LOGGER_FILE.read_text(encoding="utf-8"))
NAMESPACE = {"html": html, "logging": logging, "Any": Any}
exec(compile(TREE, str(EVENT_LOGGER_FILE), "exec"), NAMESPACE)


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

    def test_stalled_log_destination_does_not_block_other_destinations(self):
        class Client:
            def __init__(self):
                self.sent = []

            async def send_message(self, chat_id, **kwargs):
                if chat_id == -1:
                    await asyncio.Event().wait()
                self.sent.append(chat_id)

        async def run_checks():
            client = Client()
            original_timeout = NAMESPACE["_EVENT_LOG_TIMEOUT"]
            NAMESPACE["_EVENT_LOG_TIMEOUT"] = 0.01
            try:
                sent = await NAMESPACE["send_event_logs"](client, [-1, -2], "event")
            finally:
                NAMESPACE["_EVENT_LOG_TIMEOUT"] = original_timeout
            self.assertEqual(sent, 1)
            self.assertEqual(client.sent, [-2])

        asyncio.run(run_checks())

    def test_lifecycle_and_first_user_start_events_are_wired(self):
        merged = (ROOT / "fiona_shared" / "runtime.py").read_text(encoding="utf-8")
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
        merged = (ROOT / "fiona_shared" / "runtime.py").read_text(encoding="utf-8")
        self.assertIn("[aoiwaifu.GLOG, config.LOGGER_ID]", merged)
        self.assertIn("GLOG", music_handler)
        self.assertIn("LOGGER_ID", music_handler)
        self.assertIn('"active": False', waifu_handler)
        self.assertNotIn("send_log_message(GLOG", waifu_handler)
        self.assertIn("mark_group_active(message.chat)", music_handler)
        self.assertIn("mark_group_inactive(message.chat.id)", music_handler)
        self.assertEqual(music_handler.count("filters.new_chat_members"), 1)
        self.assertEqual(music_handler.count("filters.left_chat_member"), 1)
        self.assertNotIn("@app.on_message", waifu_handler)


if __name__ == "__main__":
    unittest.main()

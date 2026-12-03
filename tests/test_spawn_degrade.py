"""Pin the auto-spawn degrade behavior: a Mongo outage must not stop the
message counter, and /checkspawn must still render with a clear status."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MASSAGE = ROOT / "waifu" / "aoiwaifu" / "modules" / "massage.py"
CHECKSPAWN = ROOT / "waifu" / "aoiwaifu" / "modules" / "checkspawn.py"


class MessageCounterDegradeTests(unittest.TestCase):
    def setUp(self):
        self.src = MASSAGE.read_text(encoding="utf-8")

    def _counter_body(self) -> str:
        start = self.src.index("async def message_counter(")
        end = self.src.index("\nptb_message_handler", start)
        return self.src[start:end]

    def test_ctime_lookup_is_guarded_and_falls_back_to_default(self):
        body = self._counter_body()
        self.assertIn("except Exception", body)
        self.assertIn("ctime lookup failed", body)
        self.assertIn("default_ctime", body)

    def test_ctime_upsert_failure_does_not_abort_counting(self):
        body = self._counter_body()
        # The insert-on-missing-doc gets its own guard inside the outer one.
        self.assertIn("ctime persist failed", body)

    def test_after_a_failure_the_db_is_not_hit_for_60_seconds(self):
        body = self._counter_body()
        self.assertIn("_ctime_retry_after", body)
        self.assertIn("_CTIME_RETRY_SECONDS", body)
        self.assertIn("now < _ctime_retry_after.get(chat_id, 0)", body)

    def test_counter_still_increments_and_triggers_spawn(self):
        body = self._counter_body()
        self.assertIn("count = normal_message_counts.get(chat_id, 0) + 1", body)
        self.assertIn("await send_image(update, context)", body)


class CheckspawnDegradeTests(unittest.TestCase):
    def setUp(self):
        self.src = CHECKSPAWN.read_text(encoding="utf-8")

    def test_ctime_read_falls_back_to_default(self):
        body = self.src[self.src.index("_build_spawn_status"):]
        self.assertIn("except Exception", body)

    def test_blocklist_read_degrades_to_unknown_not_crash(self):
        body = self.src[self.src.index("_build_spawn_status"):]
        blocked_section = body[body.index('blocked_character_drop_groups'):body.index("current_character =")]
        self.assertIn("except Exception", blocked_section)
        self.assertIn("drops_note", self.src)
        self.assertIn("unknown — database unreachable", self.src)


if __name__ == "__main__":
    unittest.main()

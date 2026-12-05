"""Pin the redesigned /spin card: photo banner with a panel fallback, a
reward-wheel row with the hit segment marked, the premium boost note kept,
and the cooldown/race cards on the same banner lane."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPIN = ROOT / "waifu" / "aoiwaifu" / "modules" / "spin.py"
CONFIG = ROOT / "waifu" / "aoiwaifu" / "config.py"
ART = ROOT / "waifu" / "assets" / "nyxa_spin.jpg"


def _fn_src(src: str, name: str, kind: str = "async def") -> str:
    start = src.index(f"{kind} {name}(")
    end = len(src)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        nxt = src.find(marker, start + 1)
        if nxt != -1 and nxt < end:
            end = nxt
    return src[start:end]


class SpinUiTests(unittest.TestCase):
    def setUp(self):
        self.src = SPIN.read_text(encoding="utf-8")

    def test_banner_art_exists_and_is_wired(self):
        self.assertTrue(ART.exists(), "nyxa_spin.jpg banner must ship with the repo")
        config = CONFIG.read_text(encoding="utf-8")
        self.assertIn("WAIFU_SPIN_IMAGE", config)
        self.assertIn("nyxa_spin.jpg", config)
        self.assertIn("from aoiwaifu.config import WAIFU_SPIN_IMAGE", self.src)

    def test_photo_banner_with_panel_fallback(self):
        body = _fn_src(self.src, "_send_card")
        self.assertIn("reply_photo_panel(", body)
        self.assertIn("photo=SPIN_IMAGE_URL", body)
        self.assertIn("except Exception:", body)
        self.assertIn("await reply_panel(", body)

    def test_wheel_row_marks_the_hit_segment(self):
        body = _fn_src(self.src, "_wheel_row", kind="def")
        self.assertIn("SPIN_REWARDS", body)
        self.assertIn("👉 <b>", body)
        self.assertIn("value == base_reward", body)

    def test_result_card_shows_wheel_and_keeps_boost_note(self):
        body = _fn_src(self.src, "daily_spin")
        self.assertIn("_wheel_row(base_reward)", body)
        self.assertIn("boost applied", body)
        self.assertIn("await _send_card(message, rich_card(\"Daily spin\", body, \"🎰\"), lang)", body)

    def test_cooldown_and_race_cards_use_the_banner_lane(self):
        body = _fn_src(self.src, "daily_spin")
        self.assertEqual(body.count("await _send_card(message, card, lang)"), 2)

    def test_no_direct_reply_text_in_spin_handler(self):
        body = _fn_src(self.src, "daily_spin")
        self.assertNotIn("message.reply_text", body)
        send = _fn_src(self.src, "_send_card")
        self.assertNotIn("message.reply_text", send)


if __name__ == "__main__":
    unittest.main()

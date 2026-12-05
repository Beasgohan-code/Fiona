"""Pin the redesigned /jackpot card: photo banner with a panel fallback, a
score meter toward the jackpot threshold, an "away from jackpot" nudge on
near misses, plays-left dots, and the roll-again edit path intact."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JACKPOT = ROOT / "waifu" / "aoiwaifu" / "modules" / "jackpot.py"
CONFIG = ROOT / "waifu" / "aoiwaifu" / "config.py"
ART = ROOT / "waifu" / "assets" / "nyxa_jackpot.jpg"


def _fn_src(src: str, name: str, kind: str = "async def") -> str:
    start = src.index(f"{kind} {name}(")
    end = len(src)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        nxt = src.find(marker, start + 1)
        if nxt != -1 and nxt < end:
            end = nxt
    return src[start:end]


class JackpotUiTests(unittest.TestCase):
    def setUp(self):
        self.src = JACKPOT.read_text(encoding="utf-8")

    def test_banner_art_exists_and_is_wired(self):
        self.assertTrue(ART.exists(), "nyxa_jackpot.jpg banner must ship with the repo")
        config = CONFIG.read_text(encoding="utf-8")
        self.assertIn("WAIFU_JACKPOT_IMAGE", config)
        self.assertIn("nyxa_jackpot.jpg", config)
        self.assertIn("from aoiwaifu.config import WAIFU_JACKPOT_IMAGE", self.src)

    def test_photo_banner_with_panel_fallback(self):
        body = _fn_src(self.src, "_send_card")
        self.assertIn("reply_photo_panel(", body)
        self.assertIn("photo=JACKPOT_IMAGE_URL", body)
        self.assertIn("except Exception:", body)
        self.assertIn("await reply_panel(", body)

    def test_command_sends_through_the_banner_helper(self):
        body = _fn_src(self.src, "jackpot_command")
        self.assertIn("await _send_card(message, card, lang, _roll_keyboard(uid, plays_left))", body)

    def test_score_meter_tracks_the_jackpot_threshold(self):
        body = _fn_src(self.src, "_score_meter", kind="def")
        self.assertIn("🟩", body)
        self.assertIn("⬛", body)
        self.assertIn("JACKPOT_MIN_SCORE", body)

    def test_near_miss_shows_how_far_from_the_jackpot(self):
        body = _fn_src(self.src, "_result_card", kind="def")
        self.assertIn("away</b> from the", body)
        self.assertIn("JACKPOT_MIN_SCORE - score", body)
        self.assertIn("JACKPOT!", body)

    def test_plays_left_renders_as_dots(self):
        body = _fn_src(self.src, "_plays_dots", kind="def")
        self.assertIn("●", body)
        self.assertIn("○", body)
        card = _fn_src(self.src, "_result_card", kind="def")
        self.assertIn("_plays_dots(plays_left)", card)

    def test_roll_again_still_edits_the_card(self):
        body = _fn_src(self.src, "jackpot_roll_callback")
        self.assertIn("edit_panel(", body)
        self.assertIn("_roll_keyboard(target_uid, plays_left)", body)

    def test_no_direct_reply_text_in_jackpot_handlers(self):
        for name in ("jackpot_command", "jackpot_roll_callback", "_send_card"):
            body = _fn_src(self.src, name)
            self.assertNotIn("message.reply_text", body)
            self.assertNotIn("callback_query.message.reply_text", body)


if __name__ == "__main__":
    unittest.main()

"""Timed lyrics previews and LRC serialization should be safe and bounded."""
import ast
import html
import math
import unittest
from itertools import islice
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LYRICS = ROOT / "music/AoiMusic/plugins/bot/lyrics.py"
PANELS = ROOT / "music/AoiMusic/utils/rich_panels.py"


def _load_function(path: Path, name: str, namespace: dict):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    node = next(
        item for item in tree.body
        if isinstance(item, ast.FunctionDef) and item.name == name
    )
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


class PlayerLyricsPreviewTests(unittest.TestCase):
    def setUp(self):
        namespace = {
            "math": math,
            "html": html,
            "islice": islice,
            "pemoji": lambda emoji: emoji,
            "rich_heading": lambda title, level=4: f"<h{level}>{title}</h{level}>",
        }
        self.render = _load_function(LYRICS, "_now_playing_lyrics_panel", namespace)
        self.format_lrc = _load_function(LYRICS, "_format_lrc_file", namespace)
        self.same_track = _load_function(LYRICS, "_same_active_track", namespace)

    def test_preview_is_readable_and_escapes_song_and_lyric_markup(self):
        panel = self.render("A <Song>", [(0, "<script>alert(1)</script>")])
        self.assertIn("A &lt;Song&gt;", panel)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", panel)
        self.assertIn("00:00", panel)
        self.assertNotIn("<script>", panel)

    def test_preview_is_bounded_and_points_to_full_lyrics_command(self):
        lines = [(index * 12, f"Line {index}") for index in range(25)]
        panel = self.render("Long song", lines)
        self.assertIn("Showing 18 of 25 timed lines", panel)
        self.assertIn("/lyrics Long song", panel)
        self.assertNotIn("Line 18", panel)
        self.assertLess(len(panel), 4096)

    def test_markup_heavy_lyrics_cannot_overflow_a_telegram_message(self):
        lines = [(index * 12, "<&>" * 120) for index in range(25)]
        panel = self.render("<&>" * 100, lines)
        self.assertLess(len(panel), 4096)
        self.assertIn("Showing", panel)

    def test_lrc_serializer_skips_bad_timings_and_keeps_clean_metadata(self):
        title, body, count = self.format_lrc(
            " A] Song ",
            "03:12]broken",
            [(5.12, "Line one"), ("bad", "skip"), (float("nan"), "skip"), (8, "Line <two>")],
        )
        self.assertEqual(title, "A) Song")
        self.assertEqual(count, 2)
        self.assertIn("[ti:A) Song]", body)
        self.assertIn("[length:03:12)broken]", body)
        self.assertIn("[00:05.12]Line one", body)
        self.assertIn("[00:08.00]Line <two>", body)
        self.assertNotIn("skip", body)

    def test_lookup_results_are_discarded_after_track_changes(self):
        original = {"vidid": "track1234567", "title": "One song"}
        self.assertTrue(self.same_track(original, [dict(original)]))
        self.assertFalse(self.same_track(original, [{"vidid": "track7654321", "title": "Another"}]))
        self.assertFalse(self.same_track(original, []))
        self.assertTrue(self.same_track({"title": "same title"}, [{"title": "same title"}]))

    def test_player_card_registers_lyrics_callback_and_action(self):
        lyrics_source = LYRICS.read_text(encoding="utf-8")
        panel_source = PANELS.read_text(encoding="utf-8")
        self.assertIn('filters.regex(r"^NowLyrics\\|-?\\d+$")', lyrics_source)
        self.assertIn("async def now_playing_lyrics", lyrics_source)
        self.assertIn("lyrics_display.fetch(", lyrics_source)
        self.assertIn('callback_data=f"NowLyrics|{chat_id}"', panel_source)


if __name__ == "__main__":
    unittest.main()

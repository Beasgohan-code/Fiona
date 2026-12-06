"""Tests for the visible lyrics preview on the music player card."""
import ast
import html
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LYRICS = ROOT / "music/AoiMusic/plugins/bot/lyrics.py"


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
        self.render = _load_function(
            LYRICS,
            "_now_playing_lyrics_panel",
            {
                "rich_esc": html.escape,
                "pemoji": lambda emoji: emoji,
                "rich_heading": lambda title, level=4: f"<h{level}>{title}</h{level}>",
            },
        )

    def test_preview_is_readable_and_escapes_song_and_lyric_markup(self):
        panel = self.render("A <Song>", [(0, "<script>alert(1)</script>")])
        self.assertIn("A &lt;Song&gt;", panel)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", panel)
        self.assertIn("00:00", panel)
        self.assertNotIn("<script>", panel)

    def test_long_song_preview_is_bounded_and_points_to_full_lyrics_command(self):
        lines = [(index * 12, f"Line {index}") for index in range(25)]
        panel = self.render("Long song", lines)
        self.assertIn("Showing 18 of 25 timed lines", panel)
        self.assertIn("/lyrics Long song", panel)
        self.assertNotIn("Line 18", panel)

    def test_markup_heavy_lyrics_cannot_overflow_a_telegram_message(self):
        lines = [(index * 12, "<&>" * 120) for index in range(25)]
        panel = self.render("<&>" * 100, lines)
        self.assertLess(len(panel), 4096)
        self.assertIn("Showing", panel)

    def test_player_card_callback_is_registered(self):
        source = LYRICS.read_text(encoding="utf-8")
        self.assertIn('filters.regex(r"^NowLyrics\\|-?\\d+$")', source)
        self.assertIn("async def now_playing_lyrics", source)
        self.assertIn("lyrics_display.fetch(", source)


if __name__ == "__main__":
    unittest.main()

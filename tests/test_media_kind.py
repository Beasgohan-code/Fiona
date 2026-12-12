"""Unit tests for unit/media_kind.py — extension-based media classification."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location(
    "media_kind", ROOT / "waifu" / "aoiwaifu" / "unit" / "media_kind.py"
)
media_kind_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(media_kind_mod)
media_kind = media_kind_mod.media_kind


class MediaKindTests(unittest.TestCase):
    def test_photos(self):
        self.assertEqual(media_kind("https://i.ytimg.com/vi/abc/hqdefault.jpg"), "photo")
        self.assertEqual(media_kind("https://catbox.moe/file.PNG"), "photo")
        self.assertEqual(media_kind("https://x.test/img.jpeg?width=800&height=600"), "photo")
        self.assertEqual(media_kind("https://x.test/img.webp#frag"), "photo")

    def test_gifs(self):
        self.assertEqual(media_kind("https://media.tenor.com/abc123.gif"), "gif")
        self.assertEqual(media_kind("https://x.test/clip.GIF"), "gif")

    def test_videos(self):
        self.assertEqual(media_kind("https://cdn.example.com/zero-two-amv.mp4"), "video")
        self.assertEqual(media_kind("https://cdn.example.com/cinematic-character.webm?token=1"), "video")
        self.assertEqual(media_kind("https://x.test/clip.webm?download=1"), "video")
        self.assertEqual(media_kind("https://x.test/clip.MOV"), "video")
        self.assertEqual(media_kind("clip.mkv"), "video")

    def test_unknown_or_empty(self):
        self.assertIsNone(media_kind(""))
        self.assertIsNone(media_kind(None))
        self.assertIsNone(media_kind("https://x.test/file.bin"))
        self.assertIsNone(media_kind("https://x.test/noextension"))
        self.assertIsNone(media_kind("https://x.test/file.mp4.exe"))


if __name__ == "__main__":
    unittest.main()

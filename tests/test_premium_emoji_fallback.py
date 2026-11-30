"""Contract tests for AoiMusic.utils.premium._DB_EMOJI_FALLBACK.

The fallback maps premium-DB-missing glyphs to verified equivalents whose ids
ARE in smart_emoji_db.json. A target that does not resolve makes the mapping
silently dead — this file exists so a dead target fails loudly.

pyyrogram is not importable in the test sandbox, so the dict is extracted with
``ast`` (it contains only literal strings) and checked against the JSON packs.
"""
import ast
import json
import runpy
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREMIUM_SRC = ROOT / "music" / "AoiMusic" / "utils" / "premium.py"
DB_PATH = ROOT / "music" / "AoiMusic" / "utils" / "smart_emoji_db.json"
PACK_PATH = ROOT / "music" / "AoiMusic" / "utils" / "custom_emoji_pack.py"


def _load_db_fallback() -> dict:
    tree = ast.parse(PREMIUM_SRC.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "_DB_EMOJI_FALLBACK":
                    return ast.literal_eval(node.value)
    raise AssertionError("_DB_EMOJI_FALLBACK not found in premium.py")


def _normalise(glyph: str) -> str:
    return str(glyph).replace("\ufe0f", "")


class DbEmojiFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fallback = _load_db_fallback()
        cls.db_keys = {_normalise(k) for k in json.loads(DB_PATH.read_text(encoding="utf-8"))}
        pack = runpy.run_path(str(PACK_PATH))
        cls.custom_ids = {_normalise(k) for k in pack["CUSTOM_EMOJI_IDS"]}

    def test_every_fallback_target_resolves(self):
        dead = {
            key: value
            for key, value in self.fallback.items()
            if _normalise(value) not in self.db_keys and _normalise(value) not in self.custom_ids
        }
        self.assertEqual(dead, {}, f"fallback targets with no premium id: {dead}")

    def test_fallback_keys_are_single_glyphs(self):
        for key in self.fallback:
            self.assertTrue(key and key == key.strip(), repr(key))

    def test_newly_mapped_panel_glyphs_are_present(self):
        expected = {
            "🌋": "🔥",   # Inferno Legend streak badge / premium perks
            "🎰": "🎲",   # jackpot & spin cards
            "🕓": "🕒",   # ends-in clock on jackpot/spin
            "📨": "✉",   # member notified line
            "📪": "🚫",   # couldn't-DM line
            "✕": "✖",   # U+2715 -> DB ✖
            "✓": "✔",   # U+2713 -> DB ✔
            "❇": "✨",   # sparkle -> sparkles
            "➥": "➡",   # heroku nav arrows
            "➣": "➡",
            "🐍": "💻",   # python/stack lines
        }
        for key, value in expected.items():
            with self.subTest(key=key):
                self.assertEqual(self.fallback.get(key), value)

    def test_no_fallback_points_at_unresolvable_glyph(self):
        # Regression guard: 🐉 was previously used but is not in the premium
        # database, which made the mapping a silent no-op.
        self.assertNotIn("🐉", self.fallback.values())

    def test_no_key_is_a_noop_entry(self):
        # A key directly present in the DB resolves before the fallback is
        # consulted — such entries are silent no-ops and must not come back.
        noops = [k for k in self.fallback if _normalise(k) in self.db_keys]
        self.assertEqual(noops, [])


if __name__ == "__main__":
    unittest.main()

"""Unicode normalization regressions for the group word blacklist matcher."""
from __future__ import annotations

import ast
import re
import unittest
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLACKLISTS = ROOT / "music/AoiMusic/plugins/manage/blacklists.py"


def _load_matcher():
    tree = ast.parse(BLACKLISTS.read_text(encoding="utf-8"))
    functions = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name in {"_normalize_blacklist_text", "_matches_blacklist"}
    ]
    namespace = {"unicodedata": unicodedata, "re": re}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(BLACKLISTS), "exec"), namespace)
    return namespace["_matches_blacklist"]


class UnicodeBlacklistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matches = staticmethod(_load_matcher())

    def test_casefold_and_compatibility_glyphs_match(self):
        self.assertTrue(self.matches("ＡＬＰＨＡ is here", ["alpha"]))
        self.assertTrue(self.matches("STRASSE", ["Straße"]))

    def test_format_controls_do_not_hide_a_blocked_word(self):
        self.assertTrue(self.matches("bad\u200bword", ["badword"]))
        self.assertTrue(self.matches("ba\u2060dword", ["badword"]))

    def test_decomposed_unicode_matches_composed_blacklist_entry(self):
        self.assertTrue(self.matches("cafe\u0301", ["café"]))

    def test_word_and_phrase_boundaries_are_preserved(self):
        self.assertFalse(self.matches("classroom", ["ass"]))
        self.assertTrue(self.matches("that is ass!", ["ass"]))
        self.assertTrue(self.matches("a bad word here", ["bad word"]))
        self.assertFalse(self.matches("a bad-word here", ["bad word"]))

    def test_empty_terms_do_not_match(self):
        self.assertFalse(self.matches("anything", ["", "\u200b"]))


if __name__ == "__main__":
    unittest.main()

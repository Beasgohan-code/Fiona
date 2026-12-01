"""Regression pin: pyrogram.types-only names must not come from pyrogram.enums.

Production crash (2026-12-01): the merged bot connected, then died at import
time with `ImportError: cannot import name 'ChatPermissions' from
'pyrogram.enums'` — one bad import in the new /manage panel crash-looped the
whole deployment (Bot DM commands silently dead). ChatPermissions and
ChatPrivileges only exist in pyrogram.types in the cbgram 3.x lineage.

This walks the whole tree with AST so every module — present and future — is
checked. It needs no pyrogram install (the normal test suite can't import
pyrogram).
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_ROOTS = (ROOT / "music", ROOT / "waifu")

TYPES_ONLY = {"ChatPermissions", "ChatPrivileges"}


def _enums_import_offenders():
    offenders = []
    for scan_root in SCAN_ROOTS:
        for path in scan_root.rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom):
                    continue
                if node.module != "pyrogram.enums":
                    continue
                for alias in node.names:
                    if alias.name in TYPES_ONLY:
                        offenders.append(f"{path.relative_to(ROOT)}: {alias.name}")
    return offenders


class EnumsVsTypesTest(unittest.TestCase):
    def test_no_types_only_names_imported_from_pyrogram_enums(self):
        self.assertEqual(_enums_import_offenders(), [])


if __name__ == "__main__":
    unittest.main()

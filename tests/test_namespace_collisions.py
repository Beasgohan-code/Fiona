"""AST scan: stdlib `time` must never be used where `datetime.time` is meant.

Live crash (2026-12-01, UPDATENEWCHANNELMESSAGE, waifu /dailygift):
`datetime.combine(today, time.min)` raised
`AttributeError: module 'time' has no attribute 'min'` — the file did
`import time` (stdlib) and meant `datetime.time.min`. CI cannot see this:
nothing imports and runs that handler path in tests.

This scan flags any attribute access `<alias>.min` / `<alias>.max` where
`<alias>` is bound to the stdlib `time` module (and the name has NOT been
rebound by `from datetime import time`).
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "node_modules", ".venv", "dist", "build", "__pycache__", "assets"}


def _time_bindings(tree: ast.AST) -> dict:
    """name -> True when the name is bound to the stdlib `time` module."""
    bindings = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "time":
                    bindings[alias.asname or "time"] = True
        elif isinstance(node, ast.ImportFrom) and node.module == "datetime":
            for alias in node.names:
                if alias.name == "time":
                    bindings[alias.asname or "time"] = False  # rebound to datetime.time
    return bindings


class TimeNamespaceCollisionTest(unittest.TestCase):
    def test_no_stdlib_time_min_max_without_rebinding(self):
        offenders = []
        for py in ROOT.rglob("*.py"):
            if any(part in SKIP_DIRS for part in py.parts):
                continue
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            bindings = _time_bindings(tree)
            stdlib_time = {name for name, is_stdlib in bindings.items() if is_stdlib}
            if not stdlib_time:
                continue
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Attribute)
                    and node.attr in {"min", "max"}
                    and isinstance(node.value, ast.Name)
                    and node.value.id in stdlib_time
                ):
                    offenders.append(f"{py.relative_to(ROOT)}:{node.lineno} {node.value.id}.{node.attr}")
        self.assertEqual(
            offenders,
            [],
            "stdlib `time` used where datetime.time is meant:\n" + "\n".join(offenders),
        )

    def test_balance_dailygift_combines_correctly(self):
        src = (ROOT / "waifu/aoiwaifu/modules/balance.py").read_text(encoding="utf-8")
        self.assertIn("datetime.combine(today, datetime.min.time())", src)
        self.assertNotIn(", time.min)", src)


if __name__ == "__main__":
    unittest.main()

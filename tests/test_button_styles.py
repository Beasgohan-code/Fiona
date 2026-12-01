"""Every premium_button in the Waifu package must pass an explicit style.

House style is semantic: PRIMARY for navigation / neutral choices, SUCCESS
for affirmative money-and-confirm actions, DANGER for destructive ones.
Unstyled buttons render inconsistently next to their styled siblings, so
this pin fails the suite the moment a new unstyled premium_button appears.
(rich_ui.py itself is excluded: it *defines* premium_button/pbtn.)
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WAIFU = ROOT / "waifu"

ALLOWED_STYLES = {"PRIMARY", "SUCCESS", "DANGER", None}  # None used for "selected vs not" pickers? none today — kept for resilience


def _premium_button_calls():
    for path in sorted(WAIFU.rglob("*.py")):
        if path.name == "rich_ui.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Name) and func.id == "premium_button"):
                continue
            kwargs = {kw.arg for kw in node.keywords if kw.arg}
            yield path.relative_to(ROOT), node.lineno, kwargs


class ButtonStylesTest(unittest.TestCase):
    def test_every_premium_button_passes_an_explicit_style(self):
        missing = [
            f"{path}:{lineno}"
            for path, lineno, kwargs in _premium_button_calls()
            if "style" not in kwargs
        ]
        self.assertEqual(missing, [], f"unstyled premium_button calls: {missing}")

    def test_styles_are_from_the_supported_set(self):
        offenders = []
        for path in sorted(WAIFU.rglob("*.py")):
            if path.name == "rich_ui.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if not (isinstance(func, ast.Name) and func.id == "premium_button"):
                    continue
                for kw in node.keywords:
                    if kw.arg == "style" and isinstance(kw.value, ast.Constant):
                        value = kw.value.value
                        if value not in ALLOWED_STYLES:
                            offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} style={value!r}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()

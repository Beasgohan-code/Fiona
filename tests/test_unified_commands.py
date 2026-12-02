"""Menu <-> handler contracts for the curated BotFather menus.

The Telegram command menus in ``unified_commands.py`` advertise commands that
users can see before they ever type one. This suite pins three promises:

1. Every advertised command actually resolves to a registered handler —
   either a literal command token in a handler filter, or a music command
   table entry in ``strings/cmds/en.yml`` (via ``command("KEY")``).
2. Every ``command("SOME_KEY")`` reference in the music plugins exists in
   ``strings/cmds/en.yml`` — a missing key kills that command filter at
   check time.
3. ``validate_command_list`` enforces Telegram's own constraints
   (<=100 entries, no duplicates, name/description validity).
"""
import ast
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import unified_commands as uc  # noqa: E402

SCAN_ROOTS = ("music", "waifu")


def _iter_command_calls():
    for root in SCAN_ROOTS:
        for file in Path(ROOT / root).rglob("*.py"):
            try:
                tree = ast.parse(file.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                name = (
                    fn.id
                    if isinstance(fn, ast.Name)
                    else (fn.attr if isinstance(fn, ast.Attribute) else None)
                )
                if name != "command" or not node.args:
                    continue
                yield file, node.args[0]


def _literal_values(arg):
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        yield arg.value
    elif isinstance(arg, (ast.List, ast.Tuple)):
        for el in arg.elts:
            if isinstance(el, ast.Constant) and isinstance(el.value, str):
                yield el.value


def _menu_names():
    for chunk in (uc.PRIVATE_COMMANDS, uc.GROUP_COMMANDS, uc.ADMIN_COMMANDS):
        for name, _ in chunk:
            yield name.lower()


def _registered_tokens():
    tokens = set()
    cmds = yaml.safe_load((ROOT / "music" / "strings" / "cmds" / "en.yml").read_text(encoding="utf-8"))

    def flatten(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from flatten(item)

    for value in cmds.values():
        for token in flatten(value):
            tokens.add(token.lower().lstrip("/"))
    for _, arg in _iter_command_calls():
        for value in _literal_values(arg):
            tokens.add(value.lower().lstrip("/"))
    return tokens


class MenuCoverageTests(unittest.TestCase):
    def test_every_advertised_command_resolves_to_a_handler(self):
        registered = _registered_tokens()
        missing = sorted({name for name in _menu_names() if name not in registered})
        self.assertEqual(
            [],
            missing,
            f"BotFather menus advertise commands no handler can answer: {missing}",
        )

    def test_every_command_key_reference_exists_in_en_yml(self):
        cmds = yaml.safe_load((ROOT / "music" / "strings" / "cmds" / "en.yml").read_text(encoding="utf-8"))
        missing = []
        for file, arg in _iter_command_calls():
            for value in _literal_values(arg):
                if value.isupper() and value not in cmds:
                    missing.append(f"{file.relative_to(ROOT)}: {value}")
        self.assertEqual([], missing)


class MenuShapeTests(unittest.TestCase):
    def test_validate_command_list_accepts_repo_menus(self):
        for chunk in (uc.PRIVATE_COMMANDS, uc.GROUP_COMMANDS, uc.ADMIN_COMMANDS):
            uc.validate_command_list(chunk)  # must not raise

    def test_validate_command_list_rejects_duplicates(self):
        with self.assertRaises(ValueError):
            uc.validate_command_list((("start", "one"), ("start", "two")))

    def test_validate_command_list_rejects_overlong_and_invalid(self):
        with self.assertRaises(ValueError):
            uc.validate_command_list(tuple((f"cmd{i}", "x") for i in range(101)))
        with self.assertRaises(ValueError):
            uc.validate_command_list((("bad name!", "x"),))
        with self.assertRaises(ValueError):
            uc.validate_command_list((("ok", ""),))

    def test_menus_stay_within_telegram_scope_limits(self):
        for chunk in (uc.PRIVATE_COMMANDS, uc.GROUP_COMMANDS, uc.ADMIN_COMMANDS):
            self.assertLessEqual(len(chunk), 100)
            names = [name for name, _ in chunk]
            self.assertEqual(len(names), len(set(names)))


if __name__ == "__main__":
    unittest.main()

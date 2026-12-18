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
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import unified_commands as uc  # noqa: E402


def _load_en_cmds():
    """Parse strings/cmds/en.yml without requiring PyYAML.

    The focused test requirements intentionally stay small; this fallback also
    lets the test run in environments without PyYAML. The file uses a simple
    ``KEY : ["a", "b"]`` / ``KEY : value`` shape, which the fallback parses;
    where PyYAML is installed, the real parser wins."""
    path = ROOT / "music" / "strings" / "cmds" / "en.yml"
    try:
        import yaml  # type: ignore

        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except ImportError:
        commands = {}
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", line)
            if not match:
                continue
            key, value = match.group(1), match.group(2).strip()
            if value.startswith("["):
                items = re.findall(r'"([^"]*)"|\'([^\']*)\'', value)
                commands[key] = [double or single for double, single in items]
            elif value:
                commands[key] = value.strip().strip('"').strip("'")
        return commands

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
    cmds = _load_en_cmds()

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

    def test_full_admin_command_catalog_resolves_to_handlers(self):
        registered = _registered_tokens()
        missing = sorted({name.lower() for name, _ in uc.ADMIN_ONLY_COMMANDS if name.lower() not in registered})
        self.assertEqual([], missing, f"Admin help catalogue contains unregistered commands: {missing}")

    def test_wordseek_aliases_do_not_conflict_with_other_handlers(self):
        game_commands = {"wordseek", "new", "new4", "new5", "new6", "hint", "wordend", "leaderboard", "myscore", "suggestword"}
        other_literals = set()
        for file, arg in _iter_command_calls():
            if file == ROOT / "waifu/aoiwaifu/plugins/wordseek/plugin.py":
                continue
            other_literals.update(value.lower().lstrip("/") for value in _literal_values(arg))
        for value in _load_en_cmds().values():
            if isinstance(value, str):
                other_literals.add(value.lower().lstrip("/"))
            elif isinstance(value, list):
                other_literals.update(str(item).lower().lstrip("/") for item in value)
        self.assertTrue(game_commands.isdisjoint(other_literals), game_commands & other_literals)
        self.assertIn("end", other_literals)  # Existing music command stays intact.
        self.assertNotIn("end", game_commands)

    def test_sticker_commands_do_not_conflict_with_other_handlers(self):
        commands = {"q", "qr", "stickerid", "stickerinfo", "stinfo", "getsticker", "stickerfile", "getvidsticker", "getvideo", "mmf"}
        other = set()
        for file, arg in _iter_command_calls():
            if file == ROOT / "waifu/aoiwaifu/plugins/stickers/plugin.py":
                continue
            other.update(value.lower().lstrip("/") for value in _literal_values(arg))
        for value in _load_en_cmds().values():
            if isinstance(value, str):
                other.add(value.lower().lstrip("/"))
            elif isinstance(value, list):
                other.update(str(item).lower().lstrip("/") for item in value)
        self.assertTrue(commands.isdisjoint(other), commands & other)

    def test_every_command_key_reference_exists_in_en_yml(self):
        cmds = _load_en_cmds()
        missing = []
        for file, arg in _iter_command_calls():
            for value in _literal_values(arg):
                if value.isupper() and value not in cmds:
                    missing.append(f"{file.relative_to(ROOT)}: {value}")
        self.assertEqual([], missing)


class MenuShapeTests(unittest.TestCase):
    def test_removed_plugins_are_not_advertised_but_wordseek_remains(self):
        removed = {"wordgame", "karma", "topkarma", "wordfilter", "trivia", "bet", "dart", "bowl", "basket", "football", "gametop"}
        for menu in (uc.PRIVATE_COMMANDS, uc.GROUP_COMMANDS, uc.ADMIN_COMMANDS):
            self.assertTrue(removed.isdisjoint({name for name, _ in menu}))
        self.assertIn("wordseek", {name for name, _ in uc.GROUP_COMMANDS})

    def test_validate_command_list_accepts_repo_menus(self):
        for chunk in (uc.PRIVATE_COMMANDS, uc.GROUP_COMMANDS, uc.ADMIN_COMMANDS):
            uc.validate_command_list(chunk)  # must not raise
        uc.validate_command_list(uc.ADMIN_ONLY_COMMANDS)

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

"""Maintenance state has one clear, fail-open API and a legacy compatibility alias."""

import ast
import asyncio
import logging
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MEMORYDB = ROOT / "music/AoiMusic/utils/database/memorydatabase.py"


class _OnOffCollection:
    def __init__(self, record=None, error=None):
        self.record = record
        self.error = error
        self.read_count = 0

    async def find_one(self, query):
        self.read_count += 1
        if self.error is not None:
            raise self.error
        return self.record


def _maintenance_api(collection):
    """Compile only the small state helpers against an isolated fake collection."""
    tree = ast.parse(MEMORYDB.read_text(encoding="utf-8"))
    wanted = {"get_maintenance_state", "is_maintenance_active", "is_maintenance"}
    functions = [
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted
    ]
    found = {function.name for function in functions}
    if found != wanted:
        raise AssertionError(f"maintenance helpers missing from source: {sorted(wanted - found)}")
    module = ast.Module(body=functions, type_ignores=[])
    namespace = {
        "maintenance": [],
        "onoffdb": collection,
        "logging": logging,
        "__name__": "test_maintenance_state",
    }
    exec(compile(module, str(MEMORYDB), "exec"), namespace)
    return namespace


class MaintenanceStateTests(unittest.TestCase):
    def test_all_runtime_gates_use_the_explicit_active_helper(self):
        paths = (
            ROOT / "music/strings/__init__.py",
            ROOT / "music/AoiMusic/utils/decorators/language.py",
            ROOT / "music/AoiMusic/utils/decorators/admins.py",
            ROOT / "music/AoiMusic/utils/decorators/play.py",
            ROOT / "music/AoiMusic/plugins/admins/stop.py",
            ROOT / "music/AoiMusic/plugins/sudo/maintenance.py",
        )
        for path in paths:
            with self.subTest(path=path.relative_to(ROOT)):
                source = path.read_text(encoding="utf-8")
                self.assertIn("is_maintenance_active", source)
                self.assertNotIn("is_maintenance()", source)

    def test_persisted_off_and_on_states_are_explicit_and_cached(self):
        for record, expected in ((None, False), ({"on_off": 1}, True)):
            with self.subTest(expected=expected):
                collection = _OnOffCollection(record=record)
                api = _maintenance_api(collection)
                state = asyncio.run(api["get_maintenance_state"]())
                self.assertIs(state, expected)
                self.assertIs(asyncio.run(api["is_maintenance_active"]()), expected)
                self.assertIs(asyncio.run(api["is_maintenance"]()), not expected)
                self.assertEqual(collection.read_count, 1)

    def test_mongo_errors_report_unknown_but_fail_open_for_command_gates(self):
        collection = _OnOffCollection(error=RuntimeError("database unavailable"))
        api = _maintenance_api(collection)
        with self.assertLogs("test_maintenance_state", level="WARNING") as captured:
            state = asyncio.run(api["get_maintenance_state"]())
            active = asyncio.run(api["is_maintenance_active"]())
            legacy = asyncio.run(api["is_maintenance"]())
        self.assertIsNone(state)
        self.assertFalse(active)
        self.assertTrue(legacy)
        self.assertEqual(len(captured.records), 3)  # unknown is rechecked, never cached as OFF
        self.assertEqual(api["maintenance"], [])

    def test_legacy_is_maintenance_keeps_its_inverse_contract(self):
        collection = _OnOffCollection(record={"on_off": 1})
        api = _maintenance_api(collection)
        self.assertTrue(asyncio.run(api["is_maintenance_active"]()))
        self.assertFalse(asyncio.run(api["is_maintenance"]()))


if __name__ == "__main__":
    unittest.main()

"""The moderation duration parser rejects pathological values without raising."""
from __future__ import annotations

import ast
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "music/AoiMusic/utils/manage_helpers.py"


def _load_parse_time():
    tree = ast.parse(HELPERS.read_text(encoding="utf-8"))
    names = {"_TIME_RE", "_MAX_TIMED_ACTION_SECONDS"}
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in names for target in node.targets
        ):
            nodes.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name == "parse_time":
            nodes.append(node)
    namespace = {
        "re": re,
        "datetime": datetime,
        "timedelta": timedelta,
        "timezone": timezone,
        "Optional": Optional,
        "Tuple": Tuple,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(HELPERS), "exec"), namespace)
    return namespace["parse_time"]


class ManageTimeParserTests(unittest.TestCase):
    def setUp(self):
        self.parse_time = _load_parse_time()

    def test_valid_durations_keep_the_requested_units(self):
        until, seconds, label = self.parse_time("2h")
        self.assertIsInstance(until, datetime)
        self.assertEqual(until.tzinfo, timezone.utc)
        self.assertEqual(seconds, 7200)
        self.assertEqual(label, "2 hrs")

    def test_subminimum_durations_report_the_actual_enforced_minimum(self):
        until, seconds, label = self.parse_time("1s")
        self.assertIsInstance(until, datetime)
        self.assertEqual(seconds, 35)
        self.assertEqual(label, "35 secs")

    def test_invalid_and_overlong_inputs_fail_closed(self):
        for value in (None, "", "forever", "-5m", "367d", "999999999999999999999w", "9" * 1000 + "s"):
            with self.subTest(value=str(value)[:24]):
                self.assertEqual(self.parse_time(value), (None, 0, ""))


if __name__ == "__main__":
    unittest.main()

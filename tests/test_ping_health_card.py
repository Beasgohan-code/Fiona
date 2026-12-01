"""Tests for the /ping service-health console.

The module can't be imported (pyrogram/aoiwaifu stubs would be heavy), so the
pure helpers are extracted from the real source via AST and exec'd with stubs.
The two command handlers are source-pinned to share _health_card.
"""
import ast
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "ping.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)

KEEP = {"_format_uptime", "_process_stats", "_health_rows", "_health_card"}


def _exec_helpers(stubs=None):
    namespace = {
        "time": __import__("time"),
        "START_TIME_PING": __import__("time").time() - 3661,
        "rich_card": lambda title, body, emoji: f"{emoji}|{title}|{body}",
        "rich_table": lambda headers, rows: "TABLE(" + ";".join(f"{a}={b}" for a, b in rows) + ")",
    }
    namespace.update(stubs or {})
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name in KEEP:
            exec(compile(ast.Module(body=[node], type_ignores=[]), "ping.py", "exec"), namespace)
    return namespace


class FakePsutil(types.ModuleType):
    def __init__(self):
        super().__init__("psutil")

    def Process(self, pid):
        proc = self

        class _Proc:
            def memory_info(self):
                return types.SimpleNamespace(rss=512 * 1024 * 1024)

            def cpu_percent(self, interval=None):
                assert interval is None  # non-blocking contract
                return 7.5

            def num_threads(self):
                return 11

        return _Proc()


class HealthRowsTests(unittest.TestCase):
    def setUp(self):
        self._saved = sys.modules.get("psutil")

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("psutil", None)
        else:
            sys.modules["psutil"] = self._saved

    def test_full_console_with_psutil(self):
        sys.modules["psutil"] = FakePsutil()
        ns = _exec_helpers()
        rows = ns["_health_rows"](12.34)
        keys = [k for k, _ in rows]
        self.assertEqual(keys, ["Telegram response", "Process uptime", "Memory (RSS)", "CPU (process)", "Threads", "Bot status"])
        values = dict(rows)
        self.assertIn("12.34 ms", values["Telegram response"])
        self.assertIn("512.0 MB", values["Memory (RSS)"])
        self.assertIn("7.5%", values["CPU (process)"])
        self.assertEqual(values["Threads"], "<code>11</code>")

    def test_graceful_degradation_without_psutil(self):
        # None in sys.modules makes `import psutil` raise ImportError, which
        # _process_stats treats as "not installed" — deterministic wherever psutil
        # is or isn't present (the plain pop() only worked on bare machines).
        sys.modules["psutil"] = None
        ns = _exec_helpers()
        rows = ns["_health_rows"](5.0)
        keys = [k for k, _ in rows]
        self.assertEqual(keys, ["Telegram response", "Process uptime", "Bot status"])

    def test_health_card_wraps_a_table(self):
        sys.modules["psutil"] = FakePsutil()
        ns = _exec_helpers()
        card = ns["_health_card"](1.5)
        self.assertIn("Nyxa service health", card)
        self.assertIn("Memory (RSS)", card)
        self.assertIn("<b>Online</b>", card)


class PingSourcePins(unittest.TestCase):
    def test_both_frameworks_share_the_card_builder(self):
        handler_sections = SRC.split("def _health_card", 1)[1]
        self.assertEqual(handler_sections.count("_health_card("), 2)

    def test_table_is_built_in_exactly_one_place(self):
        self.assertEqual(SRC.count("rich_table("), 1)


if __name__ == "__main__":
    unittest.main()

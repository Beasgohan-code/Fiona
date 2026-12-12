"""The /ping status card must not stall the shared bot event loop."""

import ast
import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SYSTEM_STATS = ROOT / "music/AoiMusic/utils/sys.py"
PING_HANDLER = ROOT / "music/AoiMusic/plugins/tools/ping.py"


def load_function(path: Path, name: str, namespace: dict):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


class SystemStatsPerformanceTests(unittest.TestCase):
    def test_cpu_sample_is_nonblocking_and_keeps_other_metrics(self):
        cpu_calls = []

        class FakePsutil:
            @staticmethod
            def cpu_percent(*, interval):
                cpu_calls.append(interval)
                if interval is not None:
                    raise AssertionError("status sampling must not wait for a CPU interval")
                return 36.7

            @staticmethod
            def virtual_memory():
                return SimpleNamespace(percent=63.1)

            @staticmethod
            def disk_usage(path):
                if path != "/":
                    raise AssertionError("keep reporting the root filesystem")
                return SimpleNamespace(percent=83.3)

        bot_sys_stats = load_function(
            SYSTEM_STATS,
            "bot_sys_stats",
            {
                "time": SimpleNamespace(time=lambda: 160),
                "psutil": FakePsutil,
                "_boot_": 60,
                "get_readable_time": lambda seconds: f"uptime={seconds}",
            },
        )
        self.assertEqual(
            asyncio.run(bot_sys_stats()),
            ("uptime=100", "36.7%", "63.1%", "83.3%"),
        )
        self.assertEqual(cpu_calls, [None])

    def test_ping_latency_uses_monotonic_high_resolution_timer(self):
        tree = ast.parse(PING_HANDLER.read_text(encoding="utf-8"))
        handler = next(
            node
            for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "ping_com"
        )
        perf_counter_calls = [
            node
            for node in ast.walk(handler)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "perf_counter"
        ]
        self.assertEqual(len(perf_counter_calls), 2)
        self.assertFalse(
            any(
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "datetime"
                and node.attr == "now"
                for node in ast.walk(handler)
            )
        )


if __name__ == "__main__":
    unittest.main()

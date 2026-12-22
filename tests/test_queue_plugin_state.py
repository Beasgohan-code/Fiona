"""Queue timer state must be bounded and scoped to one chat/panel."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "music/AoiMusic/plugins/tools/queue.py"


class _FakeTTLCache(dict):
    @classmethod
    def __class_getitem__(cls, _item):
        return cls

    def __init__(self, *, maxsize, ttl):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl


class QueueTimerStateTests(unittest.TestCase):
    def test_timer_state_is_bounded_and_scoped_by_chat_track_and_panel(self):
        tree = ast.parse(QUEUE.read_text(encoding="utf-8"))
        nodes = [
            node
            for node in tree.body
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "_QUEUE_TIMER_STATE"
            )
            or (isinstance(node, ast.FunctionDef) and node.name == "_queue_timer_key")
        ]
        namespace = {"TTLCache": _FakeTTLCache}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(QUEUE), "exec"), namespace)

        cache = namespace["_QUEUE_TIMER_STATE"]
        key = namespace["_queue_timer_key"]
        self.assertEqual(cache.maxsize, 10_000)
        self.assertEqual(cache.ttl, 6 * 60 * 60)

        first = key(-1001, "same-track", 200)
        other_chat = key(-1002, "same-track", 200)
        other_panel = key(-1001, "same-track", 201)
        cache[first] = False
        cache[other_chat] = True
        cache[other_panel] = True
        self.assertFalse(cache[first])
        self.assertTrue(cache[other_chat])
        self.assertTrue(cache[other_panel])

    def test_timer_loops_stop_when_a_panel_state_is_missing_or_disabled(self):
        source = QUEUE.read_text(encoding="utf-8")
        self.assertEqual(source.count("_QUEUE_TIMER_STATE.get(timer_key, False)"), 2)
        self.assertEqual(source.count("_QUEUE_TIMER_STATE.pop(timer_key, None)"), 2)


if __name__ == "__main__":
    unittest.main()

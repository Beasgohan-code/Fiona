"""The music markup watchdog keeps only bounded, short-lived panel state."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CALLBACK = ROOT / "music/AoiMusic/plugins/admins/callback.py"


class _FakeTTLCache(dict):
    @classmethod
    def __class_getitem__(cls, _item):
        return cls

    def __init__(self, *, maxsize, ttl):
        super().__init__()
        self.maxsize = maxsize
        self.ttl = ttl

    def __setitem__(self, key, value):
        if key not in self and len(self) >= self.maxsize:
            del self[next(iter(self))]
        super().__setitem__(key, value)


class MusicPanelStateTests(unittest.TestCase):
    def _load_state(self):
        tree = ast.parse(CALLBACK.read_text(encoding="utf-8"))
        wanted = {"_MAX_TRACKED_PANEL_CHATS", "_MAX_PANEL_STATES_PER_CHAT"}
        nodes = []
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in wanted
                for target in node.targets
            ):
                nodes.append(node)
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id == "wrong"
            ):
                nodes.append(node)
            elif isinstance(node, ast.FunctionDef) and node.name == "_set_panel_markup_state":
                nodes.append(node)
        namespace = {"TTLCache": _FakeTTLCache}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(CALLBACK), "exec"), namespace)
        return namespace

    def test_cache_and_nested_message_history_have_fixed_limits(self):
        state = self._load_state()
        cache = state["wrong"]
        set_state = state["_set_panel_markup_state"]
        self.assertEqual(cache.maxsize, 2048)
        self.assertEqual(cache.ttl, 24 * 60 * 60)

        for message_id in range(100):
            set_state(-1001, message_id, message_id % 2 == 0)
        self.assertEqual(len(cache[-1001]), 64)
        self.assertNotIn(0, cache[-1001])
        self.assertTrue(cache[-1001][98])
        self.assertFalse(cache[-1001][99])

    def test_markup_state_isolated_by_chat_even_for_same_message_id(self):
        state = self._load_state()
        set_state = state["_set_panel_markup_state"]
        set_state(-1001, 200, False)
        set_state(-1002, 200, True)
        self.assertFalse(state["wrong"][-1001][200])
        self.assertTrue(state["wrong"][-1002][200])

    def test_handlers_write_through_the_bounded_state_helper(self):
        tree = ast.parse(CALLBACK.read_text(encoding="utf-8"))
        for function_name in ("markup_panel", "main_markup_"):
            function = next(
                node
                for node in tree.body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == function_name
            )
            calls = {
                node.func.id
                for node in ast.walk(function)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            }
            with self.subTest(function=function_name):
                self.assertIn("_set_panel_markup_state", calls)
                self.assertNotIn("wrong", calls)


if __name__ == "__main__":
    unittest.main()

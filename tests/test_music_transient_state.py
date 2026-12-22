"""Transient voice-chat plugin state stays bounded under chat churn."""
from __future__ import annotations

import ast
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEEKER = ROOT / "music/AoiMusic/plugins/misc/seeker.py"
AUTOLEAVE = ROOT / "music/AoiMusic/plugins/misc/autoleave.py"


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


def _load_caches(path, names):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    wanted = set(names)
    nodes = [
        node
        for node in tree.body
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id in wanted
        )
        or (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "_MAX_TRACKED_CALL_CHATS" for target in node.targets)
        )
    ]
    namespace = {"TTLCache": _FakeTTLCache, "datetime": datetime}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class MusicTransientStateTests(unittest.TestCase):
    def test_seeker_call_and_mute_state_have_size_and_time_limits(self):
        state = _load_caches(SEEKER, {"muted", "_call_presence_failures"})
        self.assertEqual(state["muted"].maxsize, 2048)
        self.assertEqual(state["muted"].ttl, 120)
        self.assertEqual(state["_call_presence_failures"].maxsize, 4096)
        self.assertEqual(state["_call_presence_failures"].ttl, 60)

    def test_autoend_schedule_expires_even_if_global_autoend_is_disabled(self):
        state = _load_caches(AUTOLEAVE, {"autoend"})
        self.assertEqual(state["autoend"].maxsize, 4096)
        self.assertEqual(state["autoend"].ttl, 5 * 60)


if __name__ == "__main__":
    unittest.main()

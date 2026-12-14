"""Default links work in both sides without enabling the optional claim gate."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
URL = "https://t.me/Nyxa_official"


def read_config(path, names, values):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    selected = []
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
        )
        if isinstance(target, ast.Name) and target.id in names:
            selected.append(node)
    getter = lambda key, default="": values.get(key, default)
    namespace = {"getenv": getter, "os": SimpleNamespace(getenv=getter)}
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), "exec"), namespace)
    return [namespace[name] for name in names]


class SupportLinkTests(unittest.TestCase):
    def test_defaults_and_explicit_overrides(self):
        for path, names in ((ROOT / "music/config/config.py", ("SUPPORT_CHANNEL", "SUPPORT_GROUP")),
                            (ROOT / "waifu/aoiwaifu/config.py", ("SUPPORT_CHAT", "UPDATE_CHAT"))):
            self.assertEqual(read_config(path, names, {}), [URL, URL])
            self.assertEqual(read_config(path, names, {names[0]: "", names[1]: "https://t.me/other"}),
                             ["", "https://t.me/other"])

    def test_example_does_not_enable_claim_gate(self):
        env = (ROOT / ".env.example").read_text(encoding="utf-8")
        for key in ("SUPPORT_CHANNEL", "SUPPORT_GROUP", "SUPPORT_CHAT", "UPDATE_CHAT"):
            self.assertIn(f"{key}={URL}", env)
        self.assertIn("SUPPORT_CHAT_ID=\n", env)

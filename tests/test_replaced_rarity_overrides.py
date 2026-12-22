"""Retired rarity weights must not leak into the reused IDs."""
import ast
import math
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


class Cursor:
    def __init__(self, documents):
        self.documents = documents

    async def to_list(self, length):
        return self.documents


class Collection:
    def __init__(self, documents):
        self.documents = documents

    def find(self, query):
        return Cursor(self.documents)


def load_function(path, name, scope):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class ReplacedRarityOverrideTests(unittest.IsolatedAsyncioTestCase):
    async def test_claim_loader_ignores_legacy_and_unnamed_reused_ids(self):
        documents = [
            {"rarity_id": 12, "rarity": "🎇 New Year Edition", "weight": 90},
            {"rarity_id": 13, "weight": 80},
            {"rarity_id": 1, "weight": 33},
        ]
        scope = {"db": {"claim_rarity_chances": Collection(documents)}, "_claim_weights_loaded": False,
                 "rarity_map": {1: "⚪ Common", 12: "⚜️ Divine Edition", 13: "💠 Prismatic Edition"},
                 "claim_rarity_weights": {1: 10, 12: 0.5, 13: 0.5}, "math": math,
                 "MAX_CLAIM_WEIGHT": 100.0, "MIN_POSITIVE_WEIGHT": 0.1,
                 "logger": SimpleNamespace(warning=lambda *_args: None)}
        loader = load_function(ROOT / "waifu/aoiwaifu/modules/hclaim.py", "load_claim_rarity_weights", scope)
        await loader()
        self.assertEqual(scope["claim_rarity_weights"], {1: 33.0, 12: 0.5, 13: 0.5})
        scope["_claim_weights_loaded"] = False
        documents.append({"rarity_id": 12, "rarity": "⚜️ Divine Edition", "weight": 2.0})
        await loader()
        self.assertEqual(scope["claim_rarity_weights"][12], 2.0)

    async def test_spawn_loader_ignores_old_names_and_accepts_new_overrides(self):
        documents = [
            {"rarity": "🎍 Festival Edition", "weight": 90, "enabled": True},
            {"rarity": "💠 Prismatic Edition", "weight": 2, "enabled": True},
        ]
        scope = {"db": {"spawn_rarity_chances": Collection(documents)}, "_spawn_weights_loaded": False,
                 "REPLACED_RARITIES": {"🎍 Festival Edition": "💠 Prismatic Edition"},
                 "RARITY_WEIGHTS": {"💠 Prismatic Edition": (0.5, True)}, "math": math,
                 "MAX_SPAWN_WEIGHT": 100.0, "MIN_POSITIVE_SPAWN_WEIGHT": 0.1,
                 "logger": SimpleNamespace(warning=lambda *_args: None, exception=lambda *_args: None)}
        loader = load_function(ROOT / "waifu/aoiwaifu/unit/aoi_send_img.py", "load_spawn_weight_overrides", scope)
        await loader()
        self.assertNotIn("🎍 Festival Edition", scope["RARITY_WEIGHTS"])
        self.assertEqual(scope["RARITY_WEIGHTS"]["💠 Prismatic Edition"], (2.0, True))

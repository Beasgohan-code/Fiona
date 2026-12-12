"""Shop snapshots must not sell retired/hidden rarities or charge for empty refreshes."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
SHOP = ROOT / "waifu/aoiwaifu/modules/shop.py"


def load_shop(state, current=None, refresh_results=None):
    tree = ast.parse(SHOP.read_text(encoding="utf-8"))
    names = {"_shop_state_is_current", "_shop_character_is_current", "_get_state", "claim_character", "refresh_shop_chars"}
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    for node in nodes:
        node.decorator_list = []
    user_collection = SimpleNamespace(find_one_and_update=AsyncMock())
    collection = SimpleNamespace(find_one=AsyncMock(return_value=current),
                                 find=lambda _query: SimpleNamespace(to_list=AsyncMock(return_value=refresh_results or [])))
    scope = {
        "_SHOP_RARITY_NAMES": frozenset({"⚪ Common"}), "RARITY_PRICE": {"⚪ Common": 20_000},
        "user_shop_state": {7: state}, "shop_claim_locks": set(),
        "_load_state": AsyncMock(return_value=None), "collection": collection,
        "user_collection": user_collection, "get_effective_lang": AsyncMock(return_value="en"),
        "tr": lambda text, _lang: text, "safe_split": lambda text, sep, n: text.split(sep, n - 1),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SHOP), "exec"), scope)
    return scope, user_collection, collection


def query():
    return SimpleNamespace(from_user=SimpleNamespace(id=7), data="claim_0", answer=AsyncMock())


class StaleShopTests(unittest.IsolatedAsyncioTestCase):
    async def test_hidden_and_retired_state_cannot_buy_or_refresh(self):
        for rarity in ("🎬 Cinematic Edition", "🎥 AMV Edition", "🎇 New Year Edition", "🎍 Festival Edition"):
            for handler in ("claim_character", "refresh_shop_chars"):
                with self.subTest(rarity=rarity, handler=handler):
                    scope, user_db, _catalog = load_shop({"rarity": rarity, "characters": [{"id": 1, "rarity": rarity}]})
                    callback = query()
                    await scope[handler](None, callback)
                    user_db.find_one_and_update.assert_not_awaited()
                    callback.answer.assert_awaited_once()

    async def test_mismatched_or_changed_catalog_character_cannot_be_purchased(self):
        for snapshot_rarity, current_rarity in (("🎬 Cinematic Edition", "⚪ Common"),
                                                ("⚪ Common", "🎬 Cinematic Edition"),
                                                ("⚪ Common", None)):
            state = {"rarity": "⚪ Common", "characters": [{"id": 1, "rarity": snapshot_rarity}]}
            current = {"id": 1, "rarity": current_rarity} if current_rarity else None
            scope, user_db, _catalog = load_shop(state, current=current)
            callback = query()
            await scope["claim_character"](None, callback)
            user_db.find_one_and_update.assert_not_awaited()
            callback.answer.assert_awaited_once()

    async def test_available_character_uses_current_catalog_price(self):
        state = {"rarity": "⚪ Common", "characters": [{"id": 1, "rarity": "⚪ Common"}]}
        scope, user_db, catalog = load_shop(state, current={"id": 1, "rarity": "⚪ Common"})
        # No matching wallet: inspect the attempted atomic purchase without a debit.
        user_db.find_one_and_update.return_value = None
        scope["ObjectId"] = lambda: "copy-id"
        scope["ReturnDocument"] = SimpleNamespace(AFTER="after")
        callback = query()
        await scope["claim_character"](None, callback)
        catalog.find_one.assert_awaited_once_with({"id": 1})
        self.assertEqual(user_db.find_one_and_update.await_args.args[0]["balance"], {"$gte": 20_000})
        self.assertEqual(user_db.find_one_and_update.await_args.args[1]["$inc"]["balance"], -20_000)
        self.assertFalse(scope["shop_claim_locks"])

    async def test_empty_refresh_never_deducts_coins(self):
        state = {"rarity": "⚪ Common", "characters": [{"id": 1, "rarity": "⚪ Common"}]}
        scope, user_db, _catalog = load_shop(state)
        callback = query()
        await scope["refresh_shop_chars"](None, callback)
        user_db.find_one_and_update.assert_not_awaited()
        self.assertIn("No characters", callback.answer.await_args.args[0])

"""Tests for the wishlist alert fan-out fired when an auction goes live.

The module is exec'd with stubbed pyrogram/aoiwaifu modules so the cursor
handling, blocklist filtering and failure behavior run for real. Stubs stay
installed for the whole test (the blocklist import is intentionally lazy) and
are restored afterwards. Source anchors pin the auction-side wiring.
"""
import asyncio
import contextlib
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTIFY_SRC_PATH = ROOT / "waifu" / "aoiwaifu" / "unit" / "wishlist_notify.py"
AUCTION_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "auction.py").read_text(encoding="utf-8")


class _Cursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    def __aiter__(self):
        async def gen():
            for doc in self._docs:
                yield doc

        return gen()


class _UserCollection:
    def __init__(self, docs, raise_on_find=False):
        self._docs = docs
        self._raise = raise_on_find
        self.filters = []

    def find(self, query, projection=None):
        if self._raise:
            raise RuntimeError("mongo down")
        self.filters.append(query)
        return _Cursor(self._docs)


@contextlib.contextmanager
def _load_module(docs, *, blocked=(), blocklist_raises=False, blocklist_importable=True, find_raises=False):
    sent = []
    user_collection = _UserCollection(docs, raise_on_find=find_raises)

    async def fake_send_panel(client, chat_id, text, **kwargs):
        sent.append((chat_id, text))
        return object()

    pyrogram = types.ModuleType("pyrogram")
    enums = types.ModuleType("pyrogram.enums")

    class _ParseMode:
        HTML = "HTML"

    enums.ParseMode = _ParseMode
    pyrogram.enums = enums

    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.premium_text = lambda s: s
    rich_ui.rich_card = lambda title, body, icon=None: f"{icon or ''} {title}\n{body}"
    rich_ui.rich_quote = lambda s: s
    rich_ui.send_panel = fake_send_panel

    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.user_collection = user_collection
    aoiwaifu.app = object()

    unit_pkg = types.ModuleType("aoiwaifu.unit")
    unit_pkg.rich_ui = rich_ui

    modules = {
        "pyrogram": pyrogram,
        "pyrogram.enums": enums,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit_pkg,
        "aoiwaifu.unit.rich_ui": rich_ui,
    }
    if blocklist_importable:
        blocklist = types.ModuleType("aoiwaifu.admin.blocklist")

        async def is_user_blocklisted(user_id):
            if blocklist_raises:
                raise RuntimeError("blocklist down")
            return user_id in blocked

        blocklist.is_user_blocklisted = is_user_blocklisted
        admin_pkg = types.ModuleType("aoiwaifu.admin")
        admin_pkg.blocklist = blocklist
        modules["aoiwaifu.admin"] = admin_pkg
        modules["aoiwaifu.admin.blocklist"] = blocklist

    saved = {}
    for name, module in modules.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = module
    try:
        code = NOTIFY_SRC_PATH.read_text(encoding="utf-8")
        module = types.ModuleType("wishlist_notify_under_test")
        exec(compile(code, str(NOTIFY_SRC_PATH), "exec"), module.__dict__)
        yield module, sent, user_collection
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def _run(coro):
    return asyncio.run(coro)


def _notify(module, seller_id=999):
    return _run(module.notify_wishlisters(
        object(),
        character_id="7",
        character={"name": "Zero Two", "anime": "Darling in the Franxx"},
        auction_id="abc123def456",
        start_price=5000,
        ends_at=9999999999,
        seller_id=seller_id,
    ))


class WishlistNotifyBehaviorTests(unittest.TestCase):
    def test_notifies_every_wishlister_but_seller_and_blocked(self):
        docs = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]
        with _load_module(docs, blocked={3}) as (module, sent, _):
            count = _notify(module, seller_id=2)
        recipients = sorted(chat_id for chat_id, _ in sent)
        # 2 is the seller (skipped), 3 is blocklisted (skipped) → 1 and 4 get the DM.
        self.assertEqual(recipients, [1, 4])
        self.assertEqual(count, 2)

    def test_query_uses_legacy_id_candidates(self):
        docs = [{"id": 1}]
        with _load_module(docs) as (module, _, collection):
            _notify(module)
        self.assertEqual(len(collection.filters), 1)
        query = collection.filters[0]
        in_clause = query["wishlist"]["$in"]
        self.assertIn("7", in_clause)
        self.assertIn("07", in_clause)
        self.assertIn(7, in_clause)

    def test_dm_points_at_how_to_bid(self):
        docs = [{"id": 1}]
        with _load_module(docs) as (module, sent, _):
            _notify(module)
        self.assertEqual(len(sent), 1)
        text = sent[0][1]
        self.assertIn("Zero Two", text)
        self.assertIn("/bid", text)

    def test_blocklist_failure_fails_closed(self):
        docs = [{"id": 1}, {"id": 2}]
        with _load_module(docs, blocklist_raises=True) as (module, sent, _):
            count = _notify(module)
        self.assertEqual((count, sent), (0, []))

    def test_blocklist_missing_module_sends_nothing(self):
        docs = [{"id": 1}]
        with _load_module(docs, blocklist_importable=False) as (module, sent, _):
            count = _notify(module)
        self.assertEqual((count, sent), (0, []))

    def test_mongo_failure_returns_zero_and_never_raises(self):
        with _load_module([], find_raises=True) as (module, sent, _):
            count = _notify(module)
        self.assertEqual((count, sent), (0, []))

    def test_id_candidates_match_legacy_storage(self):
        with _load_module([]) as (module, _, _):
            self.assertEqual(module._id_candidates("7"), ["7", "07", 7])
            self.assertEqual(module._id_candidates("42"), ["42", 42])
            self.assertEqual(module._id_candidates(""), [""])


class WishlistWiringTests(unittest.TestCase):
    def test_auction_notifies_wishlisters_after_posting(self):
        self.assertIn("from aoiwaifu.unit.wishlist_notify import notify_wishlisters", AUCTION_SRC)
        self.assertIn("notify_wishlisters(", AUCTION_SRC)
        insert = AUCTION_SRC.index("await auctions_collection.insert_one(auction)")
        notify = AUCTION_SRC.index("notify_wishlisters(")
        self.assertLess(insert, notify)

    def test_notify_call_is_swallowed_on_failure(self):
        notify = AUCTION_SRC.index("notify_wishlisters(")
        tail = AUCTION_SRC[notify:notify + 400]
        self.assertIn("except Exception", tail)

    def test_dm_mentions_how_to_bid(self):
        src = NOTIFY_SRC_PATH.read_text(encoding="utf-8")
        self.assertIn("/bid", src)
        self.assertIn("/auctions", src)


if __name__ == "__main__":
    unittest.main()

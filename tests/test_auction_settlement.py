"""Behavioral tests for auction settlement — the money path.

auction.py is exec'd with stubbed pyrogram/aoiwaifu modules and a tiny
in-memory Mongo stand-in, so the claim CAS, escrow delivery, seller payout,
refund queue and stuck-refund alerts run for real against mutable state.
"""
import asyncio
import contextlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
AUCTION_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "auction.py"


# ---------------------------------------------------------------- stub Mongo
def _values(doc, parts):
    if not parts:
        return [doc]
    head, rest = parts[0], parts[1:]
    value = doc.get(head, None) if isinstance(doc, dict) else None
    if value is None:
        return []
    if isinstance(value, list):
        out = []
        for item in value:
            if isinstance(item, dict):
                out.extend(_values(item, rest))
            elif not rest:
                out.append(item)
        return out
    if isinstance(value, dict):
        return _values(value, rest) if rest else [value]
    return [value] if not rest else []


def _field(doc, dotted):
    return _values(doc, dotted.split("."))


def _matches(doc, filt):
    for key, cond in filt.items():
        if key == "$or":
            if not any(_matches(doc, sub) for sub in cond):
                return False
            continue
        values = _field(doc, key)
        if isinstance(cond, dict):
            for op, operand in cond.items():
                if op == "$ne":
                    if any(v == operand for v in values):
                        return False
                elif op == "$gte":
                    if not any(v >= operand for v in values):
                        return False
                elif op == "$lte":
                    if not any(v <= operand for v in values):
                        return False
                elif op == "$in":
                    if not any(v in operand for v in values):
                        return False
                else:
                    raise AssertionError(f"unsupported operator in test fake: {op}")
        else:
            if not any(v == cond for v in values):
                return False
    return True


def _apply(doc, update):
    for key, value in (update.get("$set") or {}).items():
        doc[key] = value
    for key in (update.get("$unset") or {}):
        doc.pop(key, None)
    for key, value in (update.get("$inc") or {}).items():
        base = int(doc.get(key) or 0)
        doc[key] = base + value
    for key, value in (update.get("$push") or {}).items():
        lst = doc.setdefault(key, [])
        assert isinstance(lst, list)
        lst.append(value)
    for key, value in (update.get("$addToSet") or {}).items():
        lst = doc.setdefault(key, [])
        if value not in lst:
            lst.append(value)


class _Cursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        if isinstance(key, list):
            key = key[0][0]
        self._docs.sort(key=lambda d: (d.get(key) is None, d.get(key)))
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    def __aiter__(self):
        async def gen():
            for doc in self._docs:
                yield doc

        return gen()


class FakeCollection:
    def __init__(self, docs=(), fail_balance_ops=False, fail_user_insert=False):
        self.docs = [dict(d) for d in docs]
        self.fail_balance_ops = fail_balance_ops
        self.fail_user_insert = fail_user_insert
        self.update_calls = []

    def _is_balance_op(self, update):
        return "$inc" in update and "balance" in (update.get("$inc") or {})

    async def update_one(self, filt, update, upsert=False, **kwargs):
        self.update_calls.append((filt, update))
        if self._is_balance_op(update) and self.fail_balance_ops:
            return SimpleNamespace(modified_count=0, upserted_id=None, matched_count=0)
        for doc in self.docs:
            if _matches(doc, filt):
                _apply(doc, update)
                return SimpleNamespace(modified_count=1, upserted_id=None, matched_count=1)
        if upsert:
            if self.fail_user_insert:
                return SimpleNamespace(modified_count=0, upserted_id=None, matched_count=0)
            new = {}
            for key, cond in filt.items():
                if isinstance(cond, dict) or key.startswith("$") or "." in key:
                    continue
                new[key] = cond
            new.update(update.get("$setOnInsert") or {})
            _apply(new, {k: v for k, v in update.items() if k in ("$inc", "$push", "$addToSet")})
            self.docs.append(new)
            return SimpleNamespace(modified_count=0, upserted_id="upserted", matched_count=0)
        return SimpleNamespace(modified_count=0, upserted_id=None, matched_count=0)

    async def count_documents(self, filt, limit=0):
        return sum(1 for doc in self.docs if _matches(doc, filt))

    async def find_one(self, filt, projection=None):
        for doc in self.docs:
            if _matches(doc, filt):
                return dict(doc)
        return None

    def find(self, filt, projection=None):
        return _Cursor([dict(d) for d in self.docs if _matches(d, filt)])

    async def insert_one(self, doc):
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id="inserted")

    async def create_index(self, *args, **kwargs):
        return "index"


# ------------------------------------------------------------------ module
@contextlib.contextmanager
def _load_module(auction_docs, user_docs, refund_docs=(), *, fail_balance_ops=False, fail_user_insert=False):
    sent = []
    alerts = []

    auctions = FakeCollection(auction_docs)
    users = FakeCollection(user_docs, fail_balance_ops=fail_balance_ops, fail_user_insert=fail_user_insert)
    refunds = FakeCollection(refund_docs)

    async def fake_send_panel(client, chat_id, text, **kwargs):
        sent.append((chat_id, text))
        return object()

    async def fake_notify(key, title, detail=""):
        alerts.append((key, title, detail))
        return True

    async def fake_blocklist(user_id):
        return False

    pyrogram = types.ModuleType("pyrogram")
    enums = types.ModuleType("pyrogram.enums")

    class _ParseMode:
        HTML = "HTML"

    enums.ParseMode = _ParseMode
    pyrogram.enums = enums

    filters = types.ModuleType("pyrogram.filters")
    filters.command = lambda *a, **kw: ("command", a)
    filters.regex = lambda pattern: ("regex", pattern)
    filters.create = lambda *a, **kw: ("create", a)
    filters.private = "private"
    filters.group = "group"
    pyrogram.filters = filters

    types_mod = types.ModuleType("pyrogram.types")

    class InlineKeyboardMarkup:
        def __init__(self, rows):
            self.rows = rows

    types_mod.InlineKeyboardMarkup = InlineKeyboardMarkup
    pyrogram.types = types_mod

    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.premium_text = lambda s: s
    rich_ui.rich_card = lambda *a, **kw: " | ".join(str(x) for x in a)
    rich_ui.rich_quote = lambda s: str(s)
    rich_ui.premium_button = lambda text, **kw: ("btn", text)
    rich_ui.character_info_card = lambda *a, **kw: "card"
    rich_ui.edit_panel = lambda *a, **kw: None
    rich_ui.send_panel = fake_send_panel
    rich_ui.reply_notice = lambda *a, **kw: None
    rich_ui.reply_panel = fake_send_panel
    rich_ui.reply_photo_panel = fake_send_panel

    aoi_lang = types.ModuleType("aoiwaifu.unit.aoi_lang")

    async def fake_lang(*a, **kw):
        return "en"

    aoi_lang.get_effective_lang = fake_lang
    aoi_lang.tr = lambda s, lang=None, **kw: s

    blocklist = types.ModuleType("aoiwaifu.admin.blocklist")
    blocklist.is_user_blocklisted = fake_blocklist

    owner_alert = types.ModuleType("aoiwaifu.unit.owner_alert")
    owner_alert.notify_owner_alert = fake_notify

    aoiwaifu = types.ModuleType("aoiwaifu")

    class _App:
        def on_message(self, *a, **kw):
            def deco(fn):
                return fn
            return deco

        def on_callback_query(self, *a, **kw):
            def deco(fn):
                return fn
            return deco

    aoiwaifu.app = _App()
    aoiwaifu.db = {"character_auctions": auctions, "auction_refund_queue": refunds}
    aoiwaifu.user_collection = users

    unit_pkg = types.ModuleType("aoiwaifu.unit")
    admin_pkg = types.ModuleType("aoiwaifu.admin")
    modules = {
        "pyrogram": pyrogram,
        "pyrogram.enums": enums,
        "pyrogram.filters": filters,
        "pyrogram.types": types_mod,
        "aoiwaifu": aoiwaifu,
        "aoiwaifu.unit": unit_pkg,
        "aoiwaifu.unit.rich_ui": rich_ui,
        "aoiwaifu.unit.aoi_lang": aoi_lang,
        "aoiwaifu.unit.owner_alert": owner_alert,
        "aoiwaifu.admin": admin_pkg,
        "aoiwaifu.admin.blocklist": blocklist,
    }
    saved = {}
    for name, module in modules.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = module
    try:
        code = AUCTION_SRC.read_text(encoding="utf-8")
        module = types.ModuleType("auction_under_test")
        exec(compile(code, str(AUCTION_SRC), "exec"), module.__dict__)
        # Wire the stub collections exactly where the module looked them up.
        module.auctions_collection = auctions
        module.pending_refunds_collection = refunds
        yield module, SimpleNamespace(auctions=auctions, users=users, refunds=refunds, sent=sent, alerts=alerts)
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def _run(coro):
    return asyncio.run(coro)


def _auction(**overrides):
    base = {
        "auction_id": "testauc12345",
        "seller_id": 7,
        "seller_name": "Seller",
        "character": {
            "id": 55,
            "name": "Zero Two",
            "anime": "Darling in the Franxx",
            "rarity": "⭐ Legendary",
            "auction_instance_id": "testauc12345",
        },
        "character_id": "55",
        "start_price": 1000,
        "current_bid": 5000,
        "highest_bidder_id": 42,
        "highest_bidder_name": "Winner",
        "bidder_ids": [42],
        "bid_count": 3,
        "version": 3,
        "status": "active",
        "created_at": 1.0,
        "ends_at": 10.0,
        "chat_id": -100999,
        "message_id": 123,
    }
    base.update(overrides)
    return base


class SettlementTests(unittest.TestCase):
    def test_sold_auction_delivers_to_winner_and_pays_seller(self):
        auction = _auction()
        users = [
            {"id": 7, "balance": 100, "characters": []},
            {"id": 42, "balance": 6000, "characters": []},
        ]
        with _load_module([auction], users) as (module, store):
            result = _run(module._settle_auction(dict(auction), "ended"))
            self.assertTrue(result)
            seller = next(d for d in store.users.docs if d["id"] == 7)
            winner = next(d for d in store.users.docs if d["id"] == 42)
            self.assertEqual(seller["balance"], 5100)
            self.assertEqual(len(seller.get("auction_payouts") or []), 1)
            delivered = winner["characters"]
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["auction_instance_id"], "testauc12345")
            doc = next(d for d in store.auctions.docs if d["auction_id"] == "testauc12345")
            self.assertEqual(doc["status"], "closed")
            self.assertEqual(doc["closed_reason"], "sold")
            self.assertEqual(doc["winner_id"], 42)
            self.assertEqual(doc["final_price"], 5000)
            # Room announcement + winner DM both went out; no owner alert.
            recipients = [chat_id for chat_id, _ in store.sent]
            self.assertIn(-100999, recipients)
            self.assertIn(42, recipients)
            self.assertEqual(store.alerts, [])

    def test_settlement_is_idempotent_under_retry(self):
        auction = _auction()
        users = [
            {"id": 7, "balance": 100, "characters": []},
            {"id": 42, "balance": 6000, "characters": []},
        ]
        with _load_module([auction], users) as (module, store):
            first = _run(module._settle_auction(dict(auction), "ended"))
            second = _run(module._settle_auction(dict(auction), "ended"))
            self.assertTrue(first)
            self.assertFalse(second)
            seller = next(d for d in store.users.docs if d["id"] == 7)
            self.assertEqual(seller["balance"], 5100)
            self.assertEqual(len(seller.get("auction_payouts") or []), 1)

    def test_no_bids_returns_character_to_seller(self):
        auction = _auction(highest_bidder_id=None, highest_bidder_name=None, bidder_ids=[], bid_count=0)
        users = [{"id": 7, "balance": 100, "characters": []}]
        with _load_module([auction], users) as (module, store):
            result = _run(module._settle_auction(dict(auction), "ended"))
            self.assertTrue(result)
            seller = store.users.docs[0]
            self.assertEqual(seller["balance"], 100)  # untouched
            self.assertEqual(len(seller["characters"]), 1)
            doc = store.auctions.docs[0]
            self.assertEqual(doc["status"], "closed")
            self.assertEqual(doc["closed_reason"], "no_bids")

    def test_escrow_delivery_failure_keeps_auction_settling_and_alerts(self):
        auction = _auction()
        with _load_module([auction], [], fail_user_insert=True) as (module, store):
            result = _run(module._settle_auction(dict(auction), "ended"))
            self.assertFalse(result)
            doc = store.auctions.docs[0]
            self.assertEqual(doc["status"], "settling")
            keys = [key for key, _, _ in store.alerts]
            self.assertIn("auction-deliver-failed", keys)

    def test_seller_payout_failure_keeps_auction_settling_and_alerts(self):
        auction = _auction()
        users = [
            {"id": 7, "balance": 100, "characters": []},
            {"id": 42, "balance": 6000, "characters": []},
        ]
        with _load_module([auction], users, fail_balance_ops=True) as (module, store):
            result = _run(module._settle_auction(dict(auction), "ended"))
            self.assertFalse(result)
            doc = store.auctions.docs[0]
            self.assertEqual(doc["status"], "settling")
            keys = [key for key, _, _ in store.alerts]
            self.assertIn("auction-payout-failed", keys)
            # Winner got the character, seller was NOT paid out (no marker pushed).
            seller = next(d for d in store.users.docs if d["id"] == 7)
            self.assertEqual(seller.get("auction_payouts") or [], [])

    def test_refund_queue_failure_increments_attempts_and_alerts_at_five(self):
        refunds = [{
            "_id": "refund-doc-1",
            "refund_id": "refund:testauc12345:3:42",
            "user_id": 42,
            "amount": 5000,
            "status": "pending",
            "attempts": 4,
            "created_at": 1.0,
        }]
        with _load_module([], [], refunds, fail_balance_ops=True) as (module, store):
            processed = _run(module._process_pending_refunds())
            self.assertEqual(processed, 1)
            doc = store.refunds.docs[0]
            self.assertEqual(doc["attempts"], 5)
            self.assertEqual(doc["status"], "pending")
            keys = [key for key, _, _ in store.alerts]
            self.assertIn("refund-stuck:refund:testauc12345:3:42", keys)
            # A sixth failure must not re-alert (attempts != 5).
            processed = _run(module._process_pending_refunds())
            self.assertEqual(store.refunds.docs[0]["attempts"], 6)
            self.assertEqual(len(store.alerts), 1)

    def test_refund_queue_success_marks_done_without_alert(self):
        refunds = [{
            "_id": "refund-doc-1",
            "refund_id": "refund:testauc12345:3:42",
            "user_id": 42,
            "amount": 5000,
            "status": "pending",
            "attempts": 0,
            "created_at": 1.0,
        }]
        users = [{"id": 42, "balance": 100, "characters": []}]
        with _load_module([], users, refunds) as (module, store):
            processed = _run(module._process_pending_refunds())
            self.assertEqual(processed, 1)
            doc = store.refunds.docs[0]
            self.assertEqual(doc["status"], "done")
            # The bidder got their escrow back, idempotently marked.
            winner = store.users.docs[0]
            self.assertEqual(winner["balance"], 5100)
            self.assertEqual(len(winner.get("auction_refund_ids") or []), 1)
            self.assertEqual(store.alerts, [])


if __name__ == "__main__":
    unittest.main()

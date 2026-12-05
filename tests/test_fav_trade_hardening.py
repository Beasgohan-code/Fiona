"""Regression contracts for durable trade settlement and fav callbacks."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRADE_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "trade.py"
FAV_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "fav.py"


def _fn(src: str, name: str) -> str:
    tree = ast.parse(src)
    node = next(
        item for item in ast.walk(tree)
        if isinstance(item, (ast.AsyncFunctionDef, ast.FunctionDef)) and item.name == name
    )
    return "\n".join(src.splitlines()[node.lineno - 1:node.end_lineno])


class TradeClaimTests(unittest.TestCase):
    def setUp(self):
        self.src = TRADE_SRC.read_text(encoding="utf-8")

    def test_only_recipient_can_accept_before_settlement_starts(self):
        body = _fn(self.src, "on_trade_callback")
        recipient_check = body.index('user_id != int(operation["receiver_id"])')
        settle = body.index("outcome = await _settle_trade(trade_id)")
        self.assertLess(recipient_check, settle)
        self.assertIn('data.startswith("confirm_trade_")', body)

    def test_only_participants_can_decline_a_pending_trade(self):
        body = _fn(self.src, "on_trade_callback")
        participant_check = body.index('user_id not in {int(operation["sender_id"]), int(operation["receiver_id"])}')
        pending_check = body.index('if status != "pending":', participant_check)
        conditional_update = body.index('{"_id": trade_id, "status": "pending"}', pending_check)
        self.assertLess(participant_check, pending_check)
        self.assertLess(pending_check, conditional_update)

    def test_trade_offer_is_reloaded_from_durable_storage_after_restart(self):
        body = _fn(self.src, "on_trade_callback")
        cache_lookup = body.index("pending_trades.get(trade_id)")
        durable_lookup = body.index('trade_operations.find_one({"_id": trade_id})', cache_lookup)
        self.assertLess(cache_lookup, durable_lookup)
        self.assertIn("pending_trades.setdefault(trade_id, operation)", body)

    def test_local_trade_cleanup_uses_pop_and_releases_processing_claim(self):
        self.assertNotIn("del pending_trades[trade_id]", self.src)
        release = _fn(self.src, "_release_local_trade")
        self.assertIn("pending_trades.pop(str(trade_id), None)", release)
        self.assertIn("_processing_trades.discard(str(trade_id))", release)

    def test_blocklist_is_checked_when_offering_and_accepting(self):
        offer = _fn(self.src, "trade")
        settle = _fn(self.src, "_settle_trade")
        self.assertIn("is_user_blocklisted(sender_id)", offer)
        self.assertIn("is_user_blocklisted(receiver_id)", offer)
        self.assertIn('is_user_blocklisted(int(operation["sender_id"]))', settle)
        self.assertIn('is_user_blocklisted(int(operation["receiver_id"]))', settle)

    def test_active_participants_are_unique_and_offer_fails_closed_without_index(self):
        ensure = _fn(self.src, "_ensure_indexes")
        offer = _fn(self.src, "trade")
        self.assertIn('"participants"', ensure)
        self.assertIn("unique=True", ensure)
        self.assertIn('partialFilterExpression={"status": {"$in": ["pending", "settling"]}}', ensure)
        self.assertIn("if not await _ensure_indexes():", offer)
        self.assertIn("new offers are disabled until it succeeds", ensure)

    def test_expiry_normalizes_legacy_naive_mongodb_datetimes(self):
        helper = self.src[self.src.index("def _as_utc("):self.src.index("def _take_copy(")]
        settle = _fn(self.src, "_settle_trade")
        self.assertIn("value.replace(tzinfo=timezone.utc)", helper)
        self.assertIn('_as_utc(operation.get("expires_at"))', settle)


class FavCallbackTests(unittest.TestCase):
    def setUp(self):
        self.src = FAV_SRC.read_text(encoding="utf-8")

    def test_fav_yes_parses_uid_from_the_end(self):
        body = _fn(self.src, "fav_yes")
        self.assertIn("rpartition('_')", body)
        self.assertNotIn("parts = callback_query.data.split('_')", body)

    def test_fav_no_button_carries_owner_id(self):
        self.assertIn("fav_no_{user_id}", self.src)

    def test_fav_no_is_owner_gated(self):
        body = _fn(self.src, "fav_no")
        self.assertIn("from_user", body)
        self.assertIn("fav_no_", body)


if __name__ == "__main__":
    unittest.main()

"""Pin durable daily/weekly reward claims and magnet serialization."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BALANCE_SRC = (ROOT / "waifu/aoiwaifu/modules/balance.py").read_text(encoding="utf-8")
ECONOMY_SRC = (ROOT / "waifu/aoiwaifu/unit/economy.py").read_text(encoding="utf-8")


def _fn(src: str, name: str) -> str:
    tree = ast.parse(src)
    node = next(
        item for item in ast.walk(tree)
        if isinstance(item, (ast.AsyncFunctionDef, ast.FunctionDef)) and item.name == name
    )
    return "\n".join(src.splitlines()[node.lineno - 1:node.end_lineno])


class DailyGiftTests(unittest.TestCase):
    def test_daily_reward_is_an_idempotent_durable_claim(self):
        body = _fn(BALANCE_SRC, "daily_gift")
        self.assertIn('f"daily:{user_id}:{today.isoformat()}"', body)
        self.assertIn('claim_field="last_daily"', body)
        self.assertIn("coins=daily_amount", body)
        self.assertIn("claim.get(\"claimed\")", body)
        self.assertNotIn("_claim_gate(", body)

    def test_magnet_consumption_is_inside_the_per_user_critical_section(self):
        body = _fn(BALANCE_SRC, "daily_gift")
        lock = body.index("async with _store_db.user_lock(user_id):")
        consume = body.index('consume_item_unlocked(user_id, "magnet", 1)')
        claim = body.index("await claim_wallet_reward(")
        self.assertLess(lock, consume)
        self.assertLess(consume, claim)
        self.assertIn("ensure_migrated(user_id)", body)

    def test_wallet_claim_writes_marker_and_claim_date_atomically(self):
        body = _fn(ECONOMY_SRC, "claim_wallet_reward")
        self.assertIn('"status": "pending"', body)
        self.assertIn("claim_filter", body)
        self.assertIn('"$addToSet": {_MARKER_FIELD: operation_id}', body)
        self.assertIn('"$set": {claim_field: operation.get("claim_at")', body)
        self.assertIn('update["$inc"] = inc', body)
        self.assertIn("await _finish_wallet_operation(operation_id, uid)", body)

    def test_weekly_reward_uses_a_stable_window_key(self):
        body = _fn(BALANCE_SRC, "weekly_gift")
        self.assertIn('f"weekly:{user_id}:{week_start.date().isoformat()}"', body)
        self.assertIn('claim_field="last_weekly"', body)
        self.assertIn("await claim_wallet_reward(", body)
        self.assertIn("coins=weekly_amount", body)


if __name__ == "__main__":
    unittest.main()

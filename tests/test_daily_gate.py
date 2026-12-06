"""Pin the atomic /dailygift and /weekly claim gate: payouts only after the
window is claimed, magnet consumed after the claim, and the gate itself is
insert/match-safe."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "balance.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    ends = [p for p in (src.find("\n@", start), src.find("\nasync def ", start)) if p != -1]
    end = min(ends) if ends else len(src)
    return src[start:end]


class DailyGiftTests(unittest.TestCase):
    def setUp(self):
        self.src = SRC.read_text(encoding="utf-8")

    def test_gate_claims_before_payout(self):
        body = _fn(self.src, "daily_gift")
        gate = body.index("_claim_gate(user_id, \"last_daily\"")
        inc = body.index("\"$inc\": {\"balance\": daily_amount}")
        self.assertLess(gate, inc)

    def test_magnet_consumed_only_after_claim(self):
        body = _fn(self.src, "daily_gift")
        gate = body.index("_claim_gate(user_id, \"last_daily\"")
        magnet = body.index("consume_item(user_id, \"magnet\"")
        self.assertLess(gate, magnet)

    def test_gate_uses_atomic_conditional_update(self):
        body = _fn(self.src, "_claim_gate")
        self.assertIn("update_one", body)
        self.assertIn("$lt", body)
        self.assertIn("upsert=True", body)
        # Losing the insert race must not pay.
        self.assertIn("upserted_id is not None", body)

    def test_final_update_pins_the_gate_write(self):
        body = _fn(self.src, "daily_gift")
        self.assertIn('{"id": user_id, "last_daily": now}', body)

    def test_weekly_uses_the_same_gate(self):
        body = _fn(self.src, "weekly_gift")
        gate = body.index("_claim_gate(user_id, \"last_weekly\"")
        inc = body.index("\"$inc\": {\"balance\": weekly_amount}")
        self.assertLess(gate, inc)


if __name__ == "__main__":
    unittest.main()

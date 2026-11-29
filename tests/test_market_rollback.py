"""Pin /bomb and /steal failure paths: the attacker is never left debited for
nothing — bombs are refunded, characters return to the victim, steals are
re-credited to the target."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKET_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "market.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    ends = [p for p in (src.find("\n@", start),) if p != -1]
    end = min(ends) if ends else len(src)
    return src[start:end]


class BombRollbackTests(unittest.TestCase):
    def setUp(self):
        self.src = MARKET_SRC.read_text(encoding="utf-8")

    def test_bomb_target_debit_failure_refunds_bomb(self):
        body = _fn(self.src, "bomb_command")
        self.assertIn("add_item_unlocked(user_id, \"bomb\")", body)
        self.assertIn("nothing was stolen", body)

    def test_bomb_credit_failure_returns_character_to_target(self):
        body = _fn(self.src, "bomb_command")
        # Rollback pushes the stolen character back onto the target...
        self.assertIn('{"id": int(target_id)},\n                    {"$push": {"characters": stolen}}', body)
        # ...and refunds the bomb.
        self.assertGreaterEqual(body.count("add_item_unlocked(user_id, \"bomb\")"), 2)

    def test_bomb_rollback_failure_is_logged_critically(self):
        body = _fn(self.src, "bomb_command")
        self.assertIn("Bomb rollback FAILED", body)


class StealRollbackTests(unittest.TestCase):
    def setUp(self):
        self.src = MARKET_SRC.read_text(encoding="utf-8")

    def test_steal_credit_failure_refunds_target(self):
        body = _fn(self.src, "steal_command")
        # The target's debit is followed by a try whose handler re-credits it.
        credit = body.index('{"id": int(user_id)},\n                {"$inc": {"balance": stolen}}')
        handler = body.index("Steal rollback", credit)
        refund = body.index('{"id": int(target_id)},\n                    {"$inc": {"balance": stolen}}', handler)
        self.assertLess(credit, handler)
        self.assertLess(handler, refund)

    def test_steal_rollback_failure_is_logged_critically(self):
        body = _fn(self.src, "steal_command")
        self.assertIn("Steal rollback FAILED", body)


if __name__ == "__main__":
    unittest.main()

"""Behavioral tests for the waifu-side owner alert helper.

pyrogram/aoiwaifu are stubbed in sys.modules and the module is exec'd in
isolation, so the cooldown/dedup logic runs for real. A separate section of
source anchors pins the wiring of the alert into the money paths.
"""
import asyncio
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALERT_SRC = ROOT / "waifu" / "aoiwaifu" / "unit" / "owner_alert.py"
BALANCE_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "balance.py").read_text(encoding="utf-8")
MARKET_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "market.py").read_text(encoding="utf-8")
GIFT_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "gift.py").read_text(encoding="utf-8")
AUCTION_SRC = (ROOT / "waifu" / "aoiwaifu" / "modules" / "auction.py").read_text(encoding="utf-8")


def _load_module(owner_id=123, send_fail=False):
    calls = []

    async def fake_send_panel(client, chat_id, text, **kwargs):
        if send_fail:
            raise RuntimeError("telegram down")
        calls.append((chat_id, text))
        return object()

    pyrogram = types.ModuleType("pyrogram")
    enums = types.ModuleType("pyrogram.enums")

    class _ParseMode:
        HTML = "HTML"

    enums.ParseMode = _ParseMode
    pyrogram.enums = enums

    rich_ui = types.ModuleType("aoiwaifu.unit.rich_ui")
    rich_ui.premium_text = lambda s: s
    rich_ui.rich_card = lambda title, body, icon=None: f"<h4>{icon or ''} {title}</h4>\n{body}"
    rich_ui.rich_quote = lambda s: f"<blockquote>{s}</blockquote>"
    rich_ui.send_panel = fake_send_panel

    aoiwaifu = types.ModuleType("aoiwaifu")
    aoiwaifu.OWNER_ID = owner_id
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
    saved = {}
    for name, module in modules.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = module
    try:
        code = ALERT_SRC.read_text(encoding="utf-8")
        module = types.ModuleType("owner_alert_under_test")
        exec(compile(code, str(ALERT_SRC), "exec"), module.__dict__)
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
    return module, calls


class OwnerAlertBehaviorTests(unittest.TestCase):
    def test_unconfigured_owner_disables_alerts(self):
        module, calls = _load_module(owner_id=0)
        sent = asyncio.run(module.notify_owner_alert("k", "Title", "detail"))
        self.assertFalse(sent)
        self.assertEqual(calls, [])

    def test_first_alert_reaches_the_owner(self):
        module, calls = _load_module(owner_id=123)
        sent = asyncio.run(module.notify_owner_alert("k", "Rollback FAILED", "sender=1"))
        self.assertTrue(sent)
        self.assertEqual(len(calls), 1)
        chat_id, text = calls[0]
        self.assertEqual(chat_id, 123)
        self.assertIn("Rollback FAILED", text)
        self.assertIn("sender=1", text)

    def test_same_key_is_cooldown_deduped(self):
        module, calls = _load_module(owner_id=123)
        first = asyncio.run(module.notify_owner_alert("pay-rollback-failed", "a"))
        second = asyncio.run(module.notify_owner_alert("pay-rollback-failed", "a"))
        other = asyncio.run(module.notify_owner_alert("gift-rollback-failed", "b"))
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertTrue(other)
        self.assertEqual(len(calls), 2)

    def test_send_failure_returns_false_and_never_raises(self):
        module, calls = _load_module(owner_id=123, send_fail=True)
        sent = asyncio.run(module.notify_owner_alert("k", "boom"))
        self.assertFalse(sent)
        self.assertEqual(calls, [])


class OwnerAlertWiringTests(unittest.TestCase):
    def test_pay_uses_durable_transfer_and_avoids_unsafe_duplicate_retry(self):
        self.assertIn("_store_economy.create_wallet_transfer", BALANCE_SRC)
        self.assertIn("Payment %s remains pending", BALANCE_SRC)
        self.assertIn("do not submit it again", BALANCE_SRC)
        self.assertNotIn('"pay-rollback-failed"', BALANCE_SRC)

    def test_bomb_and_steal_rollback_failures_alert_owner(self):
        self.assertIn('"bomb-rollback-failed"', MARKET_SRC)
        self.assertIn('"steal-rollback-failed"', MARKET_SRC)

    def test_gift_rollback_failure_alerts_owner(self):
        self.assertIn('"gift-rollback-failed"', GIFT_SRC)

    def test_auction_settlement_failures_alert_owner(self):
        self.assertIn('"auction-deliver-failed"', AUCTION_SRC)
        self.assertIn('"auction-payout-failed"', AUCTION_SRC)
        self.assertIn('"auction-refund-enqueue-failed"', AUCTION_SRC)

    def test_refund_queue_alerts_once_at_five_attempts(self):
        self.assertIn("_alert_stuck_refund_if_due", AUCTION_SRC)
        self.assertIn('"refund-stuck:', AUCTION_SRC)
        # Both retry branches (clean retry and exception) must feed the counter.
        self.assertGreaterEqual(AUCTION_SRC.count("_alert_stuck_refund_if_due(item, refund_id)"), 2)
        self.assertIn("if attempts != 5:", AUCTION_SRC)

    def test_alerts_fire_after_the_failure_is_logged(self):
        # The alert belongs inside the failure branch, after the critical log.
        failed = MARKET_SRC.index("Steal rollback FAILED")
        alert = MARKET_SRC.index('"steal-rollback-failed"')
        self.assertLess(failed, alert)


if __name__ == "__main__":
    unittest.main()

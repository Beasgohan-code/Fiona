"""Unit tests for bounded, owner-scoped panel flow state."""

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE_FILE = ROOT / "waifu/aoiwaifu/unit/owner_panel_state.py"
_SPEC = importlib.util.spec_from_file_location("owner_panel_state_test", STATE_FILE)
_STATE_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _STATE_MODULE
_SPEC.loader.exec_module(_STATE_MODULE)
ExpiringOwnerFlows = _STATE_MODULE.ExpiringOwnerFlows
OwnerPanelConfirmations = _STATE_MODULE.OwnerPanelConfirmations


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class OwnerPanelConfirmationsTests(unittest.TestCase):
    def test_confirmation_is_action_and_owner_scoped_and_single_use(self):
        clock = _Clock()
        tokens = iter(("token-one", "token-two"))
        confirmations = OwnerPanelConfirmations(
            ttl_seconds=90,
            clock=clock,
            token_factory=lambda: next(tokens),
        )
        first = confirmations.issue(123, "restart_process")

        self.assertEqual(confirmations.consume(456, "restart_process", first.token), "missing")
        self.assertEqual(confirmations.consume(123, "backup_now", first.token), "stale")
        self.assertEqual(confirmations.consume(123, "restart_process", "wrong-token"), "stale")
        self.assertEqual(confirmations.consume(123, "restart_process", first.token), "accepted")
        self.assertEqual(confirmations.consume(123, "restart_process", first.token), "missing")

    def test_reissuing_invalidates_the_older_prompt_and_expiry_is_enforced(self):
        clock = _Clock()
        tokens = iter(("old-token", "new-token", "expires-token"))
        confirmations = OwnerPanelConfirmations(
            ttl_seconds=30,
            clock=clock,
            token_factory=lambda: next(tokens),
        )
        old = confirmations.issue(123, "backup_now")
        current = confirmations.issue(123, "backup_now")

        self.assertEqual(confirmations.consume(123, "backup_now", old.token), "stale")
        self.assertEqual(confirmations.consume(123, "backup_now", current.token), "accepted")

        expiring = confirmations.issue(123, "restart_process")
        clock.advance(30)
        self.assertEqual(confirmations.consume(123, "restart_process", expiring.token), "expired")


class ExpiringOwnerFlowsTests(unittest.TestCase):
    def test_flow_state_has_a_sliding_idle_timeout_and_is_owner_scoped(self):
        clock = _Clock()
        flows = ExpiringOwnerFlows(ttl_seconds=600, clock=clock)
        flows.set(123, {"action": "adjust_coins", "stage": "target"})
        flows.set(456, {"action": "inspect", "stage": "target"})

        clock.advance(599)
        state = flows.get(123)
        self.assertEqual(state["action"], "adjust_coins")
        state["stage"] = "amount"
        self.assertEqual(flows.get(456)["action"], "inspect")
        clock.advance(599)
        self.assertEqual(flows.get(123)["stage"], "amount")
        self.assertEqual(flows.get(456)["action"], "inspect")

        clock.advance(601)
        self.assertIsNone(flows.get(123))
        self.assertIsNone(flows.get(123))

    def test_pop_and_clear_remove_pending_flows(self):
        flows = ExpiringOwnerFlows(clock=_Clock())
        flows.set(123, {"action": "grant"})
        self.assertEqual(flows.pop(123)["action"], "grant")
        self.assertIsNone(flows.get(123))
        flows.set(456, {"action": "revoke"})
        flows.clear()
        self.assertIsNone(flows.get(456))


if __name__ == "__main__":
    unittest.main()

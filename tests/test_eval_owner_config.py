"""The standalone eval command must follow deployment OWNER_ID, never literals."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL_SOURCE = (ROOT / "waifu/aoiwaifu/admin/eval.py").read_text(encoding="utf-8")


class EvalOwnerConfigTests(unittest.TestCase):
    def test_eval_is_fail_closed_and_bound_to_configured_owner(self):
        self.assertIn("from aoiwaifu import OWNER_ID, ZYRO as app", EVAL_SOURCE)
        self.assertIn("EVAL = [int(OWNER_ID)] if int(OWNER_ID or 0) > 0 else []", EVAL_SOURCE)
        self.assertIn("filters.user(EVAL)", EVAL_SOURCE)
        self.assertIsNone(re.search(r"OWNER_ID\s*=\s*\[\s*\d+", EVAL_SOURCE))

    def test_merged_runtime_keeps_arbitrary_code_execution_disabled(self):
        merged = (ROOT / "merged.py").read_text(encoding="utf-8")
        self.assertIn('"aoiwaifu.admin.eval"', merged)
        self.assertIn("DISABLED_WAIFU_MODULES", merged)


if __name__ == "__main__":
    unittest.main()

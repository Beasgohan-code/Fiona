"""Verify the merged runtime records host shutdown signals for diagnostics."""

import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ShutdownSignalTests(unittest.TestCase):
    def test_runtime_logs_cleanup_completion_or_failed_steps(self):
        source = (ROOT / "fiona_shared" / "runtime.py").read_text(encoding="utf-8")
        self.assertIn("shutdown_failures.append(name)", source)
        self.assertIn("Shutdown cleanup completed (trigger=%s, duration=%.1fs).", source)
        self.assertIn("Shutdown cleanup finished with %d failed step(s)", source)
        self.assertIn("shutdown_health = health_snapshot()", source)
        self.assertIn("Shutdown signal context: trigger=%s, health=%s", source)
        self.assertIn("<b>Self-ping:</b> {ping_status}", source)

    def test_sigterm_is_reported_and_handled_gracefully(self):
        script = r'''
import asyncio
import logging
import os
import signal
from fiona_shared.runtime import _wait_for_shutdown_signal

async def main():
    waiter = asyncio.create_task(_wait_for_shutdown_signal(logging.getLogger("signal-test")))
    await asyncio.sleep(0.05)
    os.kill(os.getpid(), signal.SIGTERM)
    print(await asyncio.wait_for(waiter, timeout=2))

asyncio.run(main())
'''
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SIGTERM", result.stdout)


if __name__ == "__main__":
    unittest.main()

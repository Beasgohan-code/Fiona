"""Pin the cbgram errors compatibility install (py-tgcalls import path).

cbgram 3.x dropped the legacy GROUPCALL_* RPC error classes that py-tgcalls
imports at module import time; without the shim the bot dies at startup with
ImportError. AoiMusic/__init__ must install the shim before anything can
import AoiMusic.core.call.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUSIC = ROOT / "music" / "AoiMusic"


class GroupcallErrorCompatTests(unittest.TestCase):
    def test_shim_registers_every_groupcall_class_pytgcalls_needs(self):
        src = (MUSIC / "errors_compat.py").read_text(encoding="utf-8")
        for name in (
            "GroupcallForbidden",
            "GroupcallInvalid",
            "GroupcallForbidden403",
            "GroupcallAlreadyDiscarded",
            "GroupcallJoinMissing",
            "GroupcallNotModified",
            "GroupcallAlreadyStarted",
            "GroupcallChangeForbidden",
        ):
            self.assertIn(f'"{name}"', src)
        for rpc_id in (
            "GROUPCALL_FORBIDDEN",
            "GROUPCALL_INVALID",
            "GROUPCALL_ALREADY_DISCARDED",
            "GROUPCALL_JOIN_MISSING",
            "GROUPCALL_NOT_MODIFIED",
            "GROUPCALL_ALREADY_STARTED",
            "GROUPCALL_CHANGE_FORBIDDEN",
        ):
            self.assertIn(rpc_id, src)
        # RPC-table registration keeps raise_it() mapping to the shim classes.
        self.assertIn("exceptions", src)
        self.assertIn("install_groupcall_errors()", src)

    def test_aoi_init_installs_shim_before_the_call_stack(self):
        src = (MUSIC / "__init__.py").read_text(encoding="utf-8")
        shim = src.index("errors_compat")
        core_bot = src.index("AoiMusic.core.bot")
        self.assertLess(shim, core_bot,
                        "shim must install before core.bot/call import py-tgcalls")
        self.assertIn("from . import errors_compat", src)


if __name__ == "__main__":
    unittest.main()

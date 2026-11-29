"""The 'assistant is not in the call' failure mode must never crash a handler.

Production report: tapping the rich player's ⏯ button raised
pvtgcalls NotInCallError (ntgcalls ConnectionNotFound underneath) straight
into the global error handler. These tests pin the guard contract:
- the exception-chain detector works, and
- every stream-control call site (callback panel + /pause, /resume, /mute,
  /unmute) catches StreamNotInCall, and
- the user-facing string call_11 exists in all twenty-five locales.
"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "music" / "AoiMusic" / "utils" / "stream" / "call_guard.py"

import importlib.util

_spec = importlib.util.spec_from_file_location("fiona_call_guard_test", GUARD)
_guard = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(_guard)
is_not_in_call_error = _guard.is_not_in_call_error
StreamNotInCall = _guard.StreamNotInCall


def _make(name, *, context=None, cause=None):
    cls = type(name, (Exception,), {})
    err = cls(name)
    if context is not None:
        err.__context__ = context
    if cause is not None:
        err.__cause__ = cause
    return err


class NotInCallDetectorTests(unittest.TestCase):
    def test_detects_notcall_and_connection_not_found(self):
        self.assertTrue(is_not_in_call_error(_make("NotInCallError")))
        self.assertTrue(is_not_in_call_error(_make("ConnectionNotFound")))

    def test_walks_context_chain_as_pytgcalls_does(self):
        connection = _make("ConnectionNotFound")
        wrapped = _make("NotInCallError", context=connection)
        self.assertTrue(is_not_in_call_error(wrapped))

    def test_walks_cause_chain(self):
        connection = _make("ConnectionNotFound")
        wrapped = _make("SomeWrapperError", cause=connection)
        self.assertTrue(is_not_in_call_error(wrapped))

    def test_unrelated_errors_are_not_not_in_call(self):
        self.assertFalse(is_not_in_call_error(ValueError("x")))
        self.assertFalse(is_not_in_call_error(RuntimeError("x")))
        self.assertFalse(is_not_in_call_error(None))

    def test_stream_not_in_call_is_runtime_error(self):
        self.assertTrue(issubclass(StreamNotInCall, RuntimeError))

    def test_chain_walk_terminates_on_cycles(self):
        a = _make("A")
        b = _make("B", context=a)
        a.__context__ = b
        self.assertFalse(is_not_in_call_error(a))


class CallGuardWiringTests(unittest.TestCase):
    def test_call_py_routes_the_four_stream_ops_through_the_guard(self):
        src = (ROOT / "music" / "AoiMusic" / "core" / "call.py").read_text(encoding="utf-8")
        for method in ("pause_stream", "resume_stream", "mute_stream", "unmute_stream"):
            pattern = re.compile(rf"def {method}\(self.*?\n        .*?_stream_op_in_call", re.S)
            self.assertRegex(src, pattern, msg=f"{method} does not go through _stream_op_in_call")
        self.assertIn("is_not_in_call_error", src)
        self.assertIn("_clear_(chat_id)", src)
        self.assertIn("raise StreamNotInCall", src)

    def test_callback_panel_catches_stream_not_in_call_everywhere(self):
        src = (ROOT / "music" / "AoiMusic" / "plugins" / "admins" / "callback.py").read_text(encoding="utf-8")
        for call in ("pause_stream", "resume_stream", "mute_stream", "unmute_stream"):
            # find each AoiCall.<call>( occurrence and ensure it is inside a try
            for match in re.finditer(rf"AoiCall\.{call}\(chat_id\)", src):
                tail = src[: match.start()].rstrip()
                if tail.endswith("await"):
                    tail = tail[: -len("await")].rstrip()
                self.assertTrue(
                    tail.endswith("try:"),
                    f"AoiCall.{call} at offset {match.start()} is not inside a try block",
                )
        self.assertGreaterEqual(src.count("except StreamNotInCall:"), 6)

    def test_command_plugins_catch_stream_not_in_call(self):
        for rel in (
            "music/AoiMusic/plugins/admins/pause.py",
            "music/AoiMusic/plugins/admins/resume.py",
            "music/AoiMusic/plugins/admins/vcmute.py",
        ):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("except StreamNotInCall", src, rel)

    def test_all_locales_define_call_11(self):
        langs = ["en", "hi", "tr", "my", "ar", "as", "ckb", "fr", "de", "it", "es", "pt", "ru", "vi", "id", "ml", "ta", "te", "bn", "pa", "uk", "pl", "sw", "tl", "ms"]
        pattern = re.compile(r"^call_11\s*:", re.M)
        for lang in langs:
            text = (ROOT / "music" / "strings" / "langs" / f"{lang}.yml").read_text(encoding="utf-8")
            self.assertIsNotNone(pattern.search(text), f"call_11 missing in {lang}.yml")

    def test_stream_not_in_call_never_reaches_the_error_reporter(self):
        src = (ROOT / "waifu" / "aoiwaifu" / "modules" / "error_handler.py").read_text(encoding="utf-8")
        self.assertIn('type(error).__name__ == "StreamNotInCall"', src)


if __name__ == "__main__":
    unittest.main()

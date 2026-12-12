"""Shared output capture for the bot's trusted, process-wide eval handlers.

Both feature packages run in one Python process. Keep one lock here so their
process-global stdout/stderr redirections cannot interleave with each other.
"""

import asyncio
import sys
import traceback
from io import StringIO
from typing import Awaitable, Callable


EVAL_OUTPUT_LIMIT_CHARS = 64 * 1024
_EVAL_CAPTURE_LOCK = asyncio.Lock()


class _BoundedStringIO(StringIO):
    """Capture a bounded amount of output from accidental print loops."""

    def __init__(self, limit: int = EVAL_OUTPUT_LIMIT_CHARS):
        super().__init__()
        self.limit = max(0, int(limit))
        self._written = 0
        self.truncated = False

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            raise TypeError("write() argument must be str")
        remaining = max(0, self.limit - self._written)
        accepted = text[:remaining]
        if accepted:
            super().write(accepted)
            self._written += len(accepted)
        if len(accepted) < len(text):
            self.truncated = True
        return len(text)

    def getvalue(self) -> str:
        value = super().getvalue()
        if self.truncated:
            value += f"\n[eval output truncated after {self.limit} characters]"
        return value


async def capture_eval_output(
    execute: Callable[[str, object, object], Awaitable[object]],
    code: str,
    client: object,
    message: object,
) -> tuple[str, str, str | None]:
    """Run one trusted eval with bounded capture and guaranteed stream restore.

    The lock is shared by music and waifu handlers because ``sys.stdout`` and
    ``sys.stderr`` are process-wide. Cancellation is allowed to propagate after
    the original streams have been restored.
    """
    async with _EVAL_CAPTURE_LOCK:
        old_stdout, old_stderr = sys.stdout, sys.stderr
        redirected_output = _BoundedStringIO()
        redirected_error = _BoundedStringIO()
        sys.stdout, sys.stderr = redirected_output, redirected_error
        exc = None
        stdout = stderr = ""
        try:
            try:
                await execute(code, client, message)
            except Exception:
                error_output = _BoundedStringIO()
                error_output.write(traceback.format_exc())
                exc = error_output.getvalue()
        finally:
            try:
                try:
                    stdout = redirected_output.getvalue()
                except Exception:
                    stdout = "[stdout capture unavailable]"
                try:
                    stderr = redirected_error.getvalue()
                except Exception:
                    stderr = "[stderr capture unavailable]"
            finally:
                sys.stdout, sys.stderr = old_stdout, old_stderr
        return stdout, stderr, exc

"""Global error safety net: a handler exception must never read as silence.

Incident class (2026-12): a handler raised (Mongo hiccup, bug); pyrogram only
logs "Unexpected exception raised in ..." — the user sees nothing and reports
"the bot is dead". Nyxa registers one catch-all ErrorHandler on the shared
client (music + collection handlers both route through it). It logs the full
traceback and best-effort delivers one apology line to the chat the update
came from.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

try:
    from pyrogram.raw.types import PeerChannel, PeerChat, PeerUser
    from pyrogram.utils import get_peer_id

    HAVE_PYROGRAM = True
except Exception:  # unit-test job installs nothing — skip extraction pins there
    HAVE_PYROGRAM = False

from fiona_shared import runtime as merged


@unittest.skipUnless(HAVE_PYROGRAM, "pyrogram not installed in this environment")
class ChatIdExtractionTest(unittest.TestCase):
    def test_message_peer_user(self):
        update = SimpleNamespace(message=SimpleNamespace(peer_id=PeerUser(user_id=42)))
        self.assertEqual(merged._chat_id_from_raw_update(update), 42)

    def test_message_peer_chat(self):
        update = SimpleNamespace(message=SimpleNamespace(peer_id=PeerChat(chat_id=55)))
        self.assertEqual(merged._chat_id_from_raw_update(update), get_peer_id(PeerChat(chat_id=55)))

    def test_message_peer_channel(self):
        update = SimpleNamespace(
            channel_post=SimpleNamespace(peer_id=PeerChannel(channel_id=777))
        )
        self.assertEqual(
            merged._chat_id_from_raw_update(update), get_peer_id(PeerChannel(channel_id=777))
        )

    def test_callback_peer_preferred_over_user_id(self):
        update = SimpleNamespace(peer=PeerChat(chat_id=12), user_id=99)
        self.assertEqual(merged._chat_id_from_raw_update(update), -12)

    def test_short_dm_user_id(self):
        self.assertEqual(merged._chat_id_from_raw_update(SimpleNamespace(user_id=321)), 321)

    def test_raw_chat_id_gets_sign(self):
        self.assertEqual(merged._chat_id_from_raw_update(SimpleNamespace(chat_id=999)), -999)

    def test_empty_update_returns_none(self):
        self.assertIsNone(merged._chat_id_from_raw_update(SimpleNamespace()))

    def test_garbage_update_returns_none(self):
        self.assertIsNone(merged._chat_id_from_raw_update(object()))


class _FakeApp:
    def __init__(self):
        self.registered = []

    def on_error(self, group=0):
        def decorator(func):
            self.registered.append((group, func))
            return func

        return decorator


class _FakeClient:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    async def send_message(self, chat_id, text):
        if self.fail:
            raise RuntimeError("peer unresolvable")
        self.sent.append((chat_id, text))


class GlobalErrorSafetyTest(unittest.IsolatedAsyncioTestCase):
    def _register(self):
        app = _FakeApp()
        merged._install_global_error_safety(app)
        self.assertEqual(len(app.registered), 1)
        return app.registered[0][1]

    async def test_unhandled_exception_logs_and_apologizes(self):
        callback = self._register()
        client = _FakeClient()
        update = SimpleNamespace(user_id=42)
        # Patch extraction so the delivery path is testable without pyrogram.
        with mock.patch.object(merged, "_chat_id_from_raw_update", return_value=42):
            await callback(client, ValueError("boom"), None, update, {}, {})
        self.assertEqual(client.sent, [(42, merged._ERROR_SAFETY_REPLY)])

    async def test_error_apologies_are_throttled_per_chat_but_logs_remain(self):
        callback = self._register()
        client = _FakeClient()
        with mock.patch.object(merged, "_chat_id_from_raw_update", side_effect=[1, 1, 2, 1]), \
                mock.patch.object(merged, "_error_clock", side_effect=[100, 101, 102, 111]), \
                self.assertLogs("Nyxa.ErrorSafety", level="ERROR") as logs:
            for _ in range(4):
                await callback(client, ValueError("boom"), None, object(), {}, {})
        self.assertEqual([chat for chat, _ in client.sent], [1, 2, 1])
        self.assertEqual(len(logs.records), 4)

    async def test_failed_delivery_does_not_block_retry(self):
        callback = self._register()
        client = _FakeClient(fail=True)
        with mock.patch.object(merged, "_chat_id_from_raw_update", return_value=1):
            await callback(client, ValueError("boom"), None, object(), {}, {})
            client.fail = False
            await callback(client, ValueError("boom"), None, object(), {}, {})
        self.assertEqual(len(client.sent), 1)

    async def test_stalled_error_reply_times_out_and_allows_retry(self):
        callback = self._register()
        client = _FakeClient()

        async def stalled(*args):
            await asyncio.Event().wait()

        with mock.patch.object(merged, "_chat_id_from_raw_update", return_value=1), \
                mock.patch.object(merged, "_ERROR_REPLY_TIMEOUT", 0.01):
            with mock.patch.object(client, "send_message", side_effect=stalled):
                await callback(client, ValueError("boom"), None, object(), {}, {})
            await callback(client, ValueError("boom"), None, object(), {}, {})
        self.assertEqual(len(client.sent), 1)

    async def test_undeliverable_apology_never_raises(self):
        callback = self._register()
        client = _FakeClient(fail=True)
        update = SimpleNamespace(user_id=42)
        # Must swallow the delivery failure — the dispatcher is mid-error-handling.
        with mock.patch.object(merged, "_chat_id_from_raw_update", return_value=42):
            await callback(client, ValueError("boom"), None, update, {}, {})

    async def test_unmappable_update_only_logs(self):
        callback = self._register()
        client = _FakeClient()
        await callback(client, ValueError("boom"), None, SimpleNamespace(), {}, {})
        self.assertEqual(client.sent, [])

    def test_merged_registers_safety_net(self):
        from pathlib import Path

        src = Path(merged.__file__).read_text(encoding="utf-8")
        self.assertIn("_install_global_error_safety(app)", src)
        self.assertIn("@app.on_error", src)
        self.assertIn("_prepare_runtime_paths()", src)


if __name__ == "__main__":
    unittest.main()

"""Tests for restart-safe scheduled group-message deletion."""
from __future__ import annotations

import asyncio
import importlib.util
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEDULER = ROOT / "music/AoiMusic/utils/deferred_deletions.py"


def _load_scheduler():
    spec = importlib.util.spec_from_file_location("deferred_deletions_test", SCHEDULER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Store:
    def __init__(self):
        self.rows = {}
        self.removed = []

    async def add(self, chat_id, message_id, delete_at):
        key = (int(chat_id), int(message_id))
        deadline = float(delete_at)
        current = self.rows.get(key)
        if current is None or deadline < current["delete_at"]:
            self.rows[key] = {
                "chat_id": int(chat_id),
                "message_id": int(message_id),
                "delete_at": deadline,
            }
        return self.rows[key]["delete_at"]

    async def remove(self, chat_id, message_id, expected_delete_at=None):
        key = (int(chat_id), int(message_id))
        current = self.rows.get(key)
        if current and (
            expected_delete_at is None
            or current["delete_at"] == float(expected_delete_at)
        ):
            self.rows.pop(key, None)
            self.removed.append(key)

    async def list(self):
        return list(self.rows.values())


class _Client:
    def __init__(self):
        self.deleted = []

    async def delete_messages(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


class DeferredDeletionIntegrationTests(unittest.TestCase):
    def test_scheduler_is_wired_to_media_edits_and_boot_recovery(self):
        purge = (ROOT / "music/AoiMusic/plugins/manage/purge.py").read_text(encoding="utf-8")
        security = (ROOT / "music/AoiMusic/plugins/manage/security.py").read_text(encoding="utf-8")
        startup = (ROOT / "music/AoiMusic/__main__.py").read_text(encoding="utf-8")
        commands = (ROOT / "unified_commands.py").read_text(encoding="utf-8")

        self.assertIn("schedule_message_deletion", purge)
        self.assertIn("is_approved(chat_id, message.from_user.id)", purge)
        self.assertIn("schedule_message_deletion", security)
        self.assertIn('"antieditdelay"', security)
        self.assertIn("restore_pending_deletions(app)", startup)
        self.assertIn("('editdelay',", commands)


class DeferredDeletionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.scheduler = _load_scheduler()

    def setUp(self):
        self.scheduler._PENDING_TASKS.clear()
        self.store = _Store()
        self.client = _Client()
        self.kwargs = {
            "add_record": self.store.add,
            "remove_record": self.store.remove,
            "task_factory": asyncio.create_task,
        }
        self.restore_kwargs = {
            **self.kwargs,
            "list_records": self.store.list,
        }

    async def asyncTearDown(self):
        tasks = [task for _, task in self.scheduler._PENDING_TASKS.values()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.scheduler._PENDING_TASKS.clear()

    async def test_scheduled_deletion_persists_then_cleans_up(self):
        created = await self.scheduler.schedule_message_deletion(
            self.client, -1001, 10, 0, **self.kwargs
        )
        self.assertTrue(created)
        task = self.scheduler._PENDING_TASKS[(-1001, 10)][1]
        await asyncio.wait_for(task, timeout=1)
        self.assertEqual(self.client.deleted, [(-1001, 10)])
        self.assertNotIn((-1001, 10), self.store.rows)
        self.assertEqual(self.store.removed, [(-1001, 10)])

    async def test_duplicate_schedule_keeps_earliest_deadline(self):
        first = await self.scheduler.schedule_message_deletion(
            self.client, -1002, 11, 0.03, **self.kwargs
        )
        later = await self.scheduler.schedule_message_deletion(
            self.client, -1002, 11, 10, **self.kwargs
        )
        self.assertTrue(first)
        self.assertFalse(later)
        await asyncio.sleep(0.08)
        self.assertEqual(self.client.deleted, [(-1002, 11)])

    async def test_concurrent_schedule_preserves_the_earliest_deadline(self):
        async def out_of_order_add(chat_id, message_id, delete_at):
            remaining = delete_at - time.time()
            await asyncio.sleep(0.03 if remaining > 0.05 else 0.001)
            return await self.store.add(chat_id, message_id, delete_at)

        kwargs = {**self.kwargs, "add_record": out_of_order_add}
        await asyncio.gather(
            self.scheduler.schedule_message_deletion(
                self.client, -1005, 15, 0.06, **kwargs
            ),
            self.scheduler.schedule_message_deletion(
                self.client, -1005, 15, 0.03, **kwargs
            ),
        )
        await asyncio.sleep(0.07)
        self.assertEqual(self.client.deleted, [(-1005, 15)])
        self.assertNotIn((-1005, 15), self.store.rows)

    async def test_restore_and_schedule_are_serialized_per_message(self):
        key = (-1006, 16)
        await self.store.add(*key, time.time() + 0.08)
        persistence_started = asyncio.Event()
        release_persistence = asyncio.Event()

        async def blocked_add(chat_id, message_id, delete_at):
            persistence_started.set()
            await release_persistence.wait()
            return await self.store.add(chat_id, message_id, delete_at)

        schedule = asyncio.create_task(
            self.scheduler.schedule_message_deletion(
                self.client,
                *key,
                0.03,
                add_record=blocked_add,
                remove_record=self.store.remove,
                task_factory=asyncio.create_task,
            )
        )
        await asyncio.wait_for(persistence_started.wait(), timeout=1)
        restore = asyncio.create_task(
            self.scheduler.restore_pending_deletions(
                self.client, **self.restore_kwargs
            )
        )
        await asyncio.sleep(0)
        release_persistence.set()

        created, restored = await asyncio.gather(schedule, restore)
        self.assertTrue(created)
        self.assertEqual(restored, 0)
        self.assertEqual(self.scheduler.pending_deletion_count(), 1)
        await asyncio.sleep(0.07)
        self.assertEqual(self.client.deleted, [key])
        self.assertNotIn(key, self.store.rows)

    async def test_failed_delete_retries_then_cleans_up(self):
        class FlakyClient:
            def __init__(self):
                self.attempts = 0

            async def delete_messages(self, chat_id, message_id):
                self.attempts += 1
                if self.attempts < 3:
                    raise RuntimeError("temporary Telegram outage")

        key = (-1007, 17)
        deadline = time.time()
        await self.store.add(*key, deadline)
        client = FlakyClient()
        await self.scheduler._delete_at(
            client,
            *key,
            deadline,
            self.store.remove,
            retry_delays=(0, 0),
        )
        self.assertEqual(client.attempts, 3)
        self.assertNotIn(key, self.store.rows)

    async def test_already_missing_message_cleans_up_without_retries(self):
        class MessageIdInvalid(RuntimeError):
            pass

        class GoneClient:
            def __init__(self):
                self.attempts = 0

            async def delete_messages(self, chat_id, message_id):
                self.attempts += 1
                raise MessageIdInvalid("message id is invalid")

        key = (-1010, 20)
        deadline = time.time()
        await self.store.add(*key, deadline)
        client = GoneClient()
        await self.scheduler._delete_at(
            client,
            *key,
            deadline,
            self.store.remove,
            retry_delays=(0, 0),
        )
        self.assertEqual(client.attempts, 1)
        self.assertNotIn(key, self.store.rows)

    async def test_exhausted_delete_keeps_durable_row(self):
        class BrokenClient:
            def __init__(self):
                self.attempts = 0

            async def delete_messages(self, chat_id, message_id):
                self.attempts += 1
                raise RuntimeError("temporary Telegram outage")

        key = (-1008, 18)
        deadline = time.time()
        await self.store.add(*key, deadline)
        client = BrokenClient()
        await self.scheduler._delete_at(
            client,
            *key,
            deadline,
            self.store.remove,
            retry_delays=(0, 0),
        )
        self.assertEqual(client.attempts, 3)
        self.assertEqual(self.store.rows[key]["delete_at"], deadline)

    async def test_old_task_cannot_remove_a_newer_persisted_row(self):
        key = (-1009, 19)
        await self.store.add(*key, 100.0)
        await self.store.add(*key, 90.0)
        await self.scheduler._delete_at(
            self.client,
            *key,
            100.0,
            self.store.remove,
            retry_delays=(),
        )
        self.assertEqual(self.store.rows[key]["delete_at"], 90.0)

    async def test_restart_restore_resumes_live_rows_and_discards_48h_expired_rows(self):
        now = time.time()
        await self.store.add(-1003, 12, now + 0.02)
        await self.store.add(-1003, 13, now - 49 * 60 * 60)
        restored = await self.scheduler.restore_pending_deletions(
            self.client, now=now, **self.restore_kwargs
        )
        self.assertEqual(restored, 1)
        self.assertNotIn((-1003, 13), self.store.rows)
        await asyncio.sleep(0.06)
        self.assertEqual(self.client.deleted, [(-1003, 12)])
        self.assertNotIn((-1003, 12), self.store.rows)

    async def test_cancelled_task_keeps_persisted_row_for_the_next_start(self):
        await self.scheduler.schedule_message_deletion(
            self.client, -1004, 14, 60, **self.kwargs
        )
        task = self.scheduler._PENDING_TASKS[(-1004, 14)][1]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)
        self.assertIn((-1004, 14), self.store.rows)
        self.assertEqual(self.client.deleted, [])


if __name__ == "__main__":
    unittest.main()

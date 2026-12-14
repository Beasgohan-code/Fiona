"""Premium status changes update active panels without manual refresh."""
import ast
import importlib.util
from functools import wraps
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

path = Path(__file__).resolve().parents[1] / "waifu/aoiwaifu/unit/premium_live.py"
spec = importlib.util.spec_from_file_location("premium_live_test", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class LivePremiumTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.state = AsyncMock(return_value=(None, None))
        self.render = AsyncMock(return_value=True)
        self.tracker = module.PremiumPanelTracker(self.state, self.render, interval=3600, ttl=60, limit=2)
        self.message = SimpleNamespace(id=12, chat=SimpleNamespace(id=-10))

    async def asyncTearDown(self):
        if self.tracker.task:
            self.tracker.task.cancel()
            try:
                await self.tracker.task
            except BaseException:
                pass

    async def test_grant_upgrade_and_expiry_update_without_manual_refresh(self):
        self.tracker.register(self.message, 7, "market", "en", (None, None))
        await self.tracker.refresh_once()
        self.render.assert_not_awaited()
        for state in (("tomorrow", "silver"), ("later", "diamond"), (None, None)):
            self.state.return_value = state
            await self.tracker.refresh_once()
            self.assertEqual(self.render.await_args.args[1], state)
        self.assertEqual(self.render.await_count, 3)

    async def test_failed_edit_is_retried_and_expired_panels_are_removed(self):
        self.tracker.register(self.message, 7, "inventory", "en", (None, None))
        self.state.return_value = ("tomorrow", "gold")
        self.render.return_value = False
        await self.tracker.refresh_once()
        self.assertEqual(self.tracker.panels[(-10, 12)]["state"], (None, None))
        self.render.return_value = True
        await self.tracker.refresh_once()
        self.assertEqual(self.render.await_count, 2)
        self.tracker.panels[(-10, 12)]["expires"] = 0
        await self.tracker.refresh_once()
        self.assertFalse(self.tracker.panels)

    async def test_bounded_and_missing_message_metadata(self):
        self.tracker.register(None, 1, "market", "en", (None, None))
        for message_id in (1, 2, 3):
            self.tracker.register(SimpleNamespace(id=message_id, chat=SimpleNamespace(id=1)), 7, "market", "en", (None, None))
        self.assertEqual(len(self.tracker.panels), 2)
        self.assertNotIn((1, 1), self.tracker.panels)


class PanelGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_tracked_panel_rejects_other_users(self):
        source = (path.parents[1] / "modules/market.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_guard_premium_panel")
        import asyncio
        entry = {"user_id": 7, "lock": asyncio.Lock()}
        namespace = {"wraps": wraps, "_premium_panels": SimpleNamespace(panels={(-10, 12): entry})}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "market_guard", "exec"), namespace)
        handler = AsyncMock()
        guarded = namespace["_guard_premium_panel"](handler)
        query = SimpleNamespace(message=SimpleNamespace(id=12, chat=SimpleNamespace(id=-10)),
                                from_user=SimpleNamespace(id=8), answer=AsyncMock())
        await guarded(None, query)
        handler.assert_not_awaited()
        self.assertTrue(query.answer.await_args.kwargs["show_alert"])
        query.from_user.id = 7
        await guarded(None, query)
        handler.assert_awaited_once()

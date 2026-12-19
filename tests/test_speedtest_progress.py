"""Pin thread-safe progress handoff from speedtest's worker to Pyrogram."""
from __future__ import annotations

import ast
import asyncio
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEEDTEST = ROOT / "music/AoiMusic/plugins/tools/speedtest.py"


def _load_testspeed(namespace):
    tree = ast.parse(SPEEDTEST.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "testspeed"
    )
    function.decorator_list = []
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(SPEEDTEST), "exec"), namespace)
    return namespace["testspeed"]


class SpeedtestProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_progress_is_scheduled_back_on_the_event_loop_thread(self):
        main_thread = threading.get_ident()
        progress_threads = []
        edits = []
        spawned = []
        tasks = set()

        async def safe_edit(_message, text):
            edits.append((text, threading.get_ident()))

        def run_test(progress):
            progress_threads.append(threading.get_ident())
            progress("progress from worker")
            return {"download": 1, "upload": 1}

        def spawn(coro, *, name=None):
            task = asyncio.create_task(coro, name=name)
            tasks.add(task)
            spawned.append(task)
            task.add_done_callback(tasks.discard)
            return task

        testspeed = _load_testspeed(
            {
                "asyncio": asyncio,
                "ST_RUN_DEADLINE": 2,
                "_safe_edit": safe_edit,
                "_run_test": run_test,
                "spawn": spawn,
            }
        )
        loop = asyncio.get_running_loop()
        loop.set_debug(True)
        try:
            result = await testspeed(object())
            await asyncio.sleep(0)
            if spawned:
                await asyncio.gather(*spawned)
        finally:
            loop.set_debug(False)

        self.assertEqual(result, {"download": 1, "upload": 1})
        self.assertNotEqual(progress_threads[0], main_thread)
        progress_edits = [entry for entry in edits if entry[0] == "progress from worker"]
        self.assertEqual(len(progress_edits), 1)
        self.assertEqual(progress_edits[0][1], main_thread)


if __name__ == "__main__":
    unittest.main()

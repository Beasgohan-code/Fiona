"""Security regression tests for commands influenced by configuration or URLs."""
import ast
import asyncio
import base64
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
HEROKU = ROOT / "music/AoiMusic/plugins/sudo/heroku.py"
YOUTUBE = ROOT / "music/AoiMusic/platforms/Youtube.py"
THUMBNAILS = ROOT / "music/AoiMusic/utils/thumbnails.py"
DEV = ROOT / "music/AoiMusic/plugins/sudo/dev.py"
PLUGINS = ROOT / "music/AoiMusic/plugins/__init__.py"
OWNER = ROOT / "waifu/aoiwaifu/modules/owner.py"
WAIFU_EVAL = ROOT / "waifu/aoiwaifu/admin/eval.py"


def load_function(path, name, namespace):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )
    function.decorator_list = []
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


def load_waifu_shell_helpers(timeout=120, output_limit=64 * 1024):
    helper_names = {
        "_read_admin_shell_output",
        "_kill_admin_shell_process_tree",
        "_stop_admin_shell_process",
        "_finished_admin_shell_output",
        "_run_admin_shell_command",
    }
    tree = ast.parse(WAIFU_EVAL.read_text(encoding="utf-8"))
    functions = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in helper_names
    ]
    namespace = {
        "asyncio": asyncio,
        "os": os,
        "shlex": shlex,
        "signal": signal,
    }
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(WAIFU_EVAL), "exec"), namespace)
    namespace["_SHELL_COMMAND_TIMEOUT"] = timeout
    namespace["_SHELL_OUTPUT_LIMIT_BYTES"] = output_limit
    return namespace


class ProcessSafetyTests(unittest.TestCase):
    def test_configured_upstream_branch_is_validated_before_git_use(self):
        validate = load_function(HEROKU, "_validated_upstream_branch", {"re": re})
        self.assertEqual(validate(" main "), "main")
        self.assertEqual(validate("release/2026.06"), "release/2026.06")
        for unsafe in (
            "main; touch /tmp/pwned",
            "--upload-pack=malicious",
            "../main",
            "release//candidate",
            ".hidden",
            "main.lock",
            "release/branch.",
        ):
            with self.subTest(branch=unsafe), self.assertRaises(ValueError):
                validate(unsafe)

    def test_restart_arguments_keep_service_name_as_a_single_value(self):
        restart_command = load_function(
            HEROKU,
            "_restart_cmd",
            {
                "config": SimpleNamespace(SERVICE_NAME="nyxa; touch /tmp/pwned"),
                "shutil": SimpleNamespace(which=lambda name: f"/usr/bin/{name}"),
                "sys": SimpleNamespace(executable="/usr/bin/python3"),
            },
        )
        command = restart_command()
        self.assertEqual(command[-2:], ["restart", "nyxa; touch /tmp/pwned"])
        self.assertIsInstance(command, list)

    def test_heroku_credentials_are_scoped_git_config_not_command_arguments(self):
        build_environment = load_function(
            HEROKU,
            "_heroku_git_environment",
            {"base64": base64, "os": os},
        )
        secret = "a-secret-heroku-token"
        environment = build_environment(secret)
        expected = base64.b64encode(f"heroku:{secret}".encode()).decode()
        self.assertEqual(environment["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(
            environment["GIT_CONFIG_KEY_0"],
            "http.https://git.heroku.com/.extraheader",
        )
        self.assertEqual(
            environment["GIT_CONFIG_VALUE_0"],
            f"Authorization: Basic {expected}",
        )
        self.assertEqual(environment["GIT_TERMINAL_PROMPT"], "0")
        self.assertNotIn(secret, environment["GIT_CONFIG_VALUE_0"])

    def test_heroku_app_url_rejects_path_and_shell_payloads(self):
        build_url = load_function(
            HEROKU,
            "_heroku_git_url",
            {"re": re, "quote": quote},
        )
        self.assertEqual(build_url("Nyxa-Bot"), "https://git.heroku.com/Nyxa-Bot.git")
        for invalid in ("", "../other", "nyxa;touch", "nyxa/bot"):
            with self.subTest(app_name=invalid), self.assertRaises(ValueError):
                build_url(invalid)

    def test_heroku_quota_fetch_uses_bounded_timeout_and_closes_response(self):
        calls = []

        class Response:
            status_code = 200

            def json(self):
                return {"account_quota": 3600, "quota_used": 120, "apps": []}

            def close(self):
                calls.append(("closed",))

        def get(url, **kwargs):
            calls.append((url, kwargs))
            return Response()

        heroku3 = SimpleNamespace(
            from_key=lambda api_key: SimpleNamespace(
                account=lambda: SimpleNamespace(id="account/with space")
            )
        )
        fetch = load_function(
            HEROKU,
            "_fetch_heroku_usage_data",
            {"heroku3": heroku3, "requests": SimpleNamespace(get=get), "quote": quote},
        )
        result = fetch("  test-token  ")
        self.assertEqual(result["account_quota"], 3600)
        self.assertEqual(calls[0][0], "https://api.heroku.com/accounts/account%2Fwith%20space/actions/get-quota")
        self.assertEqual(calls[0][1]["timeout"], (5, 15))
        self.assertEqual(calls[0][1]["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(calls[-1], ("closed",))

    def test_ytdlp_helper_passes_url_as_one_exec_argument(self):
        calls = []

        class Process:
            returncode = 0

            async def communicate(self):
                return b"video-id\n", b""

            def kill(self):
                raise AssertionError("the successful process should not be killed")

        async def fake_exec(*args, **kwargs):
            calls.append((args, kwargs))
            return Process()

        async_proxy = SimpleNamespace(
            create_subprocess_exec=fake_exec,
            subprocess=asyncio.subprocess,
            wait_for=asyncio.wait_for,
            TimeoutError=asyncio.TimeoutError,
        )
        run_ytdlp = load_function(
            YOUTUBE,
            "_run_ytdlp_command",
            {
                "asyncio": async_proxy,
                "time": time,
                "shlex": shlex,
                "_YT_SUBPROCESS_TIMEOUT": 5,
                "_log": lambda *args, **kwargs: None,
            },
        )
        url = "https://example.test/playlist?list=abc;touch /tmp/pwned"
        result = asyncio.run(
            run_ytdlp(["yt-dlp", "--playlist-end", "5", url])
        )
        self.assertEqual(result, "video-id\n")
        self.assertEqual(calls[0][0], ("yt-dlp", "--playlist-end", "5", url))

    def test_playlist_command_keeps_url_and_paths_as_single_arguments(self):
        tree = ast.parse(YOUTUBE.read_text(encoding="utf-8"))
        youtube_class = next(
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "YouTube"
        )
        playlist = next(
            node
            for node in youtube_class.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "playlist"
        )
        playlist.decorator_list = []
        captured = []

        async def fake_run_ytdlp_command(args):
            captured.extend(args)
            return "video-id\n"

        namespace = {
            "asyncio": asyncio,
            "re": re,
            "time": time,
            "_log": lambda *args, **kwargs: None,
            "_proxy_args": lambda: ["--proxy", "socks5://proxy.example:1080"],
            "_cookie_args": lambda: ["--cookies", "/tmp/cookie file.txt"],
            "_pot_args": lambda: ["--extractor-args", "browser_path=/tmp/chrome path"],
            "_js_runtime_args": lambda: ["--js-runtimes", "node:/usr/bin/node"],
            "_YT_CLIENTS_STR": "tv,web",
            "yt_dlp_binary": lambda: "/tmp/yt-dlp binary",
            "_run_ytdlp_command": fake_run_ytdlp_command,
        }
        exec(compile(ast.Module(body=[playlist], type_ignores=[]), str(YOUTUBE), "exec"), namespace)

        class DummyYouTube:
            async def _api_playlist(self, *_args):
                raise AssertionError("no list id should skip the API path")

            async def _mix_tracks(self, *_args):
                raise AssertionError("a non-mix link should skip the mix path")

        url = "https://example.test/playlist?x=1;touch /tmp/pwned"
        result = asyncio.run(namespace["playlist"](DummyYouTube(), url, 7))
        self.assertEqual(result, ["video-id"])
        self.assertIn(url, captured)
        self.assertEqual(captured[captured.index("--playlist-end") + 1], "7")
        self.assertIn("/tmp/cookie file.txt", captured)
        self.assertIn("browser_path=/tmp/chrome path", captured)
        self.assertEqual(captured[0], "/tmp/yt-dlp binary")

    def test_external_plugin_setup_is_timed_and_does_not_log_stderr(self):
        calls = []
        log_messages = []

        class FakeSubprocess:
            DEVNULL = subprocess.DEVNULL
            PIPE = subprocess.PIPE
            TimeoutExpired = subprocess.TimeoutExpired

            def __init__(self):
                self.timeout_error = None

            def run(self, args, **kwargs):
                calls.append((args, kwargs))
                if self.timeout_error:
                    raise self.timeout_error
                return SimpleNamespace(returncode=0, stderr=b"")

        fake_subprocess = FakeSubprocess()
        setup = load_function(
            PLUGINS,
            "_run_external_plugin_setup",
            {
                "subprocess": fake_subprocess,
                "logger": SimpleNamespace(error=lambda *args: log_messages.append(args)),
            },
        )
        self.assertTrue(setup(["git", "clone", "--", "https://example.test/repo"], timeout=15, operation="clone"))
        self.assertEqual(calls[0][1]["timeout"], 15)
        self.assertEqual(calls[0][1]["stdout"], subprocess.DEVNULL)
        self.assertFalse(calls[0][1]["check"])

        fake_subprocess.timeout_error = subprocess.TimeoutExpired(
            "pip install", 300, stderr=b"sensitive remote details"
        )
        self.assertFalse(setup(["python", "-m", "pip", "install"], timeout=300, operation="install"))
        self.assertNotIn("sensitive remote details", repr(log_messages))

    def test_external_plugin_directory_rejects_paths_outside_project_root(self):
        resolve_directory = load_function(
            PLUGINS,
            "_external_plugin_directory",
            {"os": os, "join": os.path.join},
        )
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(
                resolve_directory(root, "external/plugins"),
                os.path.realpath(os.path.join(root, "external/plugins")),
            )
            for folder in ("", ".", "../outside", os.path.abspath(root)):
                with self.subTest(folder=folder), self.assertRaises(ValueError):
                    resolve_directory(root, folder)

    def test_sudo_shell_capture_caps_and_marks_large_output(self):
        limit = 64 * 1024
        read_output = load_function(
            DEV,
            "_read_shell_output",
            {"_SHELL_OUTPUT_LIMIT_BYTES": limit},
        )

        class Stream:
            def __init__(self):
                self.reads = [b"x" * (limit + 100)]

            async def read(self, _size):
                return self.reads.pop(0) if self.reads else b""

        output = asyncio.run(read_output(Stream()))
        marker = "\n[output truncated at 64 KiB]"
        self.assertTrue(output.endswith(marker))
        self.assertEqual(len(output), limit + len(marker))

    def test_sudo_shell_timeout_and_cancellation_reap_process_group(self):
        spawned = []
        killed_groups = []

        class Stream:
            def __init__(self, chunks):
                self.chunks = list(chunks)

            async def read(self, _size):
                return self.chunks.pop(0) if self.chunks else b""

        class Process:
            def __init__(self, pid):
                self.pid = pid
                self.returncode = None
                self.stdout = Stream([b"partial output"])
                self.stderr = Stream([b"partial error"])
                self.exited = asyncio.Event()

            async def wait(self):
                await self.exited.wait()
                return self.returncode

            def kill(self):
                self.returncode = -9
                self.exited.set()

        process_holder = {}

        async def fake_exec(command, **kwargs):
            process = Process(4321 + len(spawned))
            spawned.append((command, kwargs, process))
            process_holder["process"] = process
            return process

        def fake_killpg(pid, signum):
            killed_groups.append((pid, signum))
            process_holder["process"].kill()

        async def fake_wait(tasks, timeout=None):
            self.assertEqual(timeout, 1)
            await asyncio.sleep(0)
            return set(), set(tasks)

        async_proxy = SimpleNamespace(
            subprocess=asyncio.subprocess,
            create_subprocess_shell=fake_exec,
            create_task=asyncio.create_task,
            wait=fake_wait,
            gather=asyncio.gather,
            CancelledError=asyncio.CancelledError,
        )
        namespace = {
            "asyncio": async_proxy,
            "os": SimpleNamespace(name="posix", killpg=fake_killpg),
            "signal": signal,
            "traceback": traceback,
            "_SHELL_COMMAND_TIMEOUT": 1,
            "_SHELL_OUTPUT_LIMIT_BYTES": 64 * 1024,
        }
        namespace["_read_shell_output"] = load_function(
            DEV, "_read_shell_output", namespace
        )
        namespace["_kill_shell_process_tree"] = load_function(
            DEV, "_kill_shell_process_tree", namespace
        )
        run_shell_command = load_function(DEV, "_run_shell_command", namespace)

        stdout, stderr = asyncio.run(run_shell_command("sleep 999"))
        first_process = spawned[0][2]
        self.assertEqual(stdout, "partial output")
        self.assertIn("partial error", stderr)
        self.assertIn("timed out after 1 seconds", stderr)
        self.assertTrue(first_process.exited.is_set())
        self.assertTrue(spawned[0][1]["start_new_session"])

        async def cancel_wait(_tasks, timeout=None):
            await asyncio.Future()

        async_proxy.wait = cancel_wait

        async def cancel_shell_command():
            task = asyncio.create_task(run_shell_command("sleep 999"))
            while len(spawned) < 2:
                await asyncio.sleep(0)
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(cancel_shell_command())
        second_process = spawned[1][2]
        self.assertTrue(second_process.exited.is_set())
        self.assertEqual(
            killed_groups,
            [(4321, signal.SIGKILL), (4322, signal.SIGKILL)],
        )

    def test_chromium_renderer_uses_private_temp_storage_and_reaps_on_cancel(self):
        render = load_function(
            THUMBNAILS,
            "_render_with_chromium_cli",
            {
                "asyncio": asyncio,
                "os": os,
                "tempfile": tempfile,
                "shutil": shutil,
                "_find_chromium_binary": lambda: "/fake/chromium",
                "_CANVAS_W": 1280,
                "_CANVAS_H": 720,
                "LOGGER": SimpleNamespace(
                    debug=lambda *args, **kwargs: None,
                    warning=lambda *args, **kwargs: None,
                ),
                "Image": SimpleNamespace(),
            },
        )
        spawned = []

        class Process:
            returncode = None
            killed = False
            reaped = False

            async def communicate(self):
                if self.returncode is None:
                    await asyncio.Future()
                self.reaped = True
                return b"", b""

            def kill(self):
                self.killed = True
                self.returncode = -9

        process = Process()

        async def fake_exec(*args, **kwargs):
            spawned.append((args, kwargs))
            return process

        async def cancel_render(output_path):
            task = asyncio.create_task(render("<html>test</html>", str(output_path)))
            while not spawned:
                await asyncio.sleep(0)
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "render.png"
            with patch.object(asyncio, "create_subprocess_exec", fake_exec):
                asyncio.run(cancel_render(output))

            args, kwargs = spawned[0]
            profile = next(arg.split("=", 1)[1] for arg in args if arg.startswith("--user-data-dir="))
            html_path = Path(next(arg[7:] for arg in args if arg.startswith("file://")))
            self.assertEqual(kwargs["env"]["HOME"], profile)
            self.assertEqual(kwargs["env"]["TMPDIR"], profile)
            self.assertTrue(process.killed)
            self.assertTrue(process.reaped)
            self.assertFalse(Path(profile).exists())
            self.assertFalse(html_path.exists())

    def test_waifu_admin_shell_runs_argv_and_captures_both_streams(self):
        namespace = load_waifu_shell_helpers(timeout=5)
        command = shlex.join(
            [
                sys.executable,
                "-c",
                "import sys; print('safe output'); print('diagnostic', file=sys.stderr)",
            ]
        )

        stdout, stderr = asyncio.run(namespace["_run_admin_shell_command"](command))

        self.assertEqual(stdout, "safe output")
        self.assertEqual(stderr, "diagnostic")

    def test_waifu_admin_shell_caps_captured_output(self):
        limit = 128
        namespace = load_waifu_shell_helpers(timeout=5, output_limit=limit)
        command = shlex.join(
            [
                sys.executable,
                "-c",
                "import sys; sys.stdout.write('x' * 10000); sys.stderr.write('y' * 10000)",
            ]
        )

        stdout, stderr = asyncio.run(namespace["_run_admin_shell_command"](command))

        marker = "[output truncated at 64 KiB]"
        self.assertEqual(len(stdout), limit + len("\n" + marker))
        self.assertEqual(len(stderr), limit + len("\n" + marker))
        self.assertTrue(stdout.endswith(marker))
        self.assertTrue(stderr.endswith(marker))

    def test_waifu_admin_shell_timeout_kills_child_process_group(self):
        namespace = load_waifu_shell_helpers(timeout=0.5)
        run_command = namespace["_run_admin_shell_command"]

        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "child-survived.txt"
            child_script = (
                "import time; from pathlib import Path; time.sleep(1); "
                f"Path({str(marker)!r}).write_text('still running')"
            )
            parent_script = (
                "import subprocess, sys, time; "
                f"child = subprocess.Popen([sys.executable, '-c', {child_script!r}]); "
                "print(child.pid, flush=True); time.sleep(30)"
            )
            command = shlex.join([sys.executable, "-c", parent_script])
            started = time.monotonic()
            stdout, stderr = asyncio.run(run_command(command))
            elapsed = time.monotonic() - started
            time.sleep(1.1)

            self.assertRegex(stdout, r"^\d+$")
            self.assertIn("timed out after 0.5 seconds", stderr)
            self.assertLess(elapsed, 5)
            self.assertFalse(marker.exists(), "child process escaped timeout cleanup")

    def test_waifu_admin_shell_cancellation_kills_child_process_group(self):
        namespace = load_waifu_shell_helpers(timeout=5)
        run_command = namespace["_run_admin_shell_command"]

        with tempfile.TemporaryDirectory() as directory:
            started_marker = Path(directory) / "child-started.txt"
            survived_marker = Path(directory) / "child-survived.txt"
            child_script = (
                "import time; from pathlib import Path; "
                f"Path({str(started_marker)!r}).write_text('started'); "
                "time.sleep(1); "
                f"Path({str(survived_marker)!r}).write_text('still running')"
            )
            parent_script = (
                "import subprocess, sys, time; "
                f"subprocess.Popen([sys.executable, '-c', {child_script!r}]); "
                "time.sleep(30)"
            )
            command = shlex.join([sys.executable, "-c", parent_script])

            async def cancel_after_child_starts():
                task = asyncio.create_task(run_command(command))
                for _ in range(100):
                    if started_marker.exists():
                        break
                    await asyncio.sleep(0.02)
                else:
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.fail("child process did not start")
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            asyncio.run(cancel_after_child_starts())
            time.sleep(1.1)
            self.assertTrue(started_marker.exists())
            self.assertFalse(survived_marker.exists(), "cancelled child process kept running")

    def test_waifu_admin_shell_is_async_and_command_count_is_bounded(self):
        tree = ast.parse(WAIFU_EVAL.read_text(encoding="utf-8"))
        shellrunner = next(
            node
            for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "shellrunner"
        )
        source = ast.get_source_segment(WAIFU_EVAL.read_text(encoding="utf-8"), shellrunner)

        self.assertIn("await _run_admin_shell_command(command)", source)
        self.assertIn("_MAX_SHELL_COMMANDS", source)
        self.assertNotIn("subprocess.Popen", source)
        self.assertNotIn(".read()", source)

    def test_sensitive_modules_do_not_use_shell_execution(self):
        for path in (HEROKU, OWNER, YOUTUBE):
            with self.subTest(module=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertNotIn("os.system(", source)
                self.assertNotIn("create_subprocess_shell(", source)
                self.assertNotIn("shell=True", source)


class HerokuUsageAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_quota_lookup_runs_off_the_event_loop(self):
        worker_threads = []
        logger_warnings = []
        dyno = SimpleNamespace(text=None)

        async def edit(text):
            dyno.text = text
            return True

        dyno.edit = edit

        def slow_fetch(api_key):
            worker_threads.append((api_key, threading.get_ident()))
            time.sleep(0.1)
            return {
                "account_quota": 7200,
                "quota_used": 3600,
                "apps": [{"quota_used": 1800}],
            }

        async def is_heroku():
            return True

        async def status_card(_chat_id, _text):
            return dyno

        logger = SimpleNamespace(warning=lambda *args: logger_warnings.append(args))

        usage = load_function(
            HEROKU,
            "usage_dynos",
            {
                "asyncio": asyncio,
                "math": math,
                "heroku3": object(),
                "config": SimpleNamespace(HEROKU_API_KEY="test-token"),
                "HAPP": object(),
                "is_heroku": is_heroku,
                "status_card": status_card,
                "reply_note": None,
                "logger": logger,
                "_fetch_heroku_usage_data": slow_fetch,
                "__name__": "heroku_usage_test",
            },
        )
        message = SimpleNamespace(chat=SimpleNamespace(id=-1001))
        localized = {"heroku_12": "Checking quota"}
        task = asyncio.create_task(usage(object(), message, localized))
        await asyncio.sleep(0.01)
        self.assertFalse(task.done(), "the blocking quota request ran inside the event loop")
        await task

        self.assertEqual(worker_threads[0][0], "test-token")
        self.assertNotEqual(worker_threads[0][1], threading.get_ident())
        self.assertIn("Total Left", dyno.text)
        self.assertIn("<code>50</code>", dyno.text)
        self.assertEqual(logger_warnings, [])


if __name__ == "__main__":
    unittest.main()

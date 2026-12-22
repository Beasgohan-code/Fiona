import json
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import keep_alive


class KeepAliveTests(unittest.TestCase):
    def test_health_snapshot_exposes_shutdown_diagnostic_fields(self):
        snapshot = keep_alive.health_snapshot()
        self.assertIn(snapshot["http_status"], {200, 503})
        self.assertIn(snapshot["status"], {"starting", "stale", "degraded", "ok"})
        self.assertIn("heartbeat_age_seconds", snapshot)
        self.assertIn("unhealthy_components", snapshot)
        self.assertIn("consecutive_failures", snapshot["keepalive"])

    def test_health_endpoint_tracks_readiness(self):
        server = keep_alive.start_server(host="127.0.0.1", port=0)
        url = f"http://127.0.0.1:{server.server_address[1]}/health"
        try:
            with self.assertRaises(HTTPError) as response:
                urlopen(url, timeout=2)
            self.assertEqual(response.exception.code, 503)

            keep_alive.beat({"telegram_bot": False, "assistant_session": True})
            keep_alive.set_ready(True)
            with self.assertRaises(HTTPError) as response:
                urlopen(url, timeout=2)
            self.assertEqual(response.exception.code, 503)
            degraded = json.load(response.exception)
            self.assertEqual(degraded["status"], "degraded")
            self.assertEqual(degraded["unhealthy_components"], ["telegram_bot"])

            keep_alive.beat({"telegram_bot": True, "assistant_session": True})
            with urlopen(url, timeout=2) as response:
                self.assertEqual(response.status, 200)
                payload = json.load(response)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["status"], "ok")
            self.assertTrue(payload["ready"])
            self.assertEqual(payload["bot"], "Nyxa")
            self.assertIn("heartbeat_timeout_seconds", payload)
            self.assertIn("checked_at", payload)
            self.assertIn("resources", payload)
            self.assertIn("watchdog", payload)
            self.assertIn("last_sweep_at", payload["watchdog"])
            self.assertEqual(payload["components"], {"telegram_bot": True, "assistant_session": True})

            # Readiness fails on a truly stale heartbeat, while liveness remains 200.
            implementation = keep_alive._IMPLEMENTATION
            with implementation._state_lock:
                implementation._last_heartbeat = time.monotonic() - implementation._heartbeat_timeout() - 1
            with self.assertRaises(HTTPError) as response:
                urlopen(url, timeout=2)
            self.assertEqual(response.exception.code, 503)
            self.assertEqual(json.load(response.exception)["status"], "stale")
            with urlopen(f"http://127.0.0.1:{server.server_address[1]}/live", timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertGreater(json.load(response)["heartbeat_age_seconds"], 0)

            keep_alive.beat({"telegram_bot": True, "assistant_session": True})
            keep_alive.set_ready(False)
            with self.assertRaises(HTTPError) as response:
                urlopen(url, timeout=2)
            self.assertEqual(response.exception.code, 503)
        finally:
            keep_alive.stop_server(server)
            keep_alive.stop_server(server)

    def test_live_endpoint_is_separate_from_readiness_and_head_is_supported(self):
        server = keep_alive.start_server(host="127.0.0.1", port=0)
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with urlopen(f"{base_url}/live", timeout=2) as response:
                self.assertEqual(response.status, 200)
                live = json.load(response)
                self.assertTrue(live["ok"])
                self.assertEqual(live["status"], "live")
                self.assertIn("uptime_seconds", live)

            # Liveness remains 200 during startup; readiness reports 503.
            with urlopen(f"{base_url}/ping", timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)["status"], "live")

            with self.assertRaises(HTTPError) as response:
                urlopen(f"{base_url}/ready", timeout=2)
            self.assertEqual(response.exception.code, 503)

            request = Request(f"{base_url}/health", method="HEAD")
            with self.assertRaises(HTTPError) as response:
                urlopen(request, timeout=2)
            self.assertEqual(response.exception.code, 503)
            self.assertGreater(int(response.exception.headers["Content-Length"]), 0)
            self.assertEqual(response.exception.read(), b"")

            with urlopen(base_url, timeout=2) as response:
                self.assertEqual(response.read(), b"Nyxa is running\n")
        finally:
            keep_alive.stop_server(server)

    def test_root_serves_vide1_style_status_landing_page_for_browsers(self):
        server = keep_alive.start_server(host="127.0.0.1", port=0)
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            request = Request(base_url, headers={"Accept": "text/html"})
            with urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("text/html", response.headers["Content-Type"])
                body = response.read().decode("utf-8")
            self.assertIn("Nyxa is running ✨", body)
            self.assertIn('href="/health"', body)
            self.assertIn('href="/selftest"', body)
        finally:
            keep_alive.stop_server(server)

    def test_resource_snapshot_uses_best_effort_vide1_health_metrics(self):
        implementation = keep_alive._IMPLEMENTATION
        fake_psutil = SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(percent=51.25),
            disk_usage=lambda _path: SimpleNamespace(free=1073741824),
            Process=lambda _pid: SimpleNamespace(
                memory_info=lambda: SimpleNamespace(rss=1572864)
            ),
            cpu_percent=lambda interval=None: 12.34,
            cpu_count=lambda logical=True: 4,
        )
        with patch.dict("sys.modules", {"psutil": fake_psutil}):
            resources = implementation._runtime_resources()
        self.assertEqual(
            resources,
            {
                "cpu_percent": 12.3,
                "cpu_cores": 4,
                "mem_percent": 51.2,
                "rss_mb": 1.5,
                "disk_free_gb": 1.0,
            },
        )

        with patch.dict("sys.modules", {"psutil": None}):
            self.assertIsNone(implementation._runtime_resources())

    def test_self_ping_matches_previous_branch_default_and_explicit_override(self):
        implementation = keep_alive._IMPLEMENTATION
        for render_url, custom_url, expected in (
            ("https://nyxa.example.test", "", True),
            ("", "https://custom.example.test", True),
            ("", "", False),
        ):
            with patch.dict(os.environ, {"RENDER_EXTERNAL_URL": render_url, "KEEP_ALIVE_PING_URL": custom_url}):
                os.environ.pop("KEEP_ALIVE_SELF_PING", None)
                self.assertEqual(implementation._self_ping_enabled(), expected)
        for value, expected in (("true", True), ("YES", True), ("on", True), ("false", False), ("invalid", False)):
            with patch.dict(os.environ, {"KEEP_ALIVE_SELF_PING": value, "RENDER_EXTERNAL_URL": "https://nyxa.example.test"}):
                self.assertEqual(implementation._self_ping_enabled(), expected, value)

    def test_render_self_ping_target_uses_external_url_and_liveness_route(self):
        implementation = keep_alive._IMPLEMENTATION
        with patch.dict(
            os.environ,
            {
                "KEEP_ALIVE_SELF_PING": "true",
                "KEEP_ALIVE_PING_URL": "",
                "RENDER_EXTERNAL_URL": "https://nyxa.example.test/",
            },
        ):
            self.assertEqual(
                implementation._self_ping_target(10000),
                ("https://nyxa.example.test/live", "public"),
            )

    def test_self_ping_prefers_configured_render_service_url(self):
        implementation = keep_alive._IMPLEMENTATION
        with patch.dict(
            os.environ,
            {
                "KEEP_ALIVE_PING_URL": "https://fiona-x9ub.onrender.com",
                "RENDER_EXTERNAL_URL": "https://another-service.onrender.com",
            },
        ):
            self.assertEqual(
                implementation._self_ping_target(10000),
                ("https://fiona-x9ub.onrender.com/live", "public"),
            )

    def test_self_ping_blank_override_uses_render_url_and_local_hosts_are_identified(self):
        implementation = keep_alive._IMPLEMENTATION
        with patch.dict(os.environ, {
            "KEEP_ALIVE_PING_URL": "   ",
            "RENDER_EXTERNAL_URL": "https://nyxa.example.test",
        }):
            self.assertEqual(
                implementation._self_ping_target(10000),
                ("https://nyxa.example.test/live", "public"),
            )
        for target in ("http://localhost:10000", "http://127.0.0.1:10000", "http://[::1]:10000", "http://0.0.0.0:10000", "http://192.168.1.10:10000"):
            with self.subTest(target=target), patch.dict(os.environ, {"KEEP_ALIVE_PING_URL": target}):
                self.assertEqual(implementation._self_ping_target(10000)[1], "local")

    def test_self_ping_target_rejects_invalid_schemes_hosts_and_credentials(self):
        implementation = keep_alive._IMPLEMENTATION
        for target in (
            "ftp://nyxa.example.test",
            "https:///missing-host",
            "https://operator:secret@nyxa.example.test",
            "https://nyxa.example.test:invalid",
            "https://nyxa.example.test/path with space",
        ):
            with self.subTest(target=target), patch.dict(
                os.environ,
                {"KEEP_ALIVE_PING_URL": target, "RENDER_EXTERNAL_URL": ""},
            ), self.assertRaises(ValueError):
                implementation._self_ping_target(10000)

    def test_selftest_renders_html_page_by_default(self):
        implementation = keep_alive._IMPLEMENTATION
        with implementation._state_lock:
            previous = implementation._selftest_payload
            implementation._selftest_payload = {
                "matched": True,
                "matched_str": True,
                "start_plugin_handlers": True,
                "dm_catchall_pass_through": True,
                "maintenance_mode": False,
                "feature_plugins_loaded": 9,
                "handlers": 451,
                "recorded_at": "2026-12-02T00:00:00+00:00",
            }
        server = keep_alive.start_server(host="127.0.0.1", port=0)
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with urlopen(f"{base_url}/selftest", timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("text/html", response.headers["Content-Type"])
                body = response.read().decode("utf-8")
            self.assertIn("Boot self-test", body)
            self.assertIn("HEALTHY", body)
            self.assertIn("dm_catchall_pass_through", body)
            self.assertIn("Built-in feature plugins loaded", body)
            self.assertIn(">OFF</span>", body)

            with urlopen(f"{base_url}/selftest?format=json", timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("application/json", response.headers["Content-Type"])
                payload = json.load(response)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["dm_catchall_pass_through"])
            self.assertEqual(payload["handlers"], 451)
            self.assertEqual(payload["feature_plugins_loaded"], 9)
            self.assertIn("uptime_seconds", payload)
        finally:
            keep_alive.stop_server(server)
            with implementation._state_lock:
                implementation._selftest_payload = previous

    def test_maintenance_on_is_visible_but_does_not_degrade_boot_health(self):
        implementation = keep_alive._IMPLEMENTATION
        snapshot = {
            "ok": True,
            "matched": True,
            "matched_str": True,
            "start_plugin_handlers": True,
            "dm_catchall_pass_through": True,
            "maintenance_mode": True,
        }
        self.assertEqual(implementation._selftest_verdict(snapshot), ("ok", "HEALTHY"))
        self.assertIn(
            "ON · non-sudo commands restricted",
            implementation._selftest_html(snapshot),
        )

    def test_selftest_html_escapes_payload_and_flags_degraded(self):
        implementation = keep_alive._IMPLEMENTATION
        with implementation._state_lock:
            previous = implementation._selftest_payload
            implementation._selftest_payload = {
                "matched": False,
                "matched_str": False,
                "start_plugin_handlers": False,
                "dm_catchall_pass_through": "<script>alert(1)</script>",
                "maintenance_mode": True,
                "me_username": "<img onerror=x>",
                "recorded_at": "2026-12-02T00:00:00+00:00",
            }
        server = keep_alive.start_server(host="127.0.0.1", port=0)
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with urlopen(f"{base_url}/selftest", timeout=2) as response:
                body = response.read().decode("utf-8")
            self.assertIn("DEGRADED", body)
            self.assertIn("ON · non-sudo commands restricted", body)
            self.assertNotIn("<script>alert(1)</script>", body)
            self.assertNotIn("<img onerror=x>", body)
        finally:
            keep_alive.stop_server(server)
            with implementation._state_lock:
                implementation._selftest_payload = previous

    def test_startup_logs_selected_public_self_ping_host(self):
        with patch.dict(
            os.environ,
            {
                "KEEP_ALIVE_SELF_PING": "true",
                "KEEP_ALIVE_PING_URL": "",
                "RENDER_EXTERNAL_URL": "https://nyxa.example.test",
                "KEEP_ALIVE_SELF_PING_START_DELAY": "30",
            },
        ):
            with self.assertLogs("nyxa.keepalive", level="INFO") as captured:
                server = keep_alive.start_server(host="127.0.0.1", port=0)
            try:
                output = " ".join(captured.output)
                self.assertIn("self-ping enabled (mode=public, host=nyxa.example.test", output)
            finally:
                keep_alive.stop_server(server)

    def test_self_ping_start_delay_defaults_and_parsing(self):
        implementation = keep_alive._IMPLEMENTATION
        with patch.dict(os.environ):
            os.environ.pop("KEEP_ALIVE_SELF_PING_START_DELAY", None)
            self.assertEqual(implementation._self_ping_start_delay(), 25)
        with patch.dict(os.environ, {"KEEP_ALIVE_SELF_PING_START_DELAY": "7.5"}):
            self.assertEqual(implementation._self_ping_start_delay(), 7.5)
        with patch.dict(os.environ, {"KEEP_ALIVE_SELF_PING_START_DELAY": "-3"}):
            self.assertEqual(implementation._self_ping_start_delay(), 0.0)
        with patch.dict(os.environ, {"KEEP_ALIVE_SELF_PING_START_DELAY": "not-a-number"}):
            self.assertEqual(implementation._self_ping_start_delay(), 25)
        with patch.dict(os.environ, {"KEEP_ALIVE_SELF_PING_START_DELAY": "99999"}):
            self.assertEqual(implementation._self_ping_start_delay(), 300)
        with patch.dict(os.environ, {"KEEP_ALIVE_SELF_PING_START_DELAY": "nan"}):
            self.assertEqual(implementation._self_ping_start_delay(), 25)
        with patch.dict(os.environ, {"KEEP_ALIVE_PING_TIMEOUT": "9999"}):
            self.assertEqual(implementation._self_ping_timeout(), 60)

    def test_self_ping_retries_failures_and_recovers_to_normal_interval(self):
        implementation = keep_alive._IMPLEMENTATION

        class StopAfterAttempts:
            def __init__(self):
                self.delays = []
            def wait(self, delay):
                self.delays.append(delay)
            def is_set(self):
                return len(self.delays) >= 4

        stop = StopAfterAttempts()
        response = unittest.mock.MagicMock()
        response.__enter__.return_value.status = 200
        with implementation._state_lock:
            previous = implementation._self_ping_state.copy()
            implementation._self_ping_state.update(consecutive_failures=0, last_error=None)
        try:
            with patch.object(implementation, "urlopen", side_effect=[OSError(), OSError(), response]), \
                    patch.object(implementation, "_self_ping_start_delay", return_value=0), \
                    patch.object(implementation, "_self_ping_interval", return_value=300):
                implementation._self_ping_loop(stop, "https://example.test/live", 1)
            self.assertEqual(stop.delays, [0, 30, 60, 300])
            state = implementation._self_ping_snapshot()
            self.assertEqual(state["consecutive_failures"], 0)
            self.assertIsNone(state["last_error"])
            self.assertIsNotNone(state["last_attempt_at"])
            self.assertIsNotNone(state["last_success_at"])
            self.assertEqual(state["next_attempt_seconds"], 300)
        finally:
            with implementation._state_lock:
                implementation._self_ping_state.update(previous)

    def test_optional_public_self_ping_records_success_and_stops_cleanly(self):
        with patch.dict(
            os.environ,
            {
                "KEEP_ALIVE_SELF_PING": "true",
                "KEEP_ALIVE_PING_URL": "",
                "RENDER_EXTERNAL_URL": "",
                "KEEP_ALIVE_PING_TIMEOUT": "2",
                "KEEP_ALIVE_SELF_PING_START_DELAY": "0",
            },
        ):
            server = keep_alive.start_server(host="127.0.0.1", port=0)
            base_url = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                deadline = time.monotonic() + 2
                payload = {}
                while time.monotonic() < deadline:
                    with urlopen(f"{base_url}/live", timeout=1) as response:
                        payload = json.load(response)
                    if payload["keepalive"]["last_success_at"]:
                        break
                    time.sleep(0.02)
                self.assertTrue(payload["keepalive"]["enabled"])
                self.assertEqual(payload["keepalive"]["mode"], "local")
                self.assertTrue(payload["keepalive"]["running"])
                self.assertIsNotNone(payload["keepalive"]["last_success_at"])
                self.assertEqual(payload["keepalive"]["consecutive_failures"], 0)
            finally:
                keep_alive.stop_server(server)
            self.assertFalse(server._nyxa_self_ping_thread.is_alive())

    def test_watchdog_logs_stale_and_component_failure_recovery_once(self):
        implementation = keep_alive._IMPLEMENTATION
        stop_event = threading.Event()
        keep_alive.beat({"telegram_bot": False})
        keep_alive.set_ready(True)
        with implementation._state_lock:
            implementation._last_heartbeat = time.monotonic() - implementation._heartbeat_timeout() - 1

        with patch.object(implementation, "_watchdog_interval", return_value=0.01):
            with self.assertLogs("nyxa.keepalive", level="INFO") as captured:
                watchdog = threading.Thread(
                    target=implementation._watchdog_loop,
                    args=(stop_event,),
                    daemon=True,
                )
                watchdog.start()
                time.sleep(0.04)
                keep_alive.beat({"telegram_bot": True})
                time.sleep(0.04)
                stop_event.set()
                watchdog.join(timeout=1)

        self.assertFalse(watchdog.is_alive())
        output = "\n".join(captured.output)
        self.assertIn("heartbeat is stale", output)
        self.assertIn("heartbeat recovered", output)
        self.assertIn("component is unhealthy: telegram_bot", output)
        self.assertIn("component recovered: telegram_bot", output)
        self.assertIsNotNone(keep_alive.health_snapshot()["watchdog"]["last_sweep_at"])
        keep_alive.set_ready(False)
        keep_alive.beat()

    def test_merged_bot_uses_music_health_module(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        implementation = root / "music/AoiMusic/core/keep_alive.py"
        merged = (root / "fiona_shared" / "runtime.py").read_text(encoding="utf-8")
        self.assertTrue(implementation.is_file())
        self.assertIn("AoiMusic.core.keep_alive", merged)
        self.assertNotIn("from keep_alive import", merged)

    def test_render_blueprint_uses_health_route_and_cookie_secret_path(self):
        from pathlib import Path

        blueprint = Path(__file__).resolve().parents[1] / "render.yaml"
        content = blueprint.read_text(encoding="utf-8")
        rendered = yaml.safe_load(content)
        service = rendered["services"][0]
        env = {item["key"]: item.get("value") for item in service.get("envVars", [])}
        self.assertEqual(service["healthCheckPath"], "/health")
        self.assertEqual(service["plan"], "starter")
        self.assertEqual(env["KEEP_ALIVE_SELF_PING"], "true")
        self.assertEqual(env["KEEP_ALIVE_PING_URL"], "")
        self.assertEqual(env["KEEP_ALIVE_SELF_PING_INTERVAL"], "300")
        self.assertEqual(env["KEEP_ALIVE_PING_TIMEOUT"], "10")
        self.assertEqual(env["KEEP_ALIVE_SELF_PING_START_DELAY"], "25")
        self.assertEqual(env["YT_COOKIES"], "/etc/secrets/youtube-cookies.txt")
        example = Path(__file__).resolve().parents[1] / ".env.example"
        self.assertIn("KEEP_ALIVE_SELF_PING=true", example.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

"""Threaded HTTP liveness/readiness endpoints for the unified Nyxa process.

The health server runs alongside the Telegram clients in the same process.
It exposes separate liveness/readiness checks and can optionally self-ping its
public liveness URL when the deployment provides one. Self-pinging is best-effort
and never substitutes for an always-on hosting plan.

/selftest renders the boot-time command-filter self-test recorded by fiona_shared/runtime.py
as a small dark HTML status page (an overall HEALTHY/DEGRADED badge plus every
recorded field). Add ``?format=json`` to get the raw snapshot instead — useful
for scripts and uptime probes. The page only ever contains public, non-secret
values; it is safe to open without authenticating.
"""
from __future__ import annotations

import html
import ipaddress
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit
from urllib.request import Request, urlopen

log = logging.getLogger("nyxa.keepalive")
_started_at = time.monotonic()
_last_heartbeat = _started_at
_ready = False
_components: dict[str, bool] = {}
_selftest_payload: dict[str, Any] | None = None
_watchdog_last_sweep_at: str | None = None
_state_lock = threading.Lock()
_self_ping_thread: threading.Thread | None = None
_self_ping_stop: threading.Event | None = None
_self_ping_state: dict[str, Any] = {
    "enabled": False,
    "mode": None,
    "running": False,
    "last_success_at": None,
    "last_attempt_at": None,
    "consecutive_failures": 0,
    "last_error": None,
    "next_attempt_seconds": None,
}
_DEFAULT_HEARTBEAT_TIMEOUT = 120
_DEFAULT_SELF_PING_INTERVAL = 300
_DEFAULT_SELF_PING_TIMEOUT = 10
_DEFAULT_SELF_PING_START_DELAY = 25


def _heartbeat_timeout() -> int:
    try:
        value = int(os.getenv("KEEP_ALIVE_MAX_AGE", str(_DEFAULT_HEARTBEAT_TIMEOUT)))
    except (TypeError, ValueError):
        return _DEFAULT_HEARTBEAT_TIMEOUT
    return value if value > 0 else _DEFAULT_HEARTBEAT_TIMEOUT


def _watchdog_interval() -> int:
    try:
        value = int(os.getenv("KEEP_ALIVE_WATCHDOG_INTERVAL", "30"))
    except (TypeError, ValueError):
        return 30
    return max(1, value)


def _self_ping_interval() -> int:
    raw = os.getenv("KEEP_ALIVE_SELF_PING_INTERVAL")
    if not raw:
        raw = os.getenv("KEEP_ALIVE_INTERVAL", str(_DEFAULT_SELF_PING_INTERVAL))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_SELF_PING_INTERVAL
    return max(30, value)


def _self_ping_timeout() -> int:
    try:
        value = int(os.getenv("KEEP_ALIVE_PING_TIMEOUT", str(_DEFAULT_SELF_PING_TIMEOUT)))
    except (TypeError, ValueError):
        return _DEFAULT_SELF_PING_TIMEOUT
    return min(60, max(1, value))


def _self_ping_start_delay() -> float:
    try:
        value = float(os.getenv("KEEP_ALIVE_SELF_PING_START_DELAY", str(_DEFAULT_SELF_PING_START_DELAY)))
    except (TypeError, ValueError):
        return _DEFAULT_SELF_PING_START_DELAY
    if not math.isfinite(value):
        return _DEFAULT_SELF_PING_START_DELAY
    if value < 0:
        return 0.0
    return min(value, 300)


def _self_ping_enabled() -> bool:
    configured = os.getenv("KEEP_ALIVE_SELF_PING")
    if configured is None:
        # Match the earlier branch: a Render URL or configured public target
        # enables the best-effort ping unless the operator explicitly disables it.
        return bool(
            (os.getenv("RENDER_EXTERNAL_URL") or "").strip()
            or (os.getenv("KEEP_ALIVE_PING_URL") or "").strip()
        )
    return configured.strip().casefold() in {"1", "true", "yes", "on"}


def _self_ping_target(port: int) -> tuple[str, str]:
    override = (os.getenv("KEEP_ALIVE_PING_URL") or "").strip()
    render_url = (os.getenv("RENDER_EXTERNAL_URL") or "").strip()
    public_base = override or render_url
    mode = "public" if public_base else "local"
    base = public_base or f"http://127.0.0.1:{port}"
    if any(ord(char) <= 32 or ord(char) == 127 for char in base):
        raise ValueError("self-ping URL must not contain whitespace or control characters")
    try:
        parsed = urlsplit(base)
        hostname = parsed.hostname
        _ = parsed.port  # Validate the configured port before a request is attempted.
    except ValueError as exc:
        raise ValueError("self-ping URL has an invalid host or port") from exc
    if parsed.scheme.casefold() not in {"http", "https"} or not hostname:
        raise ValueError("self-ping URL must be an absolute HTTP(S) URL with a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("self-ping URL must not contain embedded credentials")
    if hostname.casefold().rstrip(".") == "localhost":
        mode = "local"
    else:
        try:
            address = ipaddress.ip_address(hostname)
            if address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified:
                mode = "local"
        except ValueError:
            pass
    path = parsed.path.rstrip("/")
    if not path.endswith(("/live", "/ping")):
        path = f"{path}/live" if path else "/live"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", "")), mode


def _self_ping_snapshot() -> dict[str, Any]:
    with _state_lock:
        snapshot = dict(_self_ping_state)
        thread = _self_ping_thread
    snapshot["running"] = bool(thread and thread.is_alive())
    return snapshot


def _self_ping_loop(stop_event: threading.Event, target: str, timeout: int) -> None:
    """Periodically request this service's public liveness URL, if enabled."""
    request = Request(target, headers={"User-Agent": "Nyxa-KeepAlive/1.0"})
    # Render's edge cannot route to a freshly booted instance for a few seconds;
    # pinging immediately just logs a spurious failure at every start.
    stop_event.wait(_self_ping_start_delay())
    while not stop_event.is_set():
        with _state_lock:
            _self_ping_state["last_attempt_at"] = datetime.now(timezone.utc).isoformat()
        try:
            # The configured target is restricted to HTTP(S) by _self_ping_target.
            with urlopen(request, timeout=timeout) as response:  # nosec B310
                if not 200 <= response.status < 400:
                    raise RuntimeError(f"HTTP_{response.status}")
            with _state_lock:
                previous_failures = _self_ping_state["consecutive_failures"]
                _self_ping_state.update(
                    last_success_at=datetime.now(timezone.utc).isoformat(),
                    consecutive_failures=0,
                    last_error=None,
                )
            if previous_failures:
                log.info("Nyxa self-ping recovered after %s failure(s)", previous_failures)
            delay = _self_ping_interval()
        except Exception as exc:
            detail = str(getattr(exc, "code", "") or type(exc).__name__)
            with _state_lock:
                _self_ping_state["consecutive_failures"] += 1
                failures = _self_ping_state["consecutive_failures"]
                _self_ping_state["last_error"] = f"HTTP_{detail}" if detail.isdigit() else type(exc).__name__
            delay = min(_self_ping_interval(), 30 * 2 ** min(failures - 1, 10))
            log.warning("Nyxa self-ping failed (%s: %s); retrying in %ss", type(exc).__name__, detail, delay)
        with _state_lock:
            _self_ping_state["next_attempt_seconds"] = delay
        stop_event.wait(delay)


class _HealthServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def beat(components: dict[str, bool] | None = None) -> None:
    """Record event-loop responsiveness and the latest critical client states."""
    global _last_heartbeat, _components
    with _state_lock:
        _last_heartbeat = time.monotonic()
        if components is not None:
            # Copy and normalize values so callers cannot mutate shared state.
            _components = {str(name): bool(healthy) for name, healthy in components.items()}


def set_selftest(payload: dict[str, Any]) -> None:
    """Record the boot-time command-filter self-test for the /selftest endpoint."""
    global _selftest_payload
    with _state_lock:
        _selftest_payload = dict(payload)


def _selftest_snapshot() -> dict[str, Any]:
    with _state_lock:
        payload = _selftest_payload
    if not payload:
        return {"ok": False, "status": "selftest not recorded yet"}
    return {
        "ok": True,
        "uptime_seconds": round(time.monotonic() - _started_at, 1),
        **payload,
    }


_SELFTEST_MUST_PASS = (
    "matched",
    "matched_str",
    "start_plugin_handlers",
    "dm_catchall_pass_through",
)


def _selftest_verdict(snapshot: dict[str, Any]) -> tuple[str, str]:
    """Overall (level, label) for the /selftest page."""
    if not snapshot.get("ok"):
        return ("warning", "AWAITING BOOT SELF-TEST")
    failing = [key for key in _SELFTEST_MUST_PASS if snapshot.get(key) is not True]
    if failing:
        return ("warning", "DEGRADED — " + ", ".join(failing))
    return ("ok", "HEALTHY")


_SELFTEST_KEY_ROWS = (
    ("matched", "Matcher — plain /start probe"),
    ("matched_str", "Matcher — Str-typed probe"),
    ("start_plugin_handlers", "/start plugin registered"),
    ("dm_catchall_pass_through", "DM quick-action catch-all yields to commands"),
    ("handlers", "Handlers registered (total)"),
    ("languages", "Language tables loaded"),
    ("prefixes", "Command prefixes"),
    ("start_cmds", "START_COMMAND (en)"),
    ("me_username", "Bot username"),
    ("lang_of_owner", "Owner chat language"),
    ("maintenance_mode", "Maintenance mode (ON restricts commands)"),
    ("music_plugins_loaded", "Music plugins loaded"),
    ("collection_plugins_loaded", "Collection plugins loaded"),
    ("feature_plugins_loaded", "Built-in feature plugins loaded"),
    ("uptime_seconds", "Uptime (seconds)"),
    ("recorded_at", "Recorded at"),
)

def _selftest_cell(key: str, value: Any) -> str:
    if key == "maintenance_mode":
        if value is True:
            return '<span class="pill warn">ON · non-sudo commands restricted</span>'
        if value is False:
            return '<span class="pill ok">OFF</span>'
        if value == "unknown":
            return '<span class="pill warn">unknown</span>'
    if value is True:
        return '<span class="pill ok">pass</span>'
    if value is False:
        return '<span class="pill bad">fail</span>'
    if isinstance(value, list):
        rendered = ", ".join(html.escape(str(item)) for item in value)
    else:
        rendered = html.escape(str(value))
    return f"<code>{rendered}</code>"


def _selftest_html(snapshot: dict[str, Any]) -> str:
    level, label = _selftest_verdict(snapshot)
    rows = "\n".join(
        f"<tr><th scope='row'>{html.escape(title)}</th><td>{_selftest_cell(key, snapshot.get(key, '—'))}</td></tr>"
        for key, title in _SELFTEST_KEY_ROWS
    )
    raw_json = html.escape(json.dumps(snapshot, indent=2, sort_keys=True, default=str))
    recorded = html.escape(str(snapshot.get("recorded_at") or "not recorded yet"))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Cache-Control" content="no-store">
<title>Nyxa · Boot self-test</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 32px 16px 48px; background: #0d1017; color: #e6e9ef;
         font: 15px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  main {{ max-width: 860px; margin: 0 auto; }}
  header {{ display: flex; align-items: center; gap: 16px; flex-wrap: wrap; margin-bottom: 8px; }}
  h1 {{ font-size: 20px; margin: 0; letter-spacing: .02em; }}
  .sub {{ color: #8b93a7; font-size: 13px; margin: 4px 0 20px; }}
  .badge {{ font-weight: 700; letter-spacing: .08em; border-radius: 999px; padding: 6px 16px;
           font-size: 12px; border: 1px solid; }}
  .badge.ok {{ color: #34d399; border-color: #14532d; background: #052e1a; }}
  .badge.warning {{ color: #fbbf24; border-color: #78350f; background: #2a1a05; }}
  table {{ width: 100%; border-collapse: collapse; background: #131826; border: 1px solid #232a3d;
          border-radius: 12px; overflow: hidden; }}
  th, td {{ padding: 10px 14px; text-align: left; border-bottom: 1px solid #1e2536; font-size: 13.5px; }}
  tr:last-child th, tr:last-child td {{ border-bottom: none; }}
  th {{ color: #9aa4bf; font-weight: 600; width: 58%; }}
  code {{ color: #c9d4ff; background: #0d1017; border: 1px solid #232a3d; border-radius: 6px;
         padding: 2px 6px; word-break: break-word; }}
  .pill {{ border-radius: 6px; padding: 2px 10px; font-size: 12px; font-weight: 700; }}
  .pill.ok {{ color: #34d399; background: #052e1a; }}
  .pill.bad {{ color: #f87171; background: #2d0a0a; }}
  .pill.warn {{ color: #fbbf24; background: #2a1a05; }}
  details {{ margin-top: 18px; background: #131826; border: 1px solid #232a3d; border-radius: 12px; }}
  summary {{ cursor: pointer; padding: 12px 14px; color: #9aa4bf; font-size: 13px; }}
  pre {{ margin: 0; padding: 14px; overflow: auto; font-size: 12px; color: #c9d4ff; }}
  footer {{ margin-top: 18px; color: #5b6478; font-size: 12px; }}
  a {{ color: #8ab4ff; }}
</style>
</head>
<body>
<main>
  <header>
    <h1>⚙️ Nyxa · Boot self-test</h1>
    <span class="badge {level}">{html.escape(label)}</span>
  </header>
  <p class="sub">Recorded at process boot · read-only · no secrets · add <code>?format=json</code> for raw JSON.</p>
  <table>
{rows}
  </table>
  <details>
    <summary>Full JSON payload</summary>
    <pre>{raw_json}</pre>
  </details>
  <footer>Recorded at {recorded}. A degraded command-routing probe can prevent DM commands from working; check failed probes and the <code>COLLECTION/MUSIC MODULES FAILED TO LOAD</code> lines. Maintenance ON is an intentional access gate, not a failed boot.</footer>
</main>
</body>
</html>
"""


def _runtime_resources() -> dict[str, int | float] | None:
    """Return best-effort host/container metrics for the public health view."""
    try:
        import psutil

        memory = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        rss_bytes = psutil.Process(os.getpid()).memory_info().rss
        cpu_percent = psutil.cpu_percent(interval=None)
        cpu_cores = psutil.cpu_count(logical=True) or 1
        return {
            "cpu_percent": round(float(cpu_percent), 1),
            "cpu_cores": int(cpu_cores),
            "mem_percent": round(float(memory.percent), 1),
            "rss_mb": round(int(rss_bytes) / 1048576, 1),
            "disk_free_gb": round(int(disk.free) / 1073741824, 2),
        }
    except Exception as exc:
        # Resource probes are informational; missing psutil or a restricted
        # container must never make readiness fail.
        log.debug("Nyxa resource snapshot unavailable: %s", type(exc).__name__)
        return None


LANDING_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{{BOT}} · Status</title>
<style>
  :root { color-scheme: dark; --bg: #0b0e17; --card: #141927; --line: #252d44;
          --fg: #f1f4fc; --muted: #949db8; --accent: #4f7cff; --ok: #34c759; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 24px;
         color: var(--fg); background: radial-gradient(48rem 28rem at 50% -10%,
         rgba(79,124,255,.18), transparent 70%), var(--bg);
         font: 15px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }
  main { width: min(100%, 460px); padding: 32px 28px; text-align: center; border: 1px solid var(--line);
         border-radius: 20px; background: var(--card); box-shadow: 0 20px 50px #0006; }
  .badge { display: inline-flex; align-items: center; gap: 8px; margin-bottom: 14px; padding: 5px 12px;
           border-radius: 99px; color: #6ee792; background: #34c7591f; font-size: 13px; font-weight: 600; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--ok); box-shadow: 0 0 10px var(--ok); }
  h1 { margin: 0 0 8px; font-size: 24px; }
  p { margin: 0 0 20px; color: var(--muted); }
  nav { display: flex; justify-content: center; flex-wrap: wrap; gap: 10px; }
  a { padding: 9px 16px; color: var(--fg); text-decoration: none; font-size: 14px; font-weight: 600;
      border: 1px solid var(--line); border-radius: 10px; background: #1b2234; }
  a:hover, a:focus-visible { border-color: var(--accent); outline: none; }
  a.primary { color: white; border-color: var(--accent); background: var(--accent); }
</style>
</head>
<body>
<main>
  <div class="badge"><span class="dot" aria-hidden="true"></span>HTTP online</div>
  <h1>{{BOT}} is running ✨</h1>
  <p>The process is responding. Check Health JSON for bot readiness.</p>
  <nav aria-label="Service status">
    <a class="primary" href="/health">Health JSON</a>
    <a href="/selftest">Boot self-test</a>
  </nav>
</main>
</body>
</html>
"""


def _landing_html() -> str:
    """Render the public status page with an escaped service name."""
    return LANDING_HTML.replace("{{BOT}}", html.escape("Nyxa", quote=True))


def set_ready(ready: bool = True) -> None:
    """Mark the bot ready after startup, or not-ready during shutdown."""
    global _ready, _last_heartbeat
    with _state_lock:
        _ready = bool(ready)
        if ready:
            _last_heartbeat = time.monotonic()


def _health_snapshot() -> tuple[int, dict[str, Any]]:
    now = time.monotonic()
    with _state_lock:
        ready = _ready
        heartbeat_age = max(0.0, now - _last_heartbeat)
        components = dict(_components)
        watchdog_last_sweep_at = _watchdog_last_sweep_at
    timeout = _heartbeat_timeout()
    fresh = heartbeat_age < timeout
    unhealthy = sorted(name for name, healthy in components.items() if not healthy)
    ok = ready and fresh and not unhealthy
    if not ready:
        status = "starting"
    elif not fresh:
        status = "stale"
    elif unhealthy:
        status = "degraded"
    else:
        status = "ok"
    return (200 if ok else 503), {
        "ok": ok,
        "bot": "Nyxa",
        "ready": ready,
        "status": status,
        "uptime_seconds": max(0, int(now - _started_at)),
        "heartbeat_age_seconds": round(heartbeat_age, 3),
        "heartbeat_timeout_seconds": timeout,
        "components": components,
        "unhealthy_components": unhealthy,
        "resources": _runtime_resources(),
        "watchdog": {
            "last_sweep_at": watchdog_last_sweep_at,
            "interval_seconds": _watchdog_interval(),
        },
        "keepalive": _self_ping_snapshot(),
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


def health_snapshot() -> dict[str, Any]:
    """Return a point-in-time readiness snapshot for lifecycle diagnostics."""
    status, payload = _health_snapshot()
    return {"http_status": status, **payload}


def _liveness_snapshot() -> dict[str, Any]:
    now = time.monotonic()
    with _state_lock:
        heartbeat_age = max(0.0, now - _last_heartbeat)
        components = dict(_components)
    return {
        "ok": True,
        "bot": "Nyxa",
        "status": "live",
        "uptime_seconds": max(0, int(now - _started_at)),
        "heartbeat_age_seconds": round(heartbeat_age, 3),
        "components": components,
        "keepalive": _self_ping_snapshot(),
    }


def _watchdog_loop(stop_event: threading.Event) -> None:
    """Log stale heartbeats and critical-client transitions once per incident."""
    global _watchdog_last_sweep_at
    stale = False
    unhealthy_components: set[str] = set()
    while not stop_event.wait(_watchdog_interval()):
        with _state_lock:
            _watchdog_last_sweep_at = datetime.now(timezone.utc).isoformat()
        _, snapshot = _health_snapshot()
        is_stale = snapshot["status"] == "stale"
        if is_stale and not stale:
            log.warning(
                "Nyxa heartbeat is stale (%.3fs old; threshold %ss)",
                snapshot["heartbeat_age_seconds"],
                snapshot["heartbeat_timeout_seconds"],
            )
        elif stale and not is_stale and snapshot["ready"]:
            log.info("Nyxa heartbeat recovered (age %.3fs)", snapshot["heartbeat_age_seconds"])
        stale = is_stale

        current_unhealthy = set(snapshot["unhealthy_components"])
        for name in sorted(current_unhealthy - unhealthy_components):
            log.warning("Nyxa critical component is unhealthy: %s", name)
        for name in sorted(unhealthy_components - current_unhealthy):
            log.info("Nyxa critical component recovered: %s", name)
        unhealthy_components = current_unhealthy


class _Handler(BaseHTTPRequestHandler):
    server_version = "NyxaHealth/1.1"

    def _respond(self, include_body: bool = True) -> None:
        path = self.path.split("?", 1)[0]
        if path not in ("/", "/health", "/ready", "/live", "/ping", "/selftest"):
            self.send_error(404)
            return

        if path in ("/live", "/ping"):
            status = 200
            payload = _liveness_snapshot()
        elif path == "/":
            status = 200
            payload = None
        elif path == "/selftest":
            status = 200
            payload = _selftest_snapshot()
        else:
            status, payload = _health_snapshot()

        if path == "/":
            if "text/html" in (self.headers.get("Accept") or "").casefold():
                body = _landing_html().encode("utf-8")
                content_type = "text/html; charset=utf-8"
            else:
                body = b"Nyxa is running\n"
                content_type = "text/plain; charset=utf-8"
        elif path == "/selftest":
            query = parse_qs(urlsplit(self.path).query)
            if (query.get("format") or [""])[0].lower() == "json":
                body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
                content_type = "application/json; charset=utf-8"
            else:
                body = _selftest_html(payload).encode("utf-8")
                content_type = "text/html; charset=utf-8"
        else:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            content_type = "application/json; charset=utf-8"

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if include_body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                log.debug("health client disconnected before response completed")

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._respond()

    def do_HEAD(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        self._respond(include_body=False)

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("health HTTP %s - %s", self.address_string(), format % args)


def start_server(host: str | None = None, port: int | None = None) -> _HealthServer:
    """Bind the health server (Render supplies ``PORT``; local default is 10000)."""
    global _ready, _last_heartbeat, _components, _self_ping_thread, _self_ping_stop, _self_ping_state
    global _watchdog_last_sweep_at
    # Render/container probes need a public bind; operators can override the host.
    host = host or os.getenv("KEEP_ALIVE_HOST", "0.0.0.0")  # nosec B104
    configured_port = os.getenv("KEEP_ALIVE_PORT") or os.getenv("PORT", "10000")
    try:
        port = int(port if port is not None else configured_port)
    except (TypeError, ValueError) as exc:
        raise ValueError("KEEP_ALIVE_PORT/PORT must be an integer") from exc
    if not 0 <= port <= 65535:
        raise ValueError("health server port must be between 0 and 65535")

    with _state_lock:
        _ready = False
        _last_heartbeat = time.monotonic()
        _components = {}
        _watchdog_last_sweep_at = None
        _self_ping_thread = None
        _self_ping_stop = None
        _self_ping_state = {
            "enabled": False,
            "mode": None,
            "running": False,
            "last_success_at": None,
            "last_attempt_at": None,
            "consecutive_failures": 0,
            "last_error": None,
            "next_attempt_seconds": None,
        }
    server = _HealthServer((host, port), _Handler)
    thread = threading.Thread(
        target=server.serve_forever,
        name="nyxa-health",
        daemon=True,
    )
    server._nyxa_thread = thread
    thread.start()
    watchdog_stop = threading.Event()
    watchdog_thread = threading.Thread(
        target=_watchdog_loop,
        args=(watchdog_stop,),
        name="nyxa-health-watchdog",
        daemon=True,
    )
    server._nyxa_watchdog_stop = watchdog_stop
    server._nyxa_watchdog_thread = watchdog_thread
    watchdog_thread.start()

    ping_stop = None
    ping_thread = None
    if _self_ping_enabled():
        try:
            target, ping_mode = _self_ping_target(server.server_address[1])
        except ValueError as exc:
            log.warning("Nyxa self-ping disabled: %s", exc)
        else:
            ping_stop = threading.Event()
            ping_thread = threading.Thread(
                target=_self_ping_loop,
                args=(ping_stop, target, _self_ping_timeout()),
                name="nyxa-public-self-ping",
                daemon=True,
            )
            with _state_lock:
                _self_ping_thread = ping_thread
                _self_ping_stop = ping_stop
                _self_ping_state["enabled"] = True
                _self_ping_state["mode"] = ping_mode
            ping_thread.start()
            target_host = urlsplit(target).hostname or "configured-host"
            if ping_mode == "local":
                log.warning(
                    "Self-ping is local only; it does not generate public hosting traffic. "
                    "Set KEEP_ALIVE_PING_URL to this service's public URL if needed."
                )
            log.info(
                "Nyxa public self-ping enabled (mode=%s, host=%s, interval=%ss)",
                ping_mode,
                target_host,
                _self_ping_interval(),
            )
    else:
        log.info("Nyxa self-ping disabled (set KEEP_ALIVE_SELF_PING=true to enable)")
    server._nyxa_self_ping_stop = ping_stop
    server._nyxa_self_ping_thread = ping_thread
    log.info("Nyxa health endpoints listening on %s:%s", host, server.server_address[1])
    return server


def stop_server(server: _HealthServer | None) -> None:
    """Stop a server returned by :func:`start_server`, safely on repeated calls."""
    if server is None:
        return
    set_ready(False)
    ping_stop = getattr(server, "_nyxa_self_ping_stop", None)
    if ping_stop is not None:
        ping_stop.set()
    ping_thread = getattr(server, "_nyxa_self_ping_thread", None)
    if ping_thread is not None and ping_thread.is_alive():
        ping_thread.join(timeout=_self_ping_timeout() + 2)
        if ping_thread.is_alive():
            log.warning("Nyxa self-ping thread did not stop before timeout")
    watchdog_stop = getattr(server, "_nyxa_watchdog_stop", None)
    if watchdog_stop is not None:
        watchdog_stop.set()
    watchdog_thread = getattr(server, "_nyxa_watchdog_thread", None)
    if watchdog_thread is not None and watchdog_thread.is_alive():
        watchdog_thread.join(timeout=2)
    thread = getattr(server, "_nyxa_thread", None)
    if thread is not None and thread.is_alive():
        server.shutdown()
        thread.join(timeout=5)
    server.server_close()


__all__ = ["beat", "health_snapshot", "set_ready", "start_server", "stop_server", "set_selftest"]

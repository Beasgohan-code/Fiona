"""Small, read-only Nyxa deployment preflight; no network or secret output."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parent.parent


def _configured(value: str | None) -> bool:
    value = (value or "").strip().lower()
    return bool(value) and not value.startswith("your_") and "username:password@cluster" not in value


def inspect_deployment(env: Mapping[str, str], root: Path = ROOT, *, version=None, ffmpeg=None) -> list[tuple[str, str]]:
    """Check bounded local prerequisites, never returning configuration values.

    This is not an authentication, network, source-secret, or runtime health check.
    The caller should pass the environment actually used by the running bot.
    """
    issues: list[tuple[str, str]] = []
    version = sys.version_info if version is None else version
    if tuple(version[:3]) < (3, 11, 5):
        issues.append(("error", "Python 3.11.5 or newer is required."))
    if ffmpeg is None:
        ffmpeg = shutil.which("ffmpeg") is not None
    if not ffmpeg:
        issues.append(("warning", "FFmpeg was not found on PATH; music playback requires it."))

    for names, label in (
        (("API_ID",), "API_ID"), (("API_HASH",), "API_HASH"),
        (("BOT_TOKEN", "TOKEN"), "BOT_TOKEN or TOKEN"),
        (("MONGO_DB_URI", "MONGO_URL"), "MONGO_DB_URI or MONGO_URL"),
        (("OWNER_ID",), "OWNER_ID"),
    ):
        if not any(_configured(env.get(name)) for name in names):
            issues.append(("error", f"{label} is missing or a placeholder."))
    for name in ("API_ID", "OWNER_ID"):
        value = (env.get(name) or "").strip()
        if _configured(value) and (not value.isascii() or not value.isdigit() or int(value) <= 0):
            issues.append(("error", f"{name} must be a positive integer."))
    if not any(_configured(part) for name in ("STRING_SESSIONS", "STRING_SESSION", "STRING_SESSION1", "STRING_SESSION2", "STRING_SESSION3", "STRING_SESSION4", "STRING_SESSION5") for part in (env.get(name) or "").split(",")):
        issues.append(("warning", "No assistant string session was detected; voice-chat playback may be unavailable."))
    for filename in ("launcher.py", "requirements.txt", ".env.example"):
        if not (root / filename).is_file():
            issues.append(("warning", f"Expected deployment file {filename} is missing."))
    return issues

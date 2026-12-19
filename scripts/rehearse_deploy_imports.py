#!/usr/bin/env python3
"""Rehearse the merged bot's startup import phase (CI gate).

A deployment can crash-loop if one plugin
(`plugins/manage/manage.py`) imports `ChatPermissions` from
`pyrogram.enums` instead of `pyrogram.types` — an ImportError that kills
the whole process *after* the client connected, silently killing every
command. Unit tests can't catch this: they deliberately never import
pyrogram.

This rehearses `fiona_shared/runtime.py`'s import phase faithfully:
* same module universe (waifu modules, waifu admin modules, manifest-driven
  built-in feature plugins, music plugin modules + `AoiMusic.plugins.waifu_help`),
  disabled modules excluded,
* inside a running event loop (as `asyncio.run(run())` provides),
* with the premium-emoji patches installed first, exactly like fiona_shared/runtime.py.

It never touches the network: Motor/PyMongo clients connect lazily, the
music sudo loader falls back to OWNER_ID-only on failure, and no client
`.start()` is called. Run from the `music/` directory (cwd must contain
`assets/`):

    cd music && python ../scripts/rehearse_deploy_imports.py
"""

import asyncio
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUSIC_ROOT = ROOT / "music"
WAIFU_ROOT = ROOT / "waifu"


def _configure_rehearsal_environment() -> None:
    """Force inert test credentials before importing any application module.

    In particular, never inherit EXTRA_PLUGINS=true or a live bot/database
    credential from the shell: importing the optional-plugin loader must not
    clone repositories, install packages, or gain access to production config.
    """
    token = "123456789:" + "A" * 35
    mongo_uri = "mongodb://127.0.0.1:27017/nyxa-import-rehearsal"
    os.environ.update(
        {
            "SET_CMDS": "False",
            "EXTRA_PLUGINS": "False",
            "EXTRA_PLUGINS_REPO": "",
            "API_ID": "12345",
            "API_HASH": "0" * 32,
            "BOT_TOKEN": token,
            "TOKEN": token,
            "MONGO_DB_URI": mongo_uri,
            "MONGO_URL": mongo_uri,
            "BACKUP_MONGO_URL": mongo_uri,
            "TEMP_MONGO_DB_URI": mongo_uri,
            "OWNER_ID": "123456789",
            "EXTRA_ADMIN_ID": "987654321",
            "EVAL_USERS": "111111111",
            "ENABLE_TRUSTED_EXECUTION": "false",
            "STRING_SESSIONS": "1AXXimport_rehearsal_placeholder",
            "LOGGER_ID": "-1001234567890",
        }
    )


_configure_rehearsal_environment()

for package_path in (str(ROOT), str(MUSIC_ROOT), str(WAIFU_ROOT)):
    if package_path not in sys.path:
        sys.path.insert(0, package_path)

DISABLED_MUSIC_MODULES = {"AoiMusic.plugins.sudo.dev"}
DISABLED_WAIFU_MODULES = {"aoiwaifu.modules.ping"}
FAILURES: list[tuple[str, BaseException]] = []


class _EmptyAsyncCursor:
    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class _OfflinePluginSettings:
    """Keep the plugin-manager rehearsal isolated from Mongo and live state."""

    def find(self, _query):
        return _EmptyAsyncCursor()

    async def update_one(self, *_args, **_kwargs):
        return None


def step(name, fn):
    try:
        fn()
        print(f"OK   {name}")
    except BaseException as exc:  # noqa: BLE001 - report every failure class
        FAILURES.append((name, exc))
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")
        traceback.print_exc(limit=2)


async def async_step(name, fn):
    try:
        await fn()
        print(f"OK   {name}")
    except BaseException as exc:  # noqa: BLE001 - report every failure class
        FAILURES.append((name, exc))
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")
        traceback.print_exc(limit=2)


def imp(name):
    import importlib

    importlib.import_module(name)


async def main() -> None:
    import AoiMusic
    import aoiwaifu
    from AoiMusic import app as music_app

    def patch():
        from AoiMusic.utils.premium import install_text_entities_patch
        from AoiMusic.utils.premium_emoji import patch_pyrogram_premium_emoji

        install_text_entities_patch()
        patch_pyrogram_premium_emoji()

    step("premium emoji patches", patch)

    # fiona_shared/runtime.py re-points the waifu package at the single music client first.
    for name in ("AOI", "ZYRO", "app", "bot"):
        setattr(aoiwaifu, name, music_app)

    from aoiwaifu.modules import ALL_MODULES as waifu_modules
    from aoiwaifu.admin import ALL_ADMIN_MODULES

    for name in waifu_modules:
        module = f"aoiwaifu.modules.{name}"
        if module not in DISABLED_WAIFU_MODULES:
            step(module, lambda m=module: imp(m))
    for name in ALL_ADMIN_MODULES:
        module = f"aoiwaifu.admin.{name}"
        if module not in DISABLED_WAIFU_MODULES:
            step(module, lambda m=module: imp(m))

    def verify_owner_only_execution():
        module = __import__("aoiwaifu.admin.eval", fromlist=["EVAL"])
        if module.EVAL != [123456789]:
            raise RuntimeError("/eval and /sh must be restricted to OWNER_ID")

    step("/eval and /sh restricted to owner", verify_owner_only_execution)

    from AoiMusic.plugins import ALL_MODULES as MUSIC_MODULES

    for module_name in MUSIC_MODULES:
        if module_name not in DISABLED_MUSIC_MODULES:
            step(module_name, lambda m=module_name: imp(m))

    step("AoiMusic.plugins.waifu_help", lambda: imp("AoiMusic.plugins.waifu_help"))

    async def initialize_bundled_plugins():
        from aoiwaifu.unit.plugin_manager import plugin_manager

        previous_database = plugin_manager.database
        plugin_manager.database = _OfflinePluginSettings()
        try:
            loaded = await plugin_manager.initialize(music_app)
            enabled = [item for item in plugin_manager.summary() if item["enabled"]]
            failed = [
                item["name"]
                for item in enabled
                if not item["loaded"] or item["error"]
            ]
            if failed or loaded != len(enabled):
                raise RuntimeError(
                    "bundled feature plugins failed to initialize: " + ", ".join(failed)
                )
            return loaded
        finally:
            await plugin_manager.unload_all()
            plugin_manager.database = previous_database

    await async_step("manifest-driven bundled feature plugins", initialize_bundled_plugins)


asyncio.run(main())
print()
print("=" * 60)
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S):")
    for name, exc in FAILURES:
        print(f"  - {name}: {type(exc).__name__}: {exc}")
    sys.exit(1)
print("ALL IMPORTS OK — deployment import phase would succeed")

"""Manifest-driven lifecycle manager for trusted, built-in Waifu plugins.

Plugins are reviewed source folders shipped with Fiona; this manager does not
install or execute remote code. It adapts Videl1's manifest / lifecycle model
while registering Pyrogram handlers explicitly so owners can start, stop, or
reload a feature without restarting the bot.
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

logger = logging.getLogger(__name__)
_PLUGIN_NAME = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_COMMAND_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_HOOK_TIMEOUT_SECONDS = 10.0
_HANDLER_CHANGE_TIMEOUT_SECONDS = 8.0


@dataclass(frozen=True)
class PluginManifest:
    name: str
    version: str
    description: str
    commands: tuple[str, ...]
    entry: str = "plugin.py"
    enabled_by_default: bool = True
    optional_env: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()


class PluginManagerError(RuntimeError):
    """Raised when a built-in plugin manifest or lifecycle operation is invalid."""


async def _call_hook(module: ModuleType, hook_name: str, client) -> None:
    hook = getattr(module, hook_name, None)
    if not callable(hook):
        return
    try:
        signature = inspect.signature(hook)
        accepts_client = any(
            parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD, parameter.VAR_POSITIONAL)
            for parameter in signature.parameters.values()
        )
    except (TypeError, ValueError):
        accepts_client = True
    result = hook(client) if accepts_client else hook()
    if inspect.isawaitable(result):
        await asyncio.wait_for(result, timeout=_HOOK_TIMEOUT_SECONDS)


class PluginManager:
    """Discover and manage Fiona's trusted, built-in feature plugins."""

    def __init__(
        self,
        plugins_dir: str | Path | None = None,
        database=None,
        module_prefix: str = "aoiwaifu.plugins",
    ) -> None:
        self.plugins_dir = Path(plugins_dir) if plugins_dir else Path(__file__).resolve().parents[1] / "plugins"
        self.database = database
        self.module_prefix = str(module_prefix).strip(".")
        self.manifests: dict[str, PluginManifest] = {}
        self.enabled: dict[str, bool] = {}
        self.modules: dict[str, ModuleType] = {}
        self.handlers: dict[str, list[tuple[Any, int]]] = {}
        self.load_errors: dict[str, str] = {}
        self.client = None
        self._lifecycle_lock = asyncio.Lock()

    @property
    def _collection(self):
        if self.database is not None:
            return self.database
        from aoiwaifu import db

        return db["feature_plugins"]

    def discover(self) -> dict[str, PluginManifest]:
        """Read and validate manifests without importing plugin code."""
        discovered: dict[str, PluginManifest] = {}
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        for folder in sorted(self.plugins_dir.iterdir()):
            if not folder.is_dir() or folder.name.startswith((".", "_")):
                continue
            manifest_path = folder / "plugin.yaml"
            if not manifest_path.is_file():
                continue
            try:
                raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("manifest root must be a mapping")
                name = str(raw.get("name", "")).strip().lower()
                if not _PLUGIN_NAME.fullmatch(name) or name != folder.name:
                    raise ValueError("plugin name must be a valid lowercase name matching its folder")
                entry = str(raw.get("entry", "plugin.py")).strip()
                if entry != "plugin.py" or not (folder / entry).is_file():
                    raise ValueError("built-in plugin entry must be an existing plugin.py")
                commands = []
                for item in raw.get("commands", []) or []:
                    command = item.get("name") if isinstance(item, dict) else item
                    command = str(command or "").strip().lstrip("/").lower()
                    if command and _COMMAND_NAME.fullmatch(command):
                        commands.append(command)
                optional_env = tuple(
                    str(item).strip()
                    for item in (raw.get("optional_env") or [])
                    if str(item).strip()
                )
                manifest = PluginManifest(
                    name=name,
                    version=str(raw.get("version", "1.0.0")),
                    description=str(raw.get("description", ""))[:240],
                    commands=tuple(dict.fromkeys(commands)),
                    entry=entry,
                    enabled_by_default=bool(raw.get("enabled_by_default", True)),
                    optional_env=optional_env,
                    tags=tuple(str(item) for item in (raw.get("tags") or []) if str(item)),
                )
                discovered[name] = manifest
                self.enabled.setdefault(name, manifest.enabled_by_default)
            except Exception as exc:
                logger.warning("Skipping invalid plugin manifest %s (%s)", manifest_path, type(exc).__name__)
                self.load_errors[folder.name] = f"{type(exc).__name__}: {exc}"
        self.manifests = discovered
        return discovered

    def is_enabled(self, name: str) -> bool:
        if name not in self.manifests:
            self.discover()
        return bool(self.enabled.get(name, False))

    def summary(self) -> list[dict[str, Any]]:
        self.discover()
        rows = []
        for name, manifest in sorted(self.manifests.items()):
            rows.append(
                {
                    "name": name,
                    "version": manifest.version,
                    "description": manifest.description,
                    "entry": manifest.entry,
                    "commands": manifest.commands,
                    "enabled_by_default": manifest.enabled_by_default,
                    "tags": manifest.tags,
                    "enabled": self.is_enabled(name),
                    "loaded": name in self.modules,
                    "error": self.load_errors.get(name, ""),
                    "optional_env": manifest.optional_env,
                }
            )
        return rows

    async def sync_enabled(self) -> None:
        """Hydrate persisted plugin switches; defaults survive database outages."""
        self.discover()
        try:
            cursor = self._collection.find({})
            async for document in cursor:
                name = str(document.get("_id") or document.get("name") or "")
                if name in self.manifests and "enabled" in document:
                    self.enabled[name] = bool(document["enabled"])
        except Exception as exc:
            logger.warning("Plugin settings sync unavailable (%s); using manifest defaults.", type(exc).__name__)

    async def _persist(self, name: str, enabled: bool) -> None:
        await self._collection.update_one(
            {"_id": name},
            {"$set": {"name": name, "enabled": bool(enabled), "version": self.manifests[name].version}},
            upsert=True,
        )

    @staticmethod
    def _collect_handlers(module: ModuleType) -> list[tuple[Any, int]]:
        output: list[tuple[Any, int]] = []
        seen: set[tuple[int, int]] = set()
        for value in vars(module).values():
            if getattr(value, "__module__", None) != module.__name__:
                continue
            registered = getattr(value, "handlers", None)
            if not isinstance(registered, list):
                continue
            for item in registered:
                if not isinstance(item, tuple) or len(item) != 2:
                    continue
                handler, group = item
                if not isinstance(group, int):
                    continue
                key = (id(handler), group)
                if key not in seen:
                    seen.add(key)
                    output.append((handler, group))
        return output

    @staticmethod
    def _handler_is_registered(client, handler: Any, group: int) -> bool | None:
        dispatcher = getattr(client, "dispatcher", None)
        groups = getattr(dispatcher, "groups", None)
        if groups is None:
            return None
        return handler in groups.get(group, ())

    async def _wait_for_handler_state(self, handler: Any, group: int, *, registered: bool) -> None:
        """Wait for cbgram's async dispatcher mutation when its internals are exposed."""
        state = self._handler_is_registered(self.client, handler, group)
        if state is None:
            await asyncio.sleep(0)
            return
        deadline = asyncio.get_running_loop().time() + _HANDLER_CHANGE_TIMEOUT_SECONDS
        while state is not registered:
            if asyncio.get_running_loop().time() >= deadline:
                action = "register" if registered else "remove"
                raise PluginManagerError(f"Timed out trying to {action} a plugin handler")
            await asyncio.sleep(0.01)
            state = self._handler_is_registered(self.client, handler, group)

    async def _remove_registered(self, handlers: list[tuple[Any, int]]) -> None:
        for handler, group in reversed(handlers):
            self.client.remove_handler(handler, group)
            await self._wait_for_handler_state(handler, group, registered=False)

    async def _load(self, name: str, *, reload_module: bool = False) -> None:
        manifest = self.manifests[name]
        module_name = f"{self.module_prefix}.{name}.plugin"
        try:
            if reload_module and module_name in sys.modules:
                module = importlib.reload(sys.modules[module_name])
            else:
                module = importlib.import_module(module_name)
            await _call_hook(module, "startup", self.client)
            registered: list[tuple[Any, int]] = []
            for handler, group in self._collect_handlers(module):
                self.client.add_handler(handler, group)
                registered.append((handler, group))
                await self._wait_for_handler_state(handler, group, registered=True)
            self.modules[name] = module
            self.handlers[name] = registered
            self.load_errors.pop(name, None)
        except Exception as exc:
            try:
                await self._remove_registered(locals().get("registered", []))
            except Exception:
                logger.warning("Could not fully roll back handlers for plugin %s", name, exc_info=True)
            module = locals().get("module")
            if module is not None:
                try:
                    await _call_hook(module, "shutdown", self.client)
                except Exception:
                    logger.debug("Plugin %s startup cleanup failed", name, exc_info=True)
            self.load_errors[name] = f"{type(exc).__name__}: {exc}"
            raise PluginManagerError(f"Could not start plugin {name!r}: {type(exc).__name__}") from exc

    async def _unload(self, name: str) -> None:
        module = self.modules.get(name)
        handlers = list(self.handlers.get(name, []))
        removed: list[tuple[Any, int]] = []
        try:
            for handler, group in reversed(handlers):
                self.client.remove_handler(handler, group)
                await self._wait_for_handler_state(handler, group, registered=False)
                removed.append((handler, group))
        except Exception as exc:
            # A failed stop must not silently leave half a plugin running. Try to
            # restore handlers already removed, then leave the module tracked so
            # the owner can retry after seeing the reported failure.
            for handler, group in reversed(removed):
                try:
                    self.client.add_handler(handler, group)
                    await self._wait_for_handler_state(handler, group, registered=True)
                except Exception:
                    logger.critical("Could not restore a handler for plugin %s", name, exc_info=True)
            raise PluginManagerError(f"Could not stop plugin {name!r}: {type(exc).__name__}") from exc

        self.handlers.pop(name, None)
        self.modules.pop(name, None)
        if module is not None:
            try:
                await _call_hook(module, "shutdown", self.client)
            except Exception as exc:
                logger.warning("Plugin %s shutdown hook failed (%s)", name, type(exc).__name__)

    async def enable(self, name: str) -> bool:
        async with self._lifecycle_lock:
            self.discover()
            if name not in self.manifests:
                raise KeyError(name)
            if self.is_enabled(name) and name in self.modules:
                return False
            if self.client is None:
                raise PluginManagerError("Plugin manager is not initialized")
            if name in self.modules:
                await self._unload(name)
            await self._load(name)
            try:
                await self._persist(name, True)
            except Exception:
                await self._unload(name)
                raise
            self.enabled[name] = True
            return True

    async def disable(self, name: str) -> bool:
        async with self._lifecycle_lock:
            self.discover()
            if name not in self.manifests:
                raise KeyError(name)
            if not self.is_enabled(name) and name not in self.modules:
                return False
            if name in self.modules:
                await self._unload(name)
            try:
                await self._persist(name, False)
            except Exception:
                if name not in self.modules and self.client is not None:
                    try:
                        await self._load(name)
                    except PluginManagerError:
                        logger.critical("Could not restore plugin %s after its disable setting failed", name, exc_info=True)
                raise
            self.enabled[name] = False
            return True

    async def reload_plugin(self, name: str) -> bool:
        async with self._lifecycle_lock:
            self.discover()
            if name not in self.manifests:
                raise KeyError(name)
            if not self.is_enabled(name) or name not in self.modules:
                raise PluginManagerError("Enable the plugin before reloading it")
            await self._unload(name)
            try:
                await self._load(name, reload_module=True)
            except Exception:
                self.enabled[name] = False
                try:
                    await self._persist(name, False)
                except Exception:
                    logger.warning("Could not persist disabled state after plugin reload failure")
                raise
            return True

    async def initialize(self, client) -> int:
        """Load enabled built-ins before the bot starts receiving updates."""
        async with self._lifecycle_lock:
            self.client = client
            self.discover()
            await self.sync_enabled()
            loaded = 0
            for name in sorted(self.manifests):
                if not self.is_enabled(name):
                    continue
                try:
                    await self._load(name)
                    loaded += 1
                except PluginManagerError as exc:
                    logger.warning("Plugin %s was not started: %s", name, exc)
            return loaded

    async def unload_all(self) -> int:
        """Remove feature handlers and run shutdown hooks in reverse load order."""
        async with self._lifecycle_lock:
            count = 0
            for name in reversed(list(self.modules)):
                try:
                    await self._unload(name)
                    count += 1
                except PluginManagerError as exc:
                    logger.error("Could not fully stop plugin %s during shutdown: %s", name, exc)
            return count


plugin_manager = PluginManager()

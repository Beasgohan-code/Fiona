"""Prefix-free command state, persistence and shared command-filter helpers."""
import asyncio
import logging

logger = logging.getLogger(__name__)
_COMMANDS = set()


class PlainCommandControl:
    def __init__(self):
        self.enabled = True
        self._store = None
        self._lock = asyncio.Lock()

    async def initialize(self, store):
        self._store = store
        try:
            doc = await asyncio.wait_for(store.find_one({"_id": "plain_commands"}), timeout=8)
            self.enabled = bool(doc.get("enabled", True)) if doc else True
        except Exception:
            # Unknown state must not accidentally enable group triggers.
            self.enabled = False
            logger.warning("Unable to load prefix-free setting; keeping it off", exc_info=True)

    async def set_enabled(self, enabled):
        async with self._lock:
            if self._store is None:
                raise RuntimeError("Command controls are not ready")
            await asyncio.wait_for(self._store.update_one(
                {"_id": "plain_commands"}, {"$set": {"enabled": bool(enabled)}}, upsert=True
            ), timeout=8)
            self.enabled = bool(enabled)


plain_command_control = PlainCommandControl()


def register_commands(commands):
    if isinstance(commands, str):
        commands = (commands,)
    for command in commands or ():
        if isinstance(command, str) and command:
            _COMMANDS.add(command.casefold())


def is_registered_command(text):
    """Check a command name independently of the prefix-free setting."""
    parts = str(text or "").strip().split(maxsplit=1)
    if not parts:
        return False
    token = parts[0].split("@", 1)[0].casefold()
    return token in _COMMANDS


def is_plain_command(text):
    return plain_command_control.enabled and is_registered_command(text)


def controlled_filter(filters, original, commands, prefixes, case_sensitive):
    """Prefer the normal filter and evaluate the bare filter only while enabled."""
    normal = original(commands, prefixes=prefixes, case_sensitive=case_sensitive)
    bare = original(commands, prefixes="", case_sensitive=case_sensitive)

    async def matches(_filter, client, message):
        if await normal(client, message):
            return True
        if plain_command_control.enabled:
            return await bare(client, message)
        return False

    return filters.create(matches, "NyxaControlledCommandFilter")


def controlled_bare_filter(filters, original, commands, case_sensitive):
    """Respect the global switch even for explicitly prefixless filters."""
    bare = original(commands, prefixes="", case_sensitive=case_sensitive)

    async def matches(_filter, client, message):
        return plain_command_control.enabled and await bare(client, message)

    return filters.create(matches, "NyxaControlledBareCommandFilter")

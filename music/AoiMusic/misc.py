


import asyncio
import socket
import time


class _TrackedQueue(list):
    """List that schedules a durable snapshot whenever its shape changes."""

    def __init__(self, chat_id, owner, items=()):
        super().__init__(items)
        self.chat_id = chat_id
        self.owner = owner

    def _changed(self):
        self.owner._changed(self.chat_id)

    def append(self, value):
        super().append(value)
        self._changed()

    def extend(self, values):
        super().extend(values)
        self._changed()

    def insert(self, index, value):
        super().insert(index, value)
        self._changed()

    def pop(self, index=-1):
        value = super().pop(index)
        self._changed()
        return value

    def remove(self, value):
        super().remove(value)
        self._changed()

    def clear(self):
        super().clear()
        self._changed()

    def reverse(self):
        super().reverse()
        self._changed()

    def sort(self, *args, **kwargs):
        super().sort(*args, **kwargs)
        self._changed()

    def __setitem__(self, index, value):
        super().__setitem__(index, value)
        self._changed()

    def __delitem__(self, index):
        super().__delitem__(index)
        self._changed()

    def __iadd__(self, values):
        super().__iadd__(values)
        self._changed()
        return self

    def __imul__(self, value):
        super().__imul__(value)
        self._changed()
        return self


class _QueueMap(dict):
    """Dict-compatible queue store with coalesced persistence notifications."""

    def __init__(self):
        super().__init__()
        self._suspend_depth = 0

    def _changed(self, chat_id):
        if self._suspend_depth:
            return
        try:
            asyncio.get_running_loop()
            from AoiMusic.utils.stream.persistence import schedule_queue_persist

            schedule_queue_persist(chat_id)
            queue = dict.get(self, chat_id)
            if queue and len(queue) == 1:
                from AoiMusic.utils.autoplay import schedule_autoplay_prefetch

                schedule_autoplay_prefetch(chat_id)
        except RuntimeError:
            # Synchronous test/import paths have no event loop; runtime writes
            # happen inside handlers and are scheduled normally.
            return
        except Exception:
            # Persistence must not break the live playback path.
            return

    def __setitem__(self, chat_id, items):
        tracked = items if isinstance(items, _TrackedQueue) and items.owner is self else _TrackedQueue(chat_id, self, items or ())
        super().__setitem__(chat_id, tracked)
        self._changed(chat_id)

    def __delitem__(self, chat_id):
        super().__delitem__(chat_id)
        self._changed(chat_id)

    def pop(self, chat_id, *default):
        if chat_id not in self:
            if default:
                return default[0]
            raise KeyError(chat_id)
        value = super().pop(chat_id)
        self._changed(chat_id)
        return value

    def clear(self):
        chat_ids = list(self)
        super().clear()
        for chat_id in chat_ids:
            self._changed(chat_id)

    def restore_silently(self, chat_id, items):
        self._suspend_depth += 1
        try:
            self[chat_id] = items
        finally:
            self._suspend_depth -= 1


try:
    import heroku3
except ImportError:
    heroku3 = None
from pyrogram import filters

import config
from AoiMusic.core.mongo import pymongodb

from .logging import LOGGER

SUDOERS = filters.user()


HAPP = None
db = {}
_boot_ = time.time()


def is_heroku():
    return "heroku" in socket.getfqdn()


XCB = [
    "/",
    "@",
    ".",
    "com",
    ":",
    "git",
    "heroku",
    "push",
    str(config.HEROKU_API_KEY),
    "https",
    str(config.HEROKU_APP_NAME),
    "HEAD",
    "main",
]


def dbb():
    global db
    db = _QueueMap()
    LOGGER(__name__).info("Database Initialized.")


def sudo():
    global SUDOERS
    OWNER = config.OWNER_ID
    if not config.MONGO_DB_URI:
        for user_id in OWNER:
            SUDOERS.add(user_id)
    else:
        sudoersdb = pymongodb.sudoers
        try:
            sudoers = sudoersdb.find_one({"sudo": "sudo"})
            sudoers = [] if not sudoers else list(sudoers.get("sudoers", []))
            for user_id in OWNER:
                SUDOERS.add(user_id)
                if user_id not in sudoers:
                    sudoers.append(user_id)
                    sudoersdb.update_one(
                        {"sudo": "sudo"},
                        {"$set": {"sudoers": sudoers}},
                        upsert=True,
                    )
            if sudoers:
                for x in sudoers:
                    SUDOERS.add(x)
        except Exception:
            # Fail closed: a Mongo outage at boot must not crash-loop the bot.
            # Continue with OWNER_ID-only sudo rights until the next restart.
            LOGGER(__name__).critical(
                "Could not load sudoers from Mongo; continuing with OWNER_ID only."
            )
            for user_id in OWNER:
                SUDOERS.add(user_id)
    LOGGER(__name__).info("Sudoers Loaded.")


def heroku():
    global HAPP
    if is_heroku() and heroku3 is not None:
        if config.HEROKU_API_KEY and config.HEROKU_APP_NAME:
            try:
                Heroku = heroku3.from_key(config.HEROKU_API_KEY)
                HAPP = Heroku.app(config.HEROKU_APP_NAME)
                LOGGER(__name__).info("Heroku App Configured")
            except Exception:
                LOGGER(__name__).warning(
                    "Please make sure your Heroku API Key and Your App name are configured correctly in the heroku."
                )

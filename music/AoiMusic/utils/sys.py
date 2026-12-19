

import time

import psutil

from AoiMusic.misc import _boot_

from .formatters import get_readable_time


async def bot_sys_stats():
    """Collect the status card's metrics without blocking the bot's event loop."""
    bot_uptime = int(time.time() - _boot_)
    UP = f"{get_readable_time(bot_uptime)}"
    # A timed psutil sample blocks the caller (and Pyrogram's shared loop) for
    # half a second. The non-blocking sample reports usage since the last call.
    CPU = f"{psutil.cpu_percent(interval=None)}%"
    RAM = f"{psutil.virtual_memory().percent}%"
    DISK = f"{psutil.disk_usage('/').percent}%"
    return UP, CPU, RAM, DISK

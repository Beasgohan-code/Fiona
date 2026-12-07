from aoiwaifu.unit.rich_ui import (
    premium_text,
    rich_card,
    rich_table,
    reply_notice,
)
from aoiwaifu.unit.aoi_lang import get_user_lang, get_chat_lang, get_effective_lang, set_user_lang, set_chat_lang, has_user_set_lang, t, tr
import time
from pyrogram import filters, enums
from telegram import Update
from telegram.ext import CommandHandler, CallbackContext
from aoiwaifu import app, application, sudo_users, OWNER_ID


START_TIME_PING = time.time()

def _format_uptime():
    sec = int(time.time() - START_TIME_PING)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}h {m}m {s}s"


def _process_stats():
    """(rss_mb, cpu_percent, threads) for the bot process, or None if psutil is missing."""
    try:
        import os
        import psutil
    except Exception:
        return None
    try:
        proc = psutil.Process(os.getpid())
        rss_mb = proc.memory_info().rss / (1024 * 1024)
        try:
            cpu = proc.cpu_percent(interval=None)  # non-blocking; vs since-last-call
        except Exception:
            cpu = None
        return rss_mb, cpu, proc.num_threads()
    except Exception:
        return None


def _health_rows(elapsed_ms: float) -> list[tuple[str, str]]:
    rows = [
        ("Telegram response", f"<code>{elapsed_ms:.2f} ms</code>"),
        ("Process uptime", f"<code>{_format_uptime()}</code>"),
    ]
    stats = _process_stats()
    if stats:
        rss_mb, cpu, threads = stats
        rows.append(("Memory (RSS)", f"<code>{rss_mb:,.1f} MB</code>"))
        if cpu is not None:
            rows.append(("CPU (process)", f"<code>{cpu:.1f}%</code>"))
        rows.append(("Threads", f"<code>{threads}</code>"))
    rows.append(("Bot status", "<b>Online</b>"))
    return rows


def _health_card(elapsed_ms: float) -> str:
    return rich_card(
        "Nyxa service health",
        rich_table(("CHECK", "RESULT"), _health_rows(elapsed_ms)),
        "📶",
    )

@app.on_message(filters.command("ping"))
async def pyro_ping(client, message):
    lang = await get_effective_lang(message)
    start_time = time.time()
    msg = await reply_notice(message, tr("🌸 <i>Pinging Nyxa servers...</i>", lang), parse_mode=enums.ParseMode.HTML)
    elapsed_time = round((time.time() - start_time) * 1000, 2)
    response_text = _health_card(elapsed_time)
    await msg.edit_text(premium_text(tr(response_text, lang)), parse_mode=enums.ParseMode.HTML)

async def ping(update: Update, context: CallbackContext) -> None:
    lang = await get_effective_lang(update)
    start_time = time.time()
    message = await reply_notice(update.message, tr("🌸 <i>Pinging Nyxa servers...</i>", lang), parse_mode="HTML")
    elapsed_time = round((time.time() - start_time) * 1000, 2)
    response_text = _health_card(elapsed_time)
    await message.edit_text(premium_text(tr(response_text, lang)), parse_mode="HTML")

application.add_handler(CommandHandler("ping", ping))

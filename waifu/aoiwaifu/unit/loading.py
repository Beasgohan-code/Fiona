"""Summon-bot-style loading sequence: ⏳ → ⚡ → 🚀, then it deletes itself.

Summon-bot flashes "⏳ Loading…", edits it to "⚡ Connecting…", then "🚀
Ready!" right before the real card lands. This module ports that beat to
Fiona, using the bot's premium emoji pipeline and summon-style bold glyphs.

Contract: best effort. Every step is optional — a failure to send/edit/
delete never raises, because a cosmetic animation must never break the
actual command reply behind it.
"""

import asyncio

try:  # rich_ui pulls in pyrogram; degrade to plain text if unavailable (tests, standalone)
    from aoiwaifu.unit.rich_ui import premium_text
except Exception:  # pragma: no cover - import-safety fallback
    def premium_text(text):
        return text

def _html_parse_mode():
    """ParseMode.HTML when pyrogram is importable, else None (tests, standalone)."""
    try:
        from pyrogram.enums import ParseMode
        return ParseMode.HTML
    except Exception:
        return None


LOADING_STEPS = (
    "⏳ <b>𝖫𝗈𝖺𝖽𝗂𝗇𝗀…</b>",
    "⚡ <b>𝖢𝗈𝗇𝗇𝖾𝖼𝗍𝗂𝗇𝗀…</b>",
    "🚀 <b>𝖱𝖾𝖺𝖽𝗒!</b>",
)

_STEP_DELAY = 0.3
_HOLD = 0.2


async def loading_sequence(message, *, delays=None):
    """Play the loading steps, then delete the message. Never raises."""
    pm = _html_parse_mode()
    rich = {"parse_mode": pm} if pm is not None else {}
    try:
        handle = await message.reply_text(premium_text(LOADING_STEPS[0]), **rich)
    except Exception:
        return None
    for index, step in enumerate(LOADING_STEPS[1:], start=1):
        if delays is not None and index - 1 < len(delays):
            pause = max(0.0, float(delays[index - 1]))
        else:
            pause = _STEP_DELAY
        await asyncio.sleep(pause)
        try:
            await handle.edit_text(premium_text(step), **rich)
        except Exception:
            break
    await asyncio.sleep(_HOLD)
    try:
        await handle.delete()
    except Exception:
        pass
    return handle

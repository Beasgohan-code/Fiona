"""Startup notice delivery for the configured Waifu bot owner."""

import logging
import os

import requests

from aoiwaifu import TOKEN, OWNER_ID, WAIFU_START_IMAGE

logger = logging.getLogger(__name__)
CHAT_ID = OWNER_ID
BOT_NAME = "Nyxa"
IMAGE_URL = WAIFU_START_IMAGE


def _check_telegram_response(response):
    response.raise_for_status()
    try:
        payload = response.json()
    except (AttributeError, ValueError):
        payload = None
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(str(payload.get("description") or "Telegram rejected the request"))
    return response


def send_start_message():
    """DM the owner that startup completed; use a text fallback if art fails."""
    try:
        owner_id = int(CHAT_ID or 0)
    except (TypeError, ValueError):
        owner_id = 0
    if owner_id <= 0:
        logger.warning("Startup notice skipped: OWNER_ID is not configured.")
        return False
    if not TOKEN:
        logger.warning("Startup notice skipped: bot token is not configured.")
        return False

    base_url = f"https://api.telegram.org/bot{TOKEN}/"
    caption = (
        "🌸 <b>Nyxa is now online and operational!</b>\n\n"
        f"👑 <b>Owner ID:</b> <code>{owner_id}</code>\n"
        "🚀 <b>Status:</b> All modules loaded successfully!"
    )
    payload = {"chat_id": owner_id, "caption": caption, "parse_mode": "HTML"}

    photo_error = None
    if IMAGE_URL and (os.path.isfile(IMAGE_URL) or str(IMAGE_URL).startswith(("http://", "https://"))):
        try:
            if os.path.isfile(IMAGE_URL):
                with open(IMAGE_URL, "rb") as image_file:
                    response = requests.post(
                        base_url + "sendPhoto",
                        data=payload,
                        files={"photo": image_file},
                        timeout=20,
                    )
                    _check_telegram_response(response)
            else:
                response = requests.post(
                    base_url + "sendPhoto",
                    json={**payload, "photo": IMAGE_URL},
                    timeout=20,
                )
                _check_telegram_response(response)
            logger.info("Startup notice photo sent to owner %s.", owner_id)
            return True
        except Exception as exc:  # best-effort notification; startup must continue
            photo_error = exc
            logger.warning(
                "Startup photo notice failed for owner %s (%s); trying text.",
                owner_id,
                type(exc).__name__,
            )
    else:
        logger.warning("Startup artwork is missing or is not an HTTP(S) URL; trying text notice.")

    try:
        response = requests.post(
            base_url + "sendMessage",
            json={"chat_id": owner_id, "text": caption, "parse_mode": "HTML"},
            timeout=20,
        )
        _check_telegram_response(response)
        logger.info("Startup text notice sent to owner %s.", owner_id)
        return True
    except Exception as exc:  # best effort; never abort bot startup
        if photo_error is not None:
            logger.warning(
                "Startup notice could not be delivered to owner %s (photo: %s, text: %s).",
                owner_id,
                type(photo_error).__name__,
                type(exc).__name__,
            )
        else:
            logger.warning(
                "Startup text notice failed for owner %s (%s).",
                owner_id,
                type(exc).__name__,
            )
        return False

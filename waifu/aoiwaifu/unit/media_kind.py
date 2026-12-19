"""Classify character/media URLs by file extension.

Video characters, including AMV and Cinematic, store video files in their media fields,
so every card that shows a character must know whether to send a photo, a GIF
animation or a video. Pure stdlib module — no I/O, safe to unit-test.
"""

import os
from urllib.parse import urlparse

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp"}
GIF_EXTENSIONS = {".gif"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".mkv", ".m4v"}


def media_kind(url) -> str | None:
    """Return 'photo' | 'gif' | 'video' for a media URL, else None (unknown)."""
    raw = str(url or "").strip()
    if not raw:
        return None
    if "://" in raw:
        path = urlparse(raw).path
    else:
        path = raw.split("?", 1)[0].split("#", 1)[0]
    suffix = os.path.splitext(path)[1].lower()
    if suffix in PHOTO_EXTENSIONS:
        return "photo"
    if suffix in GIF_EXTENSIONS:
        return "gif"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    return None

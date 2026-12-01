"""Clean minimal card kit for group-management replies.

Design bar agreed with the maintainer: airier, cleaner cards — fewer
buttons, short label · value lines, no divider rules, one accent glyph.
Pure stdlib (html only) so the helpers are trivially unit-testable and
safe to import anywhere.
"""

from __future__ import annotations

import html

_ON = "ᴏɴ"
_OFF = "ᴏғғ"


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""))


def pill(state: object) -> str:
    """Consistent on/off state pill used across every toggle surface."""
    return _ON if bool(state) else _OFF


def kv(label: object, value: object) -> str:
    """One 'Label · value' line for stat/setting blocks."""
    return f"<b>{esc(label)}</b> · <code>{esc(value)}</code>"


def card(title: object, icon: str, lines) -> str:
    """A minimal card: single bold heading over an airy blockquote body."""
    body = "\n".join(str(line) for line in lines if str(line).strip())
    heading = f"<b>{esc(icon)} {esc(title)}</b>".strip()
    if not body:
        return heading
    return f"{heading}\n<blockquote>{body}</blockquote>"


_NOTICE_GLYPHS = {"ok": "✔", "warn": "⚠", "info": "•", "err": "✗"}


def notice(text: object, kind: str = "ok") -> str:
    """One-line compact notice — the workhorse for command confirmations."""
    glyph = _NOTICE_GLYPHS.get(kind, "•")
    return f"{glyph} {text}"


def notice_block(text: object, kind: str = "ok") -> str:
    """notice() wrapped in a callout blockquote for emphasis."""
    return f"<blockquote>{notice(text, kind)}</blockquote>"

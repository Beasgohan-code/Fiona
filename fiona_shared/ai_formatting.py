"""Render untrusted model Markdown as safe Telegram rich HTML and readable text."""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser

from markdown_it import MarkdownIt

# Raw provider HTML is always text. Do not let model-generated images trigger
# remote media requests or turn into image-only messages.
_MARKDOWN = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table")


def _image_as_text(renderer, tokens, index, options, env):
    token = tokens[index]
    label = token.content or "image"
    return html.escape(label)


_MARKDOWN.add_render_rule("image", _image_as_text)


def render_ai_markdown(text: str) -> str:
    """Return structured HTML generated from Markdown, never raw model HTML."""
    return _MARKDOWN.render(str(text or "").encode("utf-8", "replace").decode("utf-8"))


class _PlainHTML(HTMLParser):
    """Convert our generated HTML into a readable, non-HTML fallback."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._row_cells = 0
        self._links: list[str] = []
        self._content_depth = 0
        self._lists: list[int | None] = []

    def _newline(self):
        if self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "li", "th", "td"}:
            self._content_depth += 1
        if tag in {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "tr", "ul", "ol", "hr"}:
            self._newline()
        if tag in {"ul", "ol"}:
            start = dict(attrs).get("start", "1")
            self._lists.append(int(start) if tag == "ol" and str(start).isdigit() else (1 if tag == "ol" else None))
        if tag == "li":
            self._newline()
            if self._lists and self._lists[-1] is not None:
                self.parts.append(f"{self._lists[-1]}. ")
                self._lists[-1] += 1
            else:
                self.parts.append("• ")
        if tag == "tr":
            self._row_cells = 0
        if tag in {"th", "td"}:
            if self._row_cells:
                self.parts.append(" | ")
            self._row_cells += 1
        if tag == "br":
            self.parts.append("\n")
        if tag == "a":
            href = dict(attrs).get("href", "")
            self._links.append(href if href.startswith(("https://", "http://")) else "")

    def handle_endtag(self, tag):
        if tag in {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "li", "th", "td"}:
            self._content_depth = max(0, self._content_depth - 1)
        if tag in {"ul", "ol"} and self._lists:
            self._lists.pop()
        if tag == "a" and self._links:
            href = self._links.pop()
            if href:
                self.parts.append(f" ({href})")
        if tag in {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "tr", "li", "hr"}:
            self._newline()

    def handle_data(self, data):
        if self._content_depth or data.strip():
            self.parts.append(data)


def plain_ai_reply(rich_html: str) -> str:
    parser = _PlainHTML()
    parser.feed(rich_html)
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


def split_telegram_text(text: str, limit: int = 4000) -> list[str]:
    """Split losslessly near a line/word boundary within a UTF-16 budget."""
    if limit < 2:
        raise ValueError("limit must be at least 2 UTF-16 units")
    chunks = []
    start = 0
    while start < len(text):
        end, units = start, 0
        while end < len(text):
            size = 2 if ord(text[end]) > 0xFFFF else 1
            if units + size > limit:
                break
            units += size
            end += 1
        if end < len(text):
            # Prefer a natural break late in the chunk, without discarding it.
            floor = start + (end - start) * 3 // 4
            newline = text.rfind("\n", floor, end)
            space = text.rfind(" ", floor, end)
            boundary = newline if newline >= floor else space
            if boundary >= floor:
                end = boundary + 1
        chunks.append(text[start:end])
        start = end
    return chunks


def premiumize_ai_html(value: str, keys, pick_id, *, max_emoji: int = 80) -> str:
    """Wrap supported visible emoji only; preserve HTML attributes and code.

    Input is escaped text or HTML produced by render_ai_markdown, never raw
    provider HTML. Only digit IDs from the bot's own emoji registry are used.
    """
    keys = sorted((k for k in keys if k), key=len, reverse=True)
    if not keys:
        return value
    pattern = re.compile("(?:" + "|".join(re.escape(k) for k in keys) + r")(?:\ufe0f)?")
    fragments = re.split(r"(<[^>]*>)", value)
    code_depth = 0
    used = 0
    for i, fragment in enumerate(fragments):
        if i % 2:
            tag = re.match(r"<\s*(/?)\s*(code|pre)\b", fragment, re.I)
            if tag:
                code_depth = max(0, code_depth + (-1 if tag.group(1) else 1))
            continue
        if code_depth:
            continue
        def replace(match):
            nonlocal used
            if used >= max_emoji:
                return match.group()
            # Don't turn a component of an unmapped composed emoji into a
            # separate custom emoji (skin tones and ZWJ sequences included).
            before = fragment[match.start() - 1:match.start()]
            after = fragment[match.end():match.end() + 1]
            if before == "\u200d" or after == "\u200d" or (after and 0x1F3FB <= ord(after) <= 0x1F3FF):
                return match.group()
            emoji_id = str(pick_id(match.group()) or "")
            if not emoji_id.isascii() or not emoji_id.isdigit():
                return match.group()
            used += 1
            return f'<tg-emoji emoji-id="{emoji_id}">{match.group()}</tg-emoji>'
        fragments[i] = pattern.sub(replace, fragment)
    return "".join(fragments)

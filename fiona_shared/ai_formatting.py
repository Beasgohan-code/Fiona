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


def split_telegram_text(text: str, limit: int = 3500) -> list[str]:
    """Split without breaking Unicode characters or exceeding UTF-16 limits."""
    chunks, current, units = [], [], 0
    for ch in text:
        size = 2 if ord(ch) > 0xFFFF else 1
        if units + size > limit:
            chunks.append("".join(current))
            current, units = [], 0
        current.append(ch)
        units += size
    if current:
        chunks.append("".join(current))
    return chunks

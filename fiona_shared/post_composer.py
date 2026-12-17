"""Validation for the private, confirmation-based Telegram post composer."""
from urllib.parse import urlsplit


def parse_buttons(text):
    """Parse one button per line: row | label | url/copy | value | color."""
    if text.strip().casefold() in {'none', 'skip'}:
        return []
    rows = [[] for _ in range(5)]
    lines = text.splitlines()
    if not 1 <= len(lines) <= 12:
        raise ValueError('Use 1–12 buttons, one per line.')
    for line in lines:
        parts = [part.strip() for part in line.split('|')]
        if len(parts) != 5:
            raise ValueError('Each line needs row | label | url/copy | value | color.')
        row, label, kind, value, color = parts
        kind, color = kind.casefold(), color.casefold()
        if row not in {'1', '2', '3', '4', '5'} or not 1 <= len(label) <= 64:
            raise ValueError('Rows are 1–5; labels must be 1–64 characters.')
        if color not in {'default', 'blue', 'green', 'red'}:
            raise ValueError('Color must be default, blue, green, or red.')
        if kind == 'url':
            try:
                url = urlsplit(value)
                valid = (url.scheme.lower() in {'https', 'http'} and bool(url.hostname)
                         and not url.username and not url.password and len(value) <= 2048
                         and not any(ord(c) < 33 or ord(c) == 127 for c in value))
                # Access port to reject malformed ports.
                _ = url.port
            except ValueError:
                valid = False
            if not valid:
                raise ValueError('Use a valid http(s) URL, including https://t.me/... for Telegram links.')
        elif kind == 'copy':
            if not 1 <= len(value) <= 256:
                raise ValueError('Copy text must contain 1–256 characters.')
        else:
            raise ValueError('Button type must be url or copy.')
        bucket = rows[int(row) - 1]
        if len(bucket) >= 4:
            raise ValueError('At most four buttons per row.')
        bucket.append((label, kind, value, color))
    return [row for row in rows if row]

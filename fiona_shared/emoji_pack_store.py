"""Bounded local storage for owner-imported Telegram custom emoji packs."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

PACK_RE = re.compile(r'^(?:https://t\.me/addemoji/)?([A-Za-z0-9_]{1,64})/?$', re.I)
MAX_PACKS = 50
MAX_ENTRIES = 200
MAX_BYTES = 2 * 1024 * 1024


def pack_name(value):
    match = PACK_RE.fullmatch(str(value or '').strip())
    return match.group(1) if match else None


def storage_path():
    return Path(os.environ.get('PREMIUM_EMOJI_PACKS_FILE') or Path(__file__).resolve().parents[1] / 'runtime_data' / 'emoji_packs.json')


def normalize_emoji(value):
    return str(value or '').replace('\ufe0f', '')


def valid_glyph(value):
    value = normalize_emoji(value)
    if not 0 < len(value) <= 16:
        return False
    def allowed(char):
        cp = ord(char)
        return (0x1f000 <= cp <= 0x1faff or 0x2100 <= cp <= 0x2bff
                or cp in {0xa9, 0xae, 0x200d, 0x20e3} or 0xfe00 <= cp <= 0xfe0f
                or 0xe0020 <= cp <= 0xe007f or (char in '#*0123456789' and '\u20e3' in value))
    return (all(allowed(c) for c in value)
            and any(0x1f000 <= ord(c) <= 0x1faff or 0x2100 <= ord(c) <= 0x2bff or ord(c) in {0xa9, 0xae, 0x20e3} for c in value))


def validate_packs(data):
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('packs'), dict):
        raise ValueError('Invalid emoji pack file')
    packs = data['packs']
    if len(packs) > MAX_PACKS:
        raise ValueError('Too many packs')
    clean = {}
    for name, entries in packs.items():
        if not isinstance(name, str) or pack_name(name) != name or '/' in name or not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
            raise ValueError('Invalid stored pack')
        out = []
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError('Invalid stored emoji')
            emoji_id = item.get('id')
            glyph = item.get('emoji')
            if not isinstance(emoji_id, str) or not emoji_id.isascii() or not emoji_id.isdigit() or not 1 <= int(emoji_id) < 2**63:
                raise ValueError('Invalid emoji ID')
            if glyph is not None and (not isinstance(glyph, str) or not valid_glyph(glyph)):
                raise ValueError('Invalid emoji fallback')
            out.append({'id': emoji_id, 'emoji': normalize_emoji(glyph) if glyph else None})
        clean[name] = out
    return {'version': 1, 'packs': clean}


def load_packs(path=None):
    path = Path(path) if path is not None else storage_path()
    try:
        with path.open('rb') as handle:
            content = handle.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return {'version': 1, 'packs': {}}
    if len(content) > MAX_BYTES:
        raise ValueError('Emoji pack file too large')
    return validate_packs(json.loads(content))


def save_pack(name, entries, path=None):
    path = Path(path) if path is not None else storage_path()
    data = load_packs(path)
    data['packs'][name] = entries
    data = validate_packs(data)
    encoded = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    if len(encoded) > MAX_BYTES:
        raise ValueError('Emoji pack file too large')
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, prefix='.emoji-packs-', delete=False) as handle:
            temporary = handle.name
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary)
    return data


def glyph_mapping(data):
    mapping = {}
    for entries in data['packs'].values():
        for item in entries:
            if item['emoji']:
                mapping.setdefault(item['emoji'], item['id'])
    return mapping


def extract_pack(result):
    kind = getattr(getattr(result, 'sticker_type', None), 'value', getattr(result, 'sticker_type', None))
    if str(kind or '').casefold() != 'custom_emoji':
        raise ValueError('This is not a custom emoji pack.')
    stickers = getattr(result, 'stickers', None)
    if not stickers or len(stickers) > MAX_ENTRIES:
        raise ValueError('The pack is empty or exceeds the 200 emoji limit.')
    entries, seen = [], set()
    for sticker in stickers:
        emoji_id = getattr(sticker, 'custom_emoji_id', None)
        emoji_id = str(emoji_id) if emoji_id is not None else ''
        if not emoji_id.isascii() or not emoji_id.isdigit() or not 1 <= int(emoji_id) < 2**63:
            raise ValueError('Telegram did not return an ID for every emoji.')
        if emoji_id in seen:
            continue
        seen.add(emoji_id)
        glyph = normalize_emoji(getattr(sticker, 'emoji', None))
        entries.append({'id': emoji_id, 'emoji': glyph if valid_glyph(glyph) else None})
    return entries

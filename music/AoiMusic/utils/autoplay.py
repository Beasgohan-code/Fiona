"""
Autoplay & Relative Suggestions - picks related songs when the queue is about to end or becomes empty.

How the related songs are chosen
--------------------------------
1. YouTube "Mix" (RD<video_id>) of the song that is playing / just finished
   -> YouTube's own "related songs" list (best source).
2. Smart searches built from the artist / movie parts of the title
   (e.g. "Song | Movie | Artist" -> "Artist song", "Movie song").
3. A few trending fallback searches (last resort).
"""

import asyncio
import logging
import random
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

from py_yt import VideosSearch

import config
from AoiMusic.misc import db
from AoiMusic.utils.database import is_autoplay
from AoiMusic.utils.formatters import seconds_to_min
from AoiMusic.utils.stream.queue import put_queue

try:  # py_yt already depends on httpx
    import httpx
except Exception:  # pragma: no cover
    httpx = None
try:
    import aiohttp
except Exception:  # pragma: no cover
    aiohttp = None

LOGGER = logging.getLogger("AoiMusic.autoplay")

# (all key words of a title, key words of the "song name" part if it can be guessed)
Sig = Tuple[frozenset, frozenset]

autoplay_history: Dict[int, List[str]] = {}  # video ids played / suggested, per chat
autoplay_titles: Dict[int, List[Sig]] = {}   # title signatures, catches re-uploads of a song
relative_suggestions_cache: Dict[str, dict] = {}  # vidid -> track details dict
_autoplay_prefetch_tasks: Dict[int, asyncio.Task] = {}

_NON_YT_IDS = ("telegram", "soundcloud", "index_")
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_AUTOPLAY_QUEUE_BY = "🔄 ᴀᴜᴛᴏᴘʟᴀʏ (sᴜɢɢᴇsᴛᴇᴅ)"


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def _cfg(name: str, default):
    return getattr(config, name, default)


_API_SEARCH_DISABLED = False  # module-level: flipped when /v1/search answers 404


def _api_cfg() -> tuple[str, str]:
    url = (getattr(config, "MEDIA_API_URL", "") or "").strip()
    key = (getattr(config, "MEDIA_API_KEY", "") or "").strip()
    return url, key


def _api_headers(key: str) -> dict:
    headers = {"accept": "application/json"}
    if key:
        headers["x-api-key"] = key
    return headers


async def _api_search_candidates(query: str, source: str = "search", qbonus: float = 0.0, limit: int = 12) -> List[dict]:
    """Search candidates through the same media API that powers /play.

    py_yt and raw YouTube scraping are unreliable from datacenter IPs — the
    bot already resolves /play through the media API, so autoplay discovery
    goes through it too. Falls back to py_yt in _search when this yields
    nothing."""
    global _API_SEARCH_DISABLED
    url, key = _api_cfg()
    if _API_SEARCH_DISABLED or not (url and aiohttp is not None):
        return []
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=8)
        ) as session:
            async with session.post(
                f"{url.rstrip('/')}/v1/search",
                json={"q": query, "limit": limit},
                headers=_api_headers(key),
            ) as resp:
                if resp.status == 404:
                    _API_SEARCH_DISABLED = True
                    LOGGER.warning("autoplay: media API /v1/search answered 404; discovery falls back to py_yt for the rest of this process")
                    return []
                if resp.status != 200:
                    LOGGER.warning("autoplay: media API /v1/search HTTP %s for %r", resp.status, query[:60])
                    return []
                payload = await resp.json(content_type=None)
    except Exception as exc:
        LOGGER.warning("autoplay: media API search failed for %r (%s: %s)", query[:60], type(exc).__name__, exc)
        return []
    out: List[dict] = []
    for rank, item in enumerate((payload or {}).get("results") or []):
        if not isinstance(item, dict):
            continue
        vidid = item.get("id")
        try:
            dur_min = seconds_to_min(int(item.get("duration") or 0))
        except Exception:
            dur_min = None
        cand = _make_candidate(
            vidid,
            item.get("title"),
            dur_min,
            source,
            rank,
            thumb=item.get("thumbnail") or (f"https://i.ytimg.com/vi/{vidid}/hqdefault.jpg" if vidid else None),
            channel=item.get("channel") or item.get("uploader") or "",
            qbonus=qbonus,
        )
        if cand:
            out.append(cand)
    return out


async def _fetch_mix_via_api(vidid: str, limit: int = 20) -> List[dict]:
    """Enumerate the radio/mix for a video through the media API.

    /v1/playlist/info (and /v1/playlist/items for pagination) already holds a
    signed-in session server-side and walks mixes (RD…) too. Items missing
    title or duration cannot be scored and are dropped — the smart-search
    path still fills the pool with fully-formed candidates."""
    url, key = _api_cfg()
    if not (url and aiohttp is not None):
        return []
    ids: List[dict] = []
    cursor = None
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=20)
        ) as session:
            while len(ids) < limit:
                if cursor:
                    payload = {"cursor": cursor, "limit": min(50, limit - len(ids))}
                    path = "/v1/playlist/items"
                else:
                    payload = {"id": f"RD{vidid}", "limit": min(50, limit)}
                    path = "/v1/playlist/info"
                async with session.post(
                    url.rstrip("/") + path,
                    json=payload,
                    headers=_api_headers(key),
                ) as resp:
                    if resp.status != 200:
                        LOGGER.debug("autoplay: mix API %s answered %s", path, resp.status)
                        break
                    data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    break
                for item in data.get("videos") or data.get("items") or []:
                    if isinstance(item, dict) and item.get("available", True):
                        ids.append(item)
                pg = data.get("pagination") or {}
                cursor = pg.get("next_cursor")
                if not (cursor and pg.get("has_more")):
                    break
    except Exception as exc:
        LOGGER.warning("autoplay: mix API failed for RD%s (%s: %s)", vidid, type(exc).__name__, exc)
        return []
    out: List[dict] = []
    for rank, item in enumerate(ids[:limit]):
        vid = item.get("id")
        title = item.get("title")
        try:
            dur_min = seconds_to_min(int(item.get("duration") or 0))
        except Exception:
            dur_min = None
        cand = _make_candidate(
            vid,
            title,
            dur_min,
            "mix",
            rank,
            thumb=item.get("thumbnail") or (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else None),
            channel=item.get("channel") or item.get("uploader") or "",
        )
        if cand:
            out.append(cand)
    return out


def _limits() -> Tuple[int, int]:
    """(min_seconds, max_seconds) allowed for an autoplay song."""
    try:
        lo = int(_cfg("AUTOPLAY_MIN_DURATION", 60))
        hi = int(_cfg("AUTOPLAY_MAX_DURATION", 600))
        limit = int(_cfg("DURATION_LIMIT", 0) or 0)
    except Exception:
        lo, hi, limit = 60, 600, 0
    if limit > 0:
        hi = min(hi, limit)
    if lo >= hi:
        lo = 0
    return lo, hi


def _history_size() -> int:
    try:
        return max(5, int(_cfg("AUTOPLAY_HISTORY_SIZE", 40)))
    except Exception:
        return 40


def _fallback_queries() -> List[str]:
    custom = _cfg("AUTOPLAY_FALLBACK_QUERIES", None)
    if custom:
        return [str(q) for q in custom]
    year = datetime.now().year
    return [
        f"new hindi song {year}",
        "bollywood hit song",
        "romantic hindi song",
        "latest bollywood song",
    ]


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #
def _time_to_sec(time_str: str) -> int:
    if not time_str or str(time_str).lower() == "none":
        return 0
    try:
        return sum(
            int(x) * (60**i)
            for i, x in enumerate(reversed(str(time_str).strip().split(":")))
        )
    except Exception:
        return 0


_BRACKET_RE = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_BRACKET_EXTRA_RE = re.compile(
    r"[\(\[\{]\s*(?:from|ost|feat\.?|ft\.?|featuring|with|prod\.?)\s*[:\-]?\s*[\"“”']?"
    r"([^\)\]\}\"“”]+)",
    re.IGNORECASE,
)
_SEPARATOR_RE = re.compile(r"\s*[|•·~]\s*|\s+[-–—]\s+|:\s+|\s+/\s+")
_PIPE_RE = re.compile(r"[|•·]")
_YEAR_RE = re.compile(r"^(?:19|20)\d\d$")
_URL_RE = re.compile(r"(?i)^\s*(?:https?://|www\.)")
_VIDEO_JUNK_RE = re.compile(
    r"\b(?:official|music|lyrics?|lyrical|full|videos?|audio|song|hd|4k|1080p|hq|"
    r"remastered|visuali[sz]er)\b",
    re.IGNORECASE,
)

_IGNORE_TOKENS = frozenset(
    (
        "official music video videos audio song songs full lyrics lyric lyrical hd 4k 1080p hq "
        "remastered remaster visualizer visualiser version new latest hindi english punjabi "
        "haryanvi bhojpuri tamil telugu "
        "slowed reverb remix cover instrumental nightcore acoustic unplugged reprise lofi 8d dj "
        "the an of and in on to from by with for ft feat featuring prod vs"
    ).split()
)
_FLAVOUR_TOKENS = frozenset(
    "slowed reverb remix cover instrumental nightcore acoustic unplugged reprise lofi 8d dj".split()
)

_BLOCKED_TITLE_RE = re.compile(
    r"\b(?:"
    r"jukebox|juke\s*box|non[\s-]?stop|playlist|mash[\s-]?ups?|mega\s*mix|mix(?:tape)?|"
    r"songs|hits|collection|compilation|top\s*\d+|best\s+of|greatest\s+hits|"
    r"\d+\s*(?:hours?|hrs?)|24\s*/\s*7|live\s*stream(?:ing)?|"
    r"karaoke|ringtone|whatsapp\s+status|shorts|"
    r"podcast|interview|reaction|reacts?|review|trailer|teaser|"
    r"full\s+(?:album|movie)|audiobook|tutorial|episode"
    r")\b",
    re.IGNORECASE,
)

_EXCLUDE = "-jukebox -nonstop -mashup -playlist"


def _normalize(text) -> str:
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = re.sub(r"(?i)\blo[\s-]?fi\b", "lofi", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokenize(text: str) -> List[str]:
    out: List[str] = []
    cur: List[str] = []
    for ch in text.lower():
        if ch.isalnum() or unicodedata.category(ch).startswith("M"):
            cur.append(ch)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out


def _key_tokens(text: str) -> frozenset:
    out = []
    for tok in _tokenize(_normalize(text)):
        if tok in _IGNORE_TOKENS or _YEAR_RE.match(tok):
            continue
        if len(tok) == 1 and tok.isascii() and tok.isalpha():
            continue
        out.append(tok)
    return frozenset(out)


def _flavour(title: str) -> frozenset:
    return frozenset(_tokenize(_normalize(title))) & _FLAVOUR_TOKENS


def _segments(title: str) -> Tuple[List[str], List[str]]:
    text = _normalize(title)
    extras = [m.group(1).strip(" \"'“”") for m in _BRACKET_EXTRA_RE.finditer(text)]
    main = _BRACKET_RE.sub(" ", text)
    segs = [s.strip() for s in _SEPARATOR_RE.split(main)]
    return segs, extras


def _signature(title: str) -> Sig:
    tokens = _key_tokens(title)
    segs = [s for s in _segments(title)[0] if _key_tokens(s)]
    name: frozenset = frozenset()
    if len(segs) >= 2 and (len(segs) >= 3 or _PIPE_RE.search(title or "")):
        name = _key_tokens(segs[0])
    return tokens, name


def _distinctive(words: frozenset) -> bool:
    return len(words) >= 2 or any(len(w) >= 5 for w in words)


def _same_song(a: Sig, b: Sig) -> bool:
    ta, na = a
    tb, nb = b
    if not ta or not tb:
        return False
    common = ta & tb
    if not common:
        return False
    if len(common) / len(ta | tb) >= 0.7:
        return True
    if len(common) / min(len(ta), len(tb)) >= 0.85 and _distinctive(common):
        return True
    if na and na <= tb and _distinctive(na):
        return True
    if nb and nb <= ta and _distinctive(nb):
        return True
    return False


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #
def record_played_track(chat_id: int, vidid: str, title: Optional[str] = None):
    size = _history_size()
    if vidid and vidid not in _NON_YT_IDS:
        hist = autoplay_history.setdefault(chat_id, [])
        if vidid not in hist:
            hist.append(vidid)
        del hist[:-size]
    if title and not _URL_RE.match(str(title)):
        sig = _signature(str(title))
        if sig[0]:
            titles = autoplay_titles.setdefault(chat_id, [])
            if sig not in titles:
                titles.append(sig)
            del titles[:-size]


# --------------------------------------------------------------------------- #
# Candidates: filtering + scoring
# --------------------------------------------------------------------------- #
@dataclass
class _Ctx:
    sig: Sig
    flavour: frozenset
    seen: Set[str]
    history: List[Sig]
    min_sec: int
    max_sec: int


def _make_candidate(
    vidid,
    title,
    dur_min,
    source: str,
    rank: int,
    thumb: Optional[str] = None,
    channel: str = "",
    qbonus: float = 0.0,
) -> Optional[dict]:
    if not vidid or not title or not dur_min or str(dur_min).strip().lower() == "none":
        return None
    dur_sec = _time_to_sec(dur_min)
    if dur_sec <= 0:
        return None
    return {
        "vidid": str(vidid),
        "title": str(title),
        "duration_min": str(dur_min),
        "duration_sec": dur_sec,
        "thumb": thumb or f"https://i.ytimg.com/vi/{vidid}/hqdefault.jpg",
        "channel": channel or "",
        "source": source,
        "rank": rank,
        "qbonus": qbonus,
    }


def _reject_reason(cand: dict, ctx: _Ctx) -> Optional[str]:
    if cand["vidid"] in ctx.seen:
        return "already played"
    if not (ctx.min_sec <= cand["duration_sec"] <= ctx.max_sec):
        return f"duration {cand['duration_sec']}s"
    if _BLOCKED_TITLE_RE.search(cand["title"]):
        return "playlist / compilation / not a single song"
    sig = cand["sig"]
    if not sig[0]:
        return "empty title"
    if _same_song(sig, ctx.sig):
        return "same song as the one that just played"
    for old in ctx.history:
        if _same_song(sig, old):
            return "same song was already played"
    return None


def _score(cand: dict, ctx: _Ctx) -> float:
    score = min(len(cand["sig"][0] & ctx.sig[0]), 4) * 1.5
    if cand["source"] == "mix":
        score += 8.0 - min(cand["rank"], 28) * 0.25
    else:
        score += 3.0 - min(cand["rank"], 14) * 0.2 + cand["qbonus"]
    flav = _flavour(cand["title"])
    score += 1.0 * len(flav & ctx.flavour) - 2.0 * len(flav - ctx.flavour)
    if 120 <= cand["duration_sec"] <= 420:
        score += 0.5
    return score


def _pick_best(cands: List[dict], ctx: _Ctx) -> Optional[dict]:
    valid: List[dict] = []
    for cand in cands:
        cand["sig"] = _signature(cand["title"])
        why = _reject_reason(cand, ctx)
        if why:
            LOGGER.debug("autoplay: skip %r (%s)", cand["title"], why)
            continue
        cand["score"] = _score(cand, ctx)
        valid.append(cand)
    if not valid:
        return None
    valid.sort(key=lambda c: c["score"], reverse=True)
    best = valid[0]["score"]
    top = [c for c in valid[:3] if c["score"] >= best - 1.5]
    return random.choice(top)


def _suggestion_matches_context(cand: dict, ctx: _Ctx) -> bool:
    """Keep non-Mix suggestions anchored to at least one current-title token."""
    if not ctx.sig[0] or cand.get("source") == "mix":
        return True
    sig = cand.get("sig")
    if not sig:
        sig = _signature(cand.get("title", ""))
        cand["sig"] = sig
    return bool(ctx.sig[0] & sig[0])


def _pick_top_k(cands: List[dict], ctx: _Ctx, k: int = 5) -> List[dict]:
    valid: List[dict] = []
    for cand in cands:
        cand["sig"] = _signature(cand["title"])
        why = _reject_reason(cand, ctx)
        if why:
            continue
        cand["score"] = _score(cand, ctx)
        valid.append(cand)
    valid.sort(key=lambda c: c["score"], reverse=True)
    chosen: List[dict] = []
    chosen_sigs: List[Sig] = []
    chosen_ids: Set[str] = set()
    for cand in valid:
        if cand["vidid"] in chosen_ids:
            continue
        if any(_same_song(cand["sig"], s) for s in chosen_sigs):
            continue
        chosen.append(cand)
        chosen_sigs.append(cand["sig"])
        chosen_ids.add(cand["vidid"])
        if len(chosen) >= k:
            break
    return chosen


def _merge(batches: List[List[dict]]) -> List[dict]:
    merged: Dict[str, dict] = {}
    for batch in batches:
        for cand in batch:
            merged.setdefault(cand["vidid"], cand)
    return list(merged.values())


# --------------------------------------------------------------------------- #
# Source 1: YouTube Mix (= YouTube's own "related songs")
# --------------------------------------------------------------------------- #
_YT_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
_YT_NEXT_URL = f"https://www.youtube.com/youtubei/v1/next?key={_YT_KEY}&prettyPrint=false"
_YT_CLIENT_VERSION = "2.20250101.00.00"


async def _post_json(url: str, payload: dict, timeout: float = 8.0) -> Optional[dict]:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Origin": "https://www.youtube.com",
        "X-YouTube-Client-Name": "1",
        "X-YouTube-Client-Version": _YT_CLIENT_VERSION,
        "Accept-Language": "en-US,en;q=0.9",
    }
    if httpx is not None:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()
    if aiohttp is not None:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout)
        ) as session:
            async with session.post(url, json=payload, headers=headers) as resp:
                resp.raise_for_status()
                return await resp.json(content_type=None)
    return None


def _yt_text(node) -> str:
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if "simpleText" in node:
        return str(node["simpleText"])
    runs = node.get("runs")
    if isinstance(runs, list):
        return "".join(str(r.get("text", "")) for r in runs if isinstance(r, dict))
    return ""


async def _fetch_mix(vidid: str) -> List[dict]:
    api_items = await _fetch_mix_via_api(vidid)
    if api_items:
        LOGGER.info("[autoplay] mix via media API: %d candidates for RD%s", len(api_items), vidid)
        return api_items
    payload = {
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": _YT_CLIENT_VERSION,
                "hl": "en",
                "gl": str(_cfg("AUTOPLAY_REGION", "IN")),
            }
        },
        "videoId": vidid,
        "playlistId": f"RD{vidid}",
    }
    data = await _post_json(_YT_NEXT_URL, payload)
    try:
        items = data["contents"]["twoColumnWatchNextResults"]["playlist"]["playlist"]["contents"]
    except (KeyError, TypeError):
        return []

    out: List[dict] = []
    for rank, entry in enumerate(items):
        if not isinstance(entry, dict):
            continue
        renderer = entry.get("playlistPanelVideoRenderer")
        if renderer is None:
            wrapper = entry.get("playlistPanelVideoWrapperRenderer") or {}
            renderer = (wrapper.get("primaryRenderer") or {}).get("playlistPanelVideoRenderer")
        if not isinstance(renderer, dict):
            continue
        cand = _make_candidate(
            renderer.get("videoId"),
            _yt_text(renderer.get("title")),
            _yt_text(renderer.get("lengthText")),
            "mix",
            rank,
            channel=_yt_text(renderer.get("shortBylineText") or renderer.get("longBylineText")),
        )
        if cand:
            out.append(cand)
    return out


# --------------------------------------------------------------------------- #
# Source 2 / 3: YouTube search
# --------------------------------------------------------------------------- #
async def _search(query: str, source: str = "search", qbonus: float = 0.0) -> List[dict]:
    api_hits = await _api_search_candidates(query, source=source, qbonus=qbonus)
    if api_hits:
        return api_hits
    try:
        res = await asyncio.wait_for(VideosSearch(query, limit=15).next(), timeout=15)
    except Exception as exc:
        LOGGER.warning("autoplay: search %r failed (%s: %s)", query, type(exc).__name__, exc)
        return []
    out: List[dict] = []
    for rank, item in enumerate((res or {}).get("result") or []):
        if not isinstance(item, dict):
            continue
        thumbs = item.get("thumbnails") or []
        thumb = None
        if thumbs and isinstance(thumbs[-1], dict) and thumbs[-1].get("url"):
            thumb = thumbs[-1]["url"].split("?")[0]
        channel = item.get("channel")
        cand = _make_candidate(
            item.get("id"),
            item.get("title"),
            item.get("duration"),
            source,
            rank,
            thumb=thumb,
            channel=channel.get("name", "") if isinstance(channel, dict) else "",
            qbonus=qbonus,
        )
        if cand:
            out.append(cand)
    return out


def _clean_part(text: str) -> str:
    text = _VIDEO_JUNK_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" -–—|•·~:,.\"'“”")


def _clean_song_query(title: str) -> str:
    text = _BRACKET_RE.sub(" ", _normalize(title))
    return _clean_part(text) or str(title or "").strip()


def _build_queries(title: str) -> List[str]:
    segs, extras = _segments(title)
    taken: Set[frozenset] = set()

    def uniq(parts: List[str]) -> List[str]:
        out: List[str] = []
        for part in parts:
            part = _clean_part(part)
            key = _key_tokens(part)
            if part and key and key not in taken:
                taken.add(key)
                out.append(part)
        return out

    main = uniq(segs)
    extra = uniq(extras)
    if len(main) >= 3 or (len(main) == 2 and _PIPE_RE.search(title or "")):
        others = list(reversed(main[1:]))
        if len(others) > 3:
            plain = [o for o in others if "," not in o]
            if len(plain) >= 2:
                others = plain
        others += extra
    elif len(main) == 2:
        others = main + extra
    elif extra:
        others = extra
    else:
        others = main
    return [f"{part} song {_EXCLUDE}" for part in others[:3]]


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def _format_candidate_dict(cand: dict) -> dict:
    item = {
        "title": cand["title"],
        "duration_min": cand["duration_min"],
        "duration_sec": cand["duration_sec"],
        "thumb": cand["thumb"],
        "vidid": cand["vidid"],
        "link": f"https://www.youtube.com/watch?v={cand['vidid']}",
        "channel": cand.get("channel", "") or "YouTube Music",
        "source": cand.get("source", "mix"),
    }
    if len(relative_suggestions_cache) > 100:
        for _old_k in list(relative_suggestions_cache.keys())[:40]:
            relative_suggestions_cache.pop(_old_k, None)
    relative_suggestions_cache[item["vidid"]] = item
    return item


def _finalize(chat_id: int, last_title: str, cand: dict) -> dict:
    record_played_track(chat_id, cand["vidid"], cand["title"])
    LOGGER.info(
        "[autoplay] chat=%s | %r -> %r (%s, %ss, score %.1f)",
        chat_id,
        last_title,
        cand["title"],
        cand["source"],
        cand["duration_sec"],
        cand["score"],
    )
    return _format_candidate_dict(cand)


async def get_relative_suggestions(
    chat_id: int, current_title: str, current_vidid: str, count: int = 5
) -> List[dict]:
    """Fetch `count` (default 5) related songs for the currently playing song."""
    current_title = "" if _URL_RE.match(current_title or "") else str(current_title or "")
    current_vidid = str(current_vidid or "")
    record_played_track(chat_id, current_vidid, current_title)

    lo, hi = _limits()
    seen = set(autoplay_history.get(chat_id, []))
    if current_vidid:
        seen.add(current_vidid)
    ctx = _Ctx(
        sig=_signature(current_title),
        flavour=_flavour(current_title),
        seen=seen,
        history=list(autoplay_titles.get(chat_id, [])),
        min_sec=lo,
        max_sec=hi,
    )

    pool: List[dict] = []

    # 1) YouTube Mix
    if _cfg("AUTOPLAY_USE_YT_MIX", True) and _YT_ID_RE.match(current_vidid):
        try:
            mix_items = await _fetch_mix(current_vidid)
            pool.extend(mix_items)
        except Exception as exc:
            LOGGER.warning("relative_suggestions: YouTube Mix failed (%s: %s)", type(exc).__name__, exc)

    LOGGER.info("[autoplay] chat=%s | discovery pool after mix: %d candidates", chat_id, len(pool))
    picks = _pick_top_k(pool, ctx, k=count)
    if len(picks) >= count:
        return [_format_candidate_dict(c) for c in picks[:count]]

    # 2) Smart artist / movie searches
    queries = _build_queries(current_title)
    if queries:
        batches = await asyncio.gather(
            *[_search(q, qbonus=max(0.0, 1.5 - 0.5 * i)) for i, q in enumerate(queries)]
        )
        pool = _merge([pool] + list(batches))
        LOGGER.info("[autoplay] chat=%s | discovery pool after smart search: %d candidates", chat_id, len(pool))
        related_pool = [candidate for candidate in pool if _suggestion_matches_context(candidate, ctx)]
        picks = _pick_top_k(related_pool, ctx, k=count)
        if len(picks) >= count:
            return [_format_candidate_dict(c) for c in picks[:count]]

    # 3) Fallback queries if still fewer than `count`
    fallback = _fallback_queries()
    random.shuffle(fallback)
    batches = await asyncio.gather(*[_search(q, source="fallback") for q in fallback[:2]])
    pool = _merge([pool] + list(batches))
    related_pool = [candidate for candidate in pool if _suggestion_matches_context(candidate, ctx)]
    picks = _pick_top_k(related_pool, ctx, k=count)
    # Return only candidates that survived relevance, duplicate, duration, and
    # compilation checks. Padding with rejected items made Suggest repeat tracks.
    return [_format_candidate_dict(c) for c in picks[:count]]


async def get_next_suggested_track(
    chat_id: int, last_title: str, last_vidid: str
) -> Optional[dict]:
    """Find a related song (no repeat, no playlist / jukebox) for the finishing track."""
    last_title = "" if _URL_RE.match(last_title or "") else str(last_title or "")
    last_vidid = str(last_vidid or "")
    record_played_track(chat_id, last_vidid, last_title)

    lo, hi = _limits()
    seen = set(autoplay_history.get(chat_id, []))
    if last_vidid:
        seen.add(last_vidid)
    ctx = _Ctx(
        sig=_signature(last_title),
        flavour=_flavour(last_title),
        seen=seen,
        history=list(autoplay_titles.get(chat_id, [])),
        min_sec=lo,
        max_sec=hi,
    )

    # 1) YouTube Mix of the song that just played
    if _cfg("AUTOPLAY_USE_YT_MIX", True) and _YT_ID_RE.match(last_vidid):
        try:
            pick = _pick_best(await _fetch_mix(last_vidid), ctx)
        except Exception as exc:
            LOGGER.warning("autoplay: YouTube Mix failed (%s: %s)", type(exc).__name__, exc)
            pick = None
        if pick:
            return _finalize(chat_id, last_title, pick)
        LOGGER.info("[autoplay] chat=%s | mix yielded no usable candidate; trying smart search", chat_id)

    # 2) artist / movie based searches
    queries = _build_queries(last_title)
    if queries:
        batches = await asyncio.gather(
            *[_search(q, qbonus=max(0.0, 1.5 - 0.5 * i)) for i, q in enumerate(queries)]
        )
        pick = _pick_best(_merge(list(batches)), ctx)
        if pick:
            return _finalize(chat_id, last_title, pick)

    # 3) trending fallback (not related, but better than silence)
    fallback = _fallback_queries()
    random.shuffle(fallback)
    for i in range(0, len(fallback), 2):
        batches = await asyncio.gather(
            *[_search(q, source="fallback") for q in fallback[i : i + 2]]
        )
        pick = _pick_best(_merge(list(batches)), ctx)
        if pick:
            return _finalize(chat_id, last_title, pick)

    LOGGER.warning(
        "[autoplay] chat=%s | autoplay is ON but NOTHING suitable was found after %r — "
        "checked YT mix + smart search + trending fallback (media API %s)",
        chat_id,
        last_title,
        "configured" if _api_cfg()[0] else "NOT configured",
    )
    return None


async def _queue_autoplay_suggestion(chat_id: int, source_track: dict, suggested: dict) -> bool:
    if not suggested or not suggested.get("vidid") or not suggested.get("duration_min"):
        return False
    if chat_id not in db or db[chat_id] is None:
        db[chat_id] = []
    await put_queue(
        chat_id,
        source_track.get("chat_id") or chat_id,
        f"vid_{suggested['vidid']}",
        suggested["title"],
        suggested["duration_min"],
        _AUTOPLAY_QUEUE_BY,
        suggested["vidid"],
        source_track.get("user_id", 0),
        source_track.get("streamtype", "audio"),
    )
    return bool(db.get(chat_id))


async def _prefetch_autoplay_for_current(chat_id: int) -> None:
    """Find the next related song while the sole queued track is still playing."""
    task = asyncio.current_task()
    try:
        queue = db.get(chat_id)
        if not queue or len(queue) != 1:
            return
        current = queue[0]
        if not await is_autoplay(chat_id):
            return
        suggested = await get_next_suggested_track(
            chat_id,
            current.get("title", ""),
            current.get("vidid", ""),
        )
        # A manual queue edit, skip, stop, or autoplay-off while discovery was
        # running invalidates this result. Never append a stale recommendation.
        latest = db.get(chat_id)
        if latest is not queue or len(latest) != 1 or latest[0] is not current:
            return
        if not await is_autoplay(chat_id):
            return
        if not suggested:
            LOGGER.info("[autoplay] chat=%s | prefetch found no candidate for %r", chat_id, current.get("title", ""))
            return
        if await _queue_autoplay_suggestion(chat_id, current, suggested):
            LOGGER.info("[autoplay] chat=%s | prefetched next track %r", chat_id, suggested.get("title", ""))
    except Exception:
        LOGGER.warning("autoplay: background prefetch failed for chat %s", chat_id, exc_info=True)
    finally:
        if _autoplay_prefetch_tasks.get(chat_id) is task:
            _autoplay_prefetch_tasks.pop(chat_id, None)


def schedule_autoplay_prefetch(chat_id: int) -> None:
    """Start one non-blocking recommendation lookup for a single-track queue."""
    try:
        uid = int(chat_id)
        loop = asyncio.get_running_loop()
        queue = db.get(uid)
        if not queue or len(queue) != 1:
            return
        task = _autoplay_prefetch_tasks.get(uid)
        if task is not None and not task.done():
            return
        _autoplay_prefetch_tasks[uid] = loop.create_task(
            _prefetch_autoplay_for_current(uid),
            name=f"nyxa-autoplay-prefetch-{uid}",
        )
    except (TypeError, ValueError, RuntimeError):
        return
    except Exception:
        LOGGER.warning("autoplay: could not schedule prefetch for chat %s", chat_id, exc_info=True)


def cancel_autoplay_prefetch(chat_id: int) -> None:
    """Cancel an in-flight search when a group turns autoplay off."""
    try:
        uid = int(chat_id)
    except (TypeError, ValueError):
        return
    task = _autoplay_prefetch_tasks.pop(uid, None)
    if task is not None and not task.done():
        task.cancel()


def remove_queued_autoplay_suggestions(chat_id: int) -> int:
    """Remove prefetched autoplay tracks, but never interrupt the current track."""
    try:
        uid = int(chat_id)
    except (TypeError, ValueError):
        return 0
    queue = db.get(uid)
    if not queue or len(queue) < 2:
        return 0

    kept = [queue[0]]
    kept.extend(
        track for track in queue[1:]
        if not isinstance(track, dict)
        or str(track.get("by") or "") != _AUTOPLAY_QUEUE_BY
    )
    removed = len(queue) - len(kept)
    if removed:
        queue[:] = kept
    return removed


async def enqueue_autoplay_if_enabled(chat_id: int, popped: Optional[dict]) -> bool:
    """Queue a related song when autoplay is on and the current queue runs out."""
    if not popped:
        return False
    try:
        if not await is_autoplay(chat_id):
            return False
        suggested = await get_next_suggested_track(
            chat_id,
            popped.get("title", ""),
            popped.get("vidid", ""),
        )
        if not suggested:
            LOGGER.warning(
                "[autoplay] chat=%s | enabled but no suggestion could be queued for %r",
                chat_id, popped.get("title", ""),
            )
            return False
        return await _queue_autoplay_suggestion(chat_id, popped, suggested)
    except Exception:
        LOGGER.warning("autoplay: could not enqueue a suggested track", exc_info=True)
        return False

"""Render modern collector profile cards with a blurred user/favourite image.

Design v2: wide 16:9 canvas, Fiona-palette (deep purple/navy + gold accents),
a glass stats panel on the left and a portrait + top-rarities rail on the
right. Emoji are intentionally avoided in the artwork — rarity chips are
coloured-dot legends so the render is portable across fonts.
"""

from __future__ import annotations

from html import unescape
from io import BytesIO
import math
from pathlib import Path
import random

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps


WIDTH, HEIGHT = 1600, 900
MAX_SOURCE_PIXELS = 20_000_000

# Bundled brand fonts (same assets the music side ships); Pillow's built-in
# default keeps rendering portable when they are unavailable.
_ASSETS = Path(__file__).resolve().parents[3] / "music" / "assets"
_FONT_FILES = {True: "font2.ttf", False: "font.ttf"}  # Raleway Bold / Poppins SemiBold
_FONT_CACHE: dict = {}


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    key = (int(size), bool(bold))
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    font = None
    try:
        font = ImageFont.truetype(str(_ASSETS / _FONT_FILES[key[1]]), key[0])
    except (OSError, ValueError):
        try:
            font = ImageFont.load_default(size=key[0])
        except TypeError:
            font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def _star(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float, fill) -> None:
    """Five-point star polygon — PIL has no star glyph in the bundled fonts."""
    points = []
    for index in range(10):
        angle = -math.pi / 2 + index * math.pi / 5
        r = radius if index % 2 == 0 else radius * 0.42
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=fill)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> str:
    text = str(text or "Collector").replace("\n", " ").strip() or "Collector"
    while text and draw.textbbox((0, 0), text, font=font)[2] > max_width:
        text = text[:-2].rstrip() + "…"
    return text


def _track(text: str) -> str:
    """Letter-space an eyebrow label using regular spaces (font-portable)."""
    return " ".join(str(text or ""))


def _source_image(image_bytes: bytes | None) -> Image.Image | None:
    if not image_bytes:
        return None
    try:
        with Image.open(BytesIO(image_bytes)) as source:
            if source.width * source.height > MAX_SOURCE_PIXELS:
                return None
            source.seek(0)
            return source.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _gradient_background() -> Image.Image:
    """Layered diagonal gradient with deterministic bokeh for image-less profiles."""
    base = Image.new("RGB", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(base)
    top, bottom = (36, 20, 58), (12, 8, 31)
    for y in range(HEIGHT):
        blend = y / max(HEIGHT - 1, 1)
        draw.line((0, y, WIDTH, y), fill=(
            int(top[0] + (bottom[0] - top[0]) * blend),
            int(top[1] + (bottom[1] - top[1]) * blend),
            int(top[2] + (bottom[2] - top[2]) * blend),
        ))

    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse((-260, -260, 620, 540), fill=(88, 48, 138, 110))
    glow_draw.ellipse((1020, 260, 1900, 1160), fill=(66, 32, 110, 130))
    glow_draw.ellipse((480, 640, 1180, 1220), fill=(40, 22, 76, 120))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=140))
    base = Image.alpha_composite(base.convert("RGBA"), glow)

    bokeh = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    bokeh_draw = ImageDraw.Draw(bokeh)
    rng = random.Random(42)
    palette = ((242, 201, 107), (196, 132, 252), (244, 114, 182), (158, 125, 255))
    for _ in range(46):
        radius = rng.randint(3, 26)
        x = rng.randint(0, WIDTH)
        y = rng.randint(0, HEIGHT)
        color = palette[rng.randrange(len(palette))]
        alpha = rng.randint(28, 88)
        bokeh_draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color + (alpha,))
    bokeh = bokeh.filter(ImageFilter.GaussianBlur(radius=2))
    return Image.alpha_composite(base, bokeh)


def _blurred_backdrop(image_bytes: bytes | None) -> Image.Image:
    source = _source_image(image_bytes)
    if source is not None:
        backdrop = ImageOps.fit(source, (WIDTH, HEIGHT), method=Image.Resampling.LANCZOS)
        backdrop = ImageEnhance.Color(backdrop).enhance(0.78)
        backdrop = backdrop.filter(ImageFilter.GaussianBlur(radius=30))
        backdrop = ImageEnhance.Brightness(backdrop).enhance(0.36)
        return backdrop.convert("RGBA")
    return _gradient_background()


def _featured_portrait(image_bytes: bytes | None, size: int = 288) -> Image.Image | None:
    source = _source_image(image_bytes)
    if source is None:
        return None
    portrait = ImageOps.fit(source, (size, size), method=Image.Resampling.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((2, 2, size - 3, size - 3), fill=255)
    portrait.putalpha(mask)
    return portrait


def _initials(name) -> str:
    """Monogram for profiles without a photo — first letters of the first two words."""
    parts = [part for part in unescape(str(name or "")).replace("_", " ").split() if part]
    if not parts:
        return "F"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


def _paste_avatar(image: Image.Image, cx: int, cy: int, radius: int,
                  profile_image: bytes | None, initials: str) -> Image.Image:
    """Gold-ringed circular avatar chip for the identity panel (photo or monogram)."""
    ring = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ring_draw = ImageDraw.Draw(ring)
    ring_draw.ellipse(
        (cx - radius - 11, cy - radius - 11, cx + radius + 11, cy + radius + 11),
        outline=(242, 201, 107, 70), width=3,
    )
    ring_draw.ellipse(
        (cx - radius - 4, cy - radius - 4, cx + radius + 4, cy + radius + 4),
        fill="#14102a", outline=(242, 201, 107, 235), width=4,
    )
    image = Image.alpha_composite(image, ring)

    source = _source_image(profile_image)
    if source is not None:
        avatar = ImageOps.fit(source, (radius * 2, radius * 2), method=Image.Resampling.LANCZOS)
        mask = Image.new("L", (radius * 2, radius * 2), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, radius * 2 - 1, radius * 2 - 1), fill=255)
        avatar.putalpha(mask)
        image.alpha_composite(avatar, (cx - radius, cy - radius))
        return image

    disc = Image.new("RGBA", (radius * 2, radius * 2), (0, 0, 0, 0))
    disc_draw = ImageDraw.Draw(disc)
    disc_draw.ellipse((0, 0, radius * 2 - 1, radius * 2 - 1), fill="#33234f")
    disc_draw.ellipse((0, 0, radius * 2 - 1, radius * 2 - 1), outline=(255, 255, 255, 26), width=1)
    disc_draw.text((radius, radius + 2), initials, font=_font(int(radius * 0.85), True),
                   fill="#f2c96b", anchor="mm")
    image.alpha_composite(disc, (cx - radius, cy - radius))
    return image


def _gradient_bar(width: int, height: int, stops: tuple[tuple[int, int, int], ...], radius: int) -> Image.Image:
    """Horizontal multi-stop colour gradient clipped to a rounded-rectangle."""
    bar = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    bar_draw = ImageDraw.Draw(bar)
    segments = max(1, len(stops) - 1)
    for x in range(width):
        t = x / max(1, width - 1)
        position = t * segments
        index = min(segments - 1, int(position))
        local = position - index
        c1, c2 = stops[index], stops[index + 1]
        color = tuple(int(c1[i] + (c2[i] - c1[i]) * local) for i in range(3))
        bar_draw.line((x, 0, x, height), fill=color + (255,))
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    bar.putalpha(mask)
    return bar


def _rarity_label(rarity) -> str:
    """Strip leading emoji/symbols so the PIL render stays font-portable."""
    text = str(rarity or "").strip()
    index = 0
    while index < len(text) and not text[index].isalnum():
        index += 1
    return text[index:].strip() or "Unknown"


_RARITY_COLORS = (
    ("common", "#c7cdd6"), ("special", "#ff9ecb"), ("legendary", "#f2c96b"),
    ("mythic", "#b78cff"), ("celestial", "#a78bfa"), ("luxury", "#e5e4e2"),
    ("valentine", "#ff7eb6"), ("summer", "#ffb454"), ("rainy", "#7fb3e8"),
    ("halloween", "#ff8c1a"), ("christmas", "#3ddc84"), ("winter", "#a5f3fc"),
    ("new year", "#ffd75e"), ("festival", "#fb7185"), ("ecchi", "#ff5c5c"),
    ("medium", "#86efac"), ("rare", "#7cb8ff"), ("vip", "#ffd700"),
    ("expensive", "#f5c76b"), ("erotic", "#ff7eb6"), ("cosmos", "#c4b5fd"),
    ("worldly", "#93c5fd"), ("iconic", "#f9a8d4"), ("holi", "#fda4af"),
    ("diwali", "#fdba74"), ("limited", "#ff6b6b"),
)


def _rarity_color(rarity_label: str) -> str:
    lowered = rarity_label.lower()
    for key, color in _RARITY_COLORS:
        if key in lowered:
            return color
    return "#cdb9f2"


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    return draw.textbbox((0, 0), text, font=font)[2]


def build_profile_card(stats: dict, featured_image: bytes | None = None,
                       profile_image: bytes | None = None) -> BytesIO:
    """Render the collector profile as a wide PNG card.

    ``profile_image`` is the user's Telegram profile photo for the small avatar
    chip in the identity panel; when it is the same object as ``featured_image``
    (portrait_kind == "profile") it is not drawn twice.
    """
    background = _blurred_backdrop(featured_image)
    veil = Image.new("RGBA", (WIDTH, HEIGHT), (8, 6, 22, 74))
    image = Image.alpha_composite(background, veil)

    # --- glass panels ---
    glass = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    glass_draw = ImageDraw.Draw(glass)
    glass_draw.rounded_rectangle(
        (46, 46, 1020, 854), radius=34,
        fill=(13, 11, 30, 224), outline=(226, 183, 255, 145), width=2,
    )
    glass_draw.rounded_rectangle(
        (1048, 46, 1554, 854), radius=34,
        fill=(17, 13, 36, 234), outline=(242, 201, 107, 165), width=2,
    )
    tile_top, tile_height, tile_width, tile_gap, tile_left = 430, 158, 204, 14, 88
    for index in range(4):
        left = tile_left + index * (tile_width + tile_gap)
        glass_draw.rounded_rectangle(
            (left, tile_top, left + tile_width, tile_top + tile_height), radius=18,
            fill=(255, 255, 255, 20), outline=(255, 255, 255, 40), width=1,
        )
    image = Image.alpha_composite(image, glass)
    draw = ImageDraw.Draw(image)

    # --- left panel: identity ---
    draw.text((88, 96), _track("FIONA · COLLECTOR PROFILE"), font=_font(19, True), fill="#f2c96b")

    avatar_cx, avatar_cy, avatar_radius = 152, 214, 56
    avatar_image = profile_image if (profile_image is not None and profile_image is not featured_image) else None
    image = _paste_avatar(image, avatar_cx, avatar_cy, avatar_radius,
                          avatar_image, _initials(stats.get("first_name")))
    draw = ImageDraw.Draw(image)

    name_x = avatar_cx + avatar_radius + 30
    name_width = 952 - name_x
    name = _fit_text(draw, unescape(str(stats.get("first_name", "Collector"))), _font(50, True), name_width)
    draw.text((name_x, 192), name, font=_font(50, True), fill="#ffffff", anchor="lm")

    username = str(stats.get("username") or "").strip().lstrip("@")
    identity = f"@{username}   ·   ID {stats.get('user_id', '—')}" if username else f"ID {stats.get('user_id', '—')}"
    draw.text((name_x, 246), _fit_text(draw, identity, _font(19), name_width), font=_font(19), fill="#c9b8e3", anchor="lm")

    rank = stats.get("rank")
    chip_left, chip_top, chip_right, chip_bottom = 88, 318, 452, 378
    draw.rounded_rectangle(
        (chip_left, chip_top, chip_right, chip_bottom), radius=30,
        fill="#241a38", outline="#f2c96b", width=2,
    )
    _star(draw, chip_left + 36, (chip_top + chip_bottom) // 2, 15, "#f2c96b")
    rank_label = "GLOBAL RANK"
    label_font, value_font = _font(14, True), _font(27, True)
    draw.text((chip_left + 62, chip_top + 21), rank_label, font=label_font, fill="#ffd98a", anchor="lm")
    rank_text = f"#{rank}" if rank else "UNRANKED"
    draw.text((chip_left + 62, chip_top + 42), rank_text, font=value_font, fill="#ffffff", anchor="lm")

    # --- left panel: metric tiles ---
    cards = (
        ("COINS", f"{int(stats.get('balance', 0)):,}"),
        ("STARS", f"{int(stats.get('tokens', 0)):,}"),
        ("CARDS", f"{int(stats.get('character_count', 0)):,}"),
        ("UNIQUE", f"{int(stats.get('unique_character_count', 0)):,}"),
    )
    label_font, value_font = _font(14, True), _font(26, True)
    for index, (label, value) in enumerate(cards):
        left = tile_left + index * (tile_width + tile_gap)
        draw.text((left + 18, tile_top + 26), _track(label), font=label_font, fill="#d7bdf2")
        shown = _fit_text(draw, value, value_font, tile_width - 36)
        draw.text((left + 18, tile_top + 82), shown, font=value_font, fill="#ffffff")
        sublabels = {"COINS": "vault balance", "STARS": "shop currency", "CARDS": "total snatches", "UNIQUE": "distinct catalog"}
        draw.text((left + 18, tile_top + 116), sublabels.get(label, ""), font=_font(12), fill="#8f7fae")

    # --- left panel: catalog progress ---
    progress = max(0.0, min(100.0, float(stats.get("progress_percentage", 0.0))))
    draw.text((88, 640), _track("CATALOG PROGRESS"), font=_font(16, True), fill="#e8d7ff")
    draw.text((968, 640), f"{progress:.1f}%", font=_font(19, True), fill="#ffffff", anchor="ra")
    bar_left, bar_top, bar_width, bar_height = 88, 676, 880, 20
    draw.rounded_rectangle(
        (bar_left, bar_top, bar_left + bar_width, bar_top + bar_height),
        radius=10, fill="#39304c",
    )
    fill_width = int(bar_width * progress / 100)
    if fill_width > 0:
        bar = _gradient_bar(max(bar_height, fill_width), bar_height, ((180, 92, 255), (242, 107, 208), (242, 201, 107)), 10)
        image.alpha_composite(bar, (bar_left, bar_top))
        draw = ImageDraw.Draw(image)
    draw.text(
        (88, 736),
        f"{int(stats.get('unique_character_count', 0)):,} of {int(stats.get('total_characters', 0)):,} unique collected",
        font=_font(17), fill="#cbb9de",
    )
    draw.text(
        (968, 739),
        f"STREAK {int(stats.get('daily_streak', 0))}  ·  BEST {int(stats.get('best_daily_streak', 0))}",
        font=_font(15, True), fill="#e4b8ff", anchor="ra",
    )
    draw.text(
        (88, 792), "F I O N A   ·   C O L L E C T O R   D O S S I E R",
        font=_font(12, True), fill="#6f5d8f",
    )

    # --- right panel: portrait ---
    panel_center = (1048 + 1554) // 2
    portrait_kind = stats.get("portrait_kind")
    featured = stats.get("featured_character") or {}
    if portrait_kind == "profile":
        eyebrow = "PROFILE PHOTO"
    elif featured:
        eyebrow = "FAVOURITE CHARACTER"
    else:
        eyebrow = "FEATURE YOUR FAVOURITE"
    eyebrow_text = _track(eyebrow)
    draw.text((panel_center, 92), eyebrow_text, font=_font(15, True), fill="#f2c96b", anchor="ma")

    portrait_size = 288
    portrait_left, portrait_top = panel_center - portrait_size // 2, 138
    ring = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    ring_draw = ImageDraw.Draw(ring)
    glow_box = (portrait_left - 26, portrait_top - 26, portrait_left + portrait_size + 26, portrait_top + portrait_size + 26)
    ring_draw.ellipse(glow_box, outline=(242, 201, 107, 60), width=10)
    ring_draw.ellipse(
        (portrait_left - 11, portrait_top - 11, portrait_left + portrait_size + 11, portrait_top + portrait_size + 11),
        fill="#14102a", outline="#f2c96b", width=5,
    )
    image = Image.alpha_composite(image, ring)
    portrait = _featured_portrait(featured_image, portrait_size)
    if portrait is not None:
        image.alpha_composite(portrait, (portrait_left, portrait_top))
        draw = ImageDraw.Draw(image)
    else:
        draw = ImageDraw.Draw(image)
        draw.ellipse(
            (portrait_left, portrait_top, portrait_left + portrait_size, portrait_top + portrait_size),
            fill="#3d285b",
        )
        diamond = [
            (panel_center, portrait_top + 62),
            (panel_center + 64, portrait_top + portrait_size // 2),
            (panel_center, portrait_top + portrait_size - 62),
            (panel_center - 64, portrait_top + portrait_size // 2),
        ]
        draw.polygon(diamond, outline="#f5d9ff", width=4)
        draw.ellipse(
            (panel_center - 17, portrait_top + portrait_size // 2 - 17,
             panel_center + 17, portrait_top + portrait_size // 2 + 17),
            fill="#f5d9ff",
        )

    if featured:
        featured_name = _fit_text(draw, unescape(str(featured.get("name") or "Unknown")), _font(27, True), 440)
        anime = _fit_text(draw, unescape(str(featured.get("anime") or "Your collection")), _font(17), 440)
        draw.text((panel_center, 452), featured_name, font=_font(27, True), fill="#ffffff", anchor="ma")
        draw.text((panel_center, 496), anime, font=_font(17), fill="#cbb9de", anchor="ma")
        rarity_value = str(featured.get("rarity") or "").strip()
        if rarity_value:
            rarity_label = _rarity_label(rarity_value).upper()
            draw.text((panel_center, 534), _fit_text(draw, rarity_label, _font(13, True), 420), font=_font(13, True), fill=_rarity_color(_rarity_label(rarity_value)), anchor="ma")
    else:
        draw.text((panel_center, 452), "Set with /fav <character ID>", font=_font(17), fill="#cbb9de", anchor="ma")

    # --- right panel: top rarities ---
    divider_y = 586
    draw.line((1084, divider_y, 1518, divider_y), fill=(255, 255, 255, 34), width=1)
    draw.polygon(
        [(panel_center, divider_y - 6), (panel_center + 7, divider_y),
         (panel_center, divider_y + 6), (panel_center - 7, divider_y)],
        fill="#f2c96b",
    )
    draw.text((1076, 612), _track("TOP RARITIES"), font=_font(14, True), fill="#f2c96b")

    rarity_items = [
        (_rarity_label(rarity), int(count or 0))
        for rarity, count in (stats.get("rarity_counts") or {}).items()
        if int(count or 0) > 0
    ]
    rarity_items.sort(key=lambda item: item[1], reverse=True)
    rows = rarity_items[:6]
    if not rows:
        draw.text((panel_center, 722), "No cards yet - catch your first!", font=_font(16), fill="#a794c4", anchor="mm")
    else:
        row_height, row_top = 33, 644
        max_count = max(count for _, count in rows)
        bar_left, bar_right = 1112, 1518
        for row_index, (label, count) in enumerate(rows):
            y = row_top + row_index * row_height
            dot_color = _rarity_color(label)
            draw.ellipse((1084, y + 3, 1100, y + 19), fill=dot_color)
            draw.text((1112, y + 11), _fit_text(draw, label, _font(16), 285), font=_font(16), fill="#e9ddf7", anchor="lm")
            draw.text((1518, y + 11), f"{count:,}", font=_font(16, True), fill="#ffffff", anchor="rm")
            bar_y = y + 22
            # Pre-blended track — PIL's draw does not alpha-composite onto the canvas.
            draw.rounded_rectangle((bar_left, bar_y, bar_right, bar_y + 4), radius=2, fill="#262040")
            fill_right = bar_left + int((bar_right - bar_left) * (count / max_count))
            if fill_right > bar_left:
                draw.rounded_rectangle((bar_left, bar_y, fill_right, bar_y + 4), radius=2, fill=dot_color)

    output = BytesIO()
    output.name = "fiona-profile.png"
    image.convert("RGB").save(output, format="PNG", optimize=True)
    output.seek(0)
    return output

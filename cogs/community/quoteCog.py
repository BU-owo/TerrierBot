"""Make it a Quote: `=quote` / `/quote` turns a message into a 1200x630 image,
with a row of buttons under it to flip between styles."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import random
import re
import sqlite3
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from cogs.logging.logConfig import MOD_ROLE_ID

log = logging.getLogger(__name__)

DB_DIR = os.path.expanduser("~/terrierbot_data")
DB_PATH = os.path.join(DB_DIR, "quotes.db")

EASTERN = ZoneInfo("America/New_York")

WIDTH, HEIGHT = 1200, 630
MAX_QUOTE_CHARS = 280
VIEW_TIMEOUT_SECONDS = 10 * 60

FONT_DIR = Path(__file__).resolve().parents[2] / "assets" / "fonts"
SANS = FONT_DIR / "DejaVuSans.ttf"
SANS_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"
SERIF = FONT_DIR / "DejaVuSerif.ttf"
SERIF_BOLD = FONT_DIR / "DejaVuSerif-Bold.ttf"
SERIF_ITALIC = FONT_DIR / "DejaVuSerif-Italic.ttf"

MESSAGE_LINK_RE = re.compile(
    r"https?://(?:(?:ptb|canary|www)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)"
)
CUSTOM_EMOJI_RE = re.compile(r"<a?:(\w+):\d+>")
# The bundled font has no color emoji, so these would just render as boxes.
UNICODE_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF️‍⃣]+"
)


# ============================================
# Quote data + text helpers
# ============================================

@dataclass(frozen=True)
class QuoteData:
    text: str
    display_name: str
    username: str
    avatar: bytes | None
    created_at: datetime
    message_id: int


def prepare_text(raw: str) -> str:
    """clean_content in, render-ready text out: custom emoji become :name:,
    unicode emoji get dropped, whitespace tidied, long stuff truncated."""
    text = CUSTOM_EMOJI_RE.sub(r":\1:", raw)
    text = UNICODE_EMOJI_RE.sub("", text)
    text = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > MAX_QUOTE_CHARS:
        text = text[: MAX_QUOTE_CHARS - 1].rstrip() + "…"
    return text


@lru_cache(maxsize=128)
def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), size)


def _line_height(font: ImageFont.FreeTypeFont, spacing: float) -> int:
    ascent, descent = font.getmetrics()
    return int((ascent + descent) * spacing)


def _ellipsize(text: str, font: ImageFont.FreeTypeFont, max_w: float) -> str:
    if font.getlength(text) <= max_w:
        return text
    while text and font.getlength(text + "…") > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        if not para:
            lines.append("")
            continue
        current = ""
        for word in para.split(" "):
            candidate = f"{current} {word}" if current else word
            if font.getlength(candidate) <= max_w:
                current = candidate
                continue
            if current:
                lines.append(current)
            # A single word wider than the box gets chopped up.
            while font.getlength(word) > max_w:
                cut = len(word)
                while cut > 1 and font.getlength(word[:cut]) > max_w:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


def _fit(
    text: str,
    font_path: Path,
    max_w: float,
    max_h: float,
    max_size: int,
    min_size: int,
    spacing: float = 1.25,
) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    """Biggest font size where the wrapped text fits the box. If even the
    smallest size overflows, cut it off with an ellipsis."""
    for size in range(max_size, min_size - 1, -2):
        font = _font(font_path, size)
        lines = _wrap(text, font, max_w)
        lh = _line_height(font, spacing)
        if len(lines) * lh <= max_h:
            return font, lines, lh
    font = _font(font_path, min_size)
    lh = _line_height(font, spacing)
    lines = _wrap(text, font, max_w)
    keep = max(1, int(max_h // lh))
    if len(lines) > keep:
        lines = lines[:keep]
        lines[-1] = _ellipsize(lines[-1] + "…", font, max_w)
    return font, lines, lh


def _fit_line(text: str, font_path: Path, max_w: float, max_size: int, min_size: int) -> tuple[ImageFont.FreeTypeFont, str]:
    for size in range(max_size, min_size - 1, -1):
        font = _font(font_path, size)
        if font.getlength(text) <= max_w:
            return font, text
    font = _font(font_path, min_size)
    return font, _ellipsize(text, font, max_w)


def _avatar(q: QuoteData, size: int) -> Image.Image:
    if q.avatar:
        try:
            with Image.open(io.BytesIO(q.avatar)) as im:
                return ImageOps.fit(im.convert("RGB"), (size, size), Image.Resampling.LANCZOS)
        except Exception:
            log.warning("couldn't decode avatar for quote %s", q.message_id, exc_info=True)
    return Image.new("RGB", (size, size), (110, 110, 120))


def _side_fade_mask(width: int, height: int, solid_until: float = 0.35) -> Image.Image:
    """Opaque on the left, smoothly fading to transparent on the right."""
    row = []
    for x in range(width):
        t = (x / (width - 1) - solid_until) / (1 - solid_until)
        t = min(max(t, 0.0), 1.0)
        smooth = t * t * (3 - 2 * t)
        row.append(int(255 * (1 - smooth)))
    strip = Image.new("L", (width, 1))
    strip.putdata(row)
    return strip.resize((width, height))


def _gradient(stops: list[tuple[int, int, int]], diag: float = 0.6) -> Image.Image:
    """Diagonal multi-stop gradient. Built small then upscaled, which is
    plenty smooth and way cheaper than doing every pixel."""
    sw, sh = 120, 63
    small = Image.new("RGB", (sw, sh))
    px = small.load()
    segs = len(stops) - 1
    for y in range(sh):
        for x in range(sw):
            t = (x / (sw - 1)) * diag + (y / (sh - 1)) * (1 - diag)
            i = min(int(t * segs), segs - 1)
            local = t * segs - i
            a, b = stops[i], stops[i + 1]
            px[x, y] = tuple(int(a[c] + (b[c] - a[c]) * local) for c in range(3))
    return small.resize((WIDTH, HEIGHT), Image.Resampling.BICUBIC)


# ============================================
# Styles
# ============================================

def _items_bounds(
    items: list[tuple[float, float, float, ImageFont.FreeTypeFont]], dx: float, dy: float
) -> tuple[float, float, float, float]:
    """Box around (x, y, width, font) text runs, shifted by the shadow offset."""
    x0 = min(x for x, _, _, _ in items)
    y0 = min(y for _, y, _, _ in items)
    x1 = max(x + w for x, _, w, _ in items)
    y1 = max(y + sum(f.getmetrics()) for _, y, _, f in items)
    return x0 + dx, y0 + dy, x1 + dx, y1 + dy


def _paste_blurred(
    img: Image.Image,
    bounds: tuple[float, float, float, float],
    radius: float,
    paint: Callable[[ImageDraw.ImageDraw, int, int], None],
    color: tuple[int, int, int] | None = None,
) -> None:
    """Blur only a padded box around `bounds` instead of a full-canvas layer.
    The padding is wider than the blur reaches, so the result matches a
    full-canvas blur. `paint(draw, ox, oy)` draws with coords shifted by
    (-ox, -oy). With `color`, the blurred alpha is a mask for that color."""
    pad = int(radius * 4) + 4
    x0 = max(0, int(bounds[0]) - pad)
    y0 = max(0, int(bounds[1]) - pad)
    x1 = min(img.width, int(bounds[2]) + pad + 1)
    y1 = min(img.height, int(bounds[3]) + pad + 1)
    if x1 <= x0 or y1 <= y0:
        return
    if color is None:
        layer = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        paint(ImageDraw.Draw(layer), x0, y0)
        layer = layer.filter(ImageFilter.GaussianBlur(radius))
        img.paste(layer, (x0, y0), layer)
    else:
        mask = Image.new("L", (x1 - x0, y1 - y0), 0)
        paint(ImageDraw.Draw(mask), x0, y0)
        mask = mask.filter(ImageFilter.GaussianBlur(radius))
        img.paste(color, (x0, y0, x1, y1), mask)


def _quote_block(
    img: Image.Image,
    q: QuoteData,
    *,
    text_color: tuple[int, int, int],
    sub_color: tuple[int, int, int],
    shadow: bool,
) -> None:
    """Quote + "- name" + @username, centered in the right half. Shared by
    classic and sunset."""
    x0, x1 = 640, 1150
    box_w = x1 - x0
    cx = (x0 + x1) / 2

    name_font, name = _fit_line(f"- {q.display_name}", SERIF_ITALIC, box_w, 32, 18)
    user_font, user = _fit_line(f"@{q.username}", SANS, box_w, 22, 14)
    name_h = _line_height(name_font, 1.15)
    user_h = _line_height(user_font, 1.15)
    footer_h = 36 + name_h + 6 + user_h

    font, lines, lh = _fit(q.text, SERIF, box_w, 500 - footer_h, 54, 18)
    total = len(lines) * lh + footer_h
    y = (HEIGHT - total) / 2

    items: list[tuple[float, float, str, ImageFont.FreeTypeFont, tuple[int, int, int]]] = []
    for line in lines:
        items.append((cx - font.getlength(line) / 2, y, line, font, text_color))
        y += lh
    y += 36
    items.append((cx - name_font.getlength(name) / 2, y, name, name_font, text_color))
    y += name_h + 6
    items.append((cx - user_font.getlength(user) / 2, y, user, user_font, sub_color))

    if shadow:
        bounds = _items_bounds([(x, y, f.getlength(t), f) for x, y, t, f, _ in items], 3, 3)

        def paint(sd: ImageDraw.ImageDraw, ox: int, oy: int) -> None:
            for x, y, text, f, _ in items:
                sd.text((x + 3 - ox, y + 3 - oy), text, font=f, fill=(40, 0, 30, 150))

        _paste_blurred(img, bounds, 4, paint)

    draw = ImageDraw.Draw(img)
    for x, y, text, f, color in items:
        draw.text((x, y), text, font=f, fill=color)


def render_classic(q: QuoteData) -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    av = ImageOps.grayscale(_avatar(q, HEIGHT)).convert("RGB")
    img.paste(av, (0, 0), _side_fade_mask(HEIGHT, HEIGHT))
    _quote_block(img, q, text_color=(255, 255, 255), sub_color=(140, 140, 140), shadow=False)
    return img


SUNSET_SIZE = (WIDTH, HEIGHT)
SUNSET_BG = Path(__file__).resolve().parents[2] / "assets" / "quote_backgrounds" / "sunset.jpg"


@lru_cache(maxsize=1)
def _sunset_background() -> Image.Image:
    with Image.open(SUNSET_BG) as im:
        return im.convert("RGB")


def _tracked_width(text: str, font: ImageFont.FreeTypeFont, tracking: float) -> float:
    if not text:
        return 0.0
    return sum(font.getlength(ch) for ch in text) + tracking * (len(text) - 1)


def _tracked_ellipsize(text: str, font: ImageFont.FreeTypeFont, tracking: float, max_w: float) -> str:
    if _tracked_width(text, font, tracking) <= max_w:
        return text
    while text and _tracked_width(text + "…", font, tracking) > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def _tracked_wrap(text: str, font: ImageFont.FreeTypeFont, tracking: float, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        current = ""
        for word in para.split(" "):
            candidate = f"{current} {word}" if current else word
            if _tracked_width(candidate, font, tracking) <= max_w:
                current = candidate
                continue
            if current:
                lines.append(current)
            while _tracked_width(word, font, tracking) > max_w:
                cut = len(word)
                while cut > 1 and _tracked_width(word[:cut], font, tracking) > max_w:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        lines.append(current)
    return lines


def _draw_tracked(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, font: ImageFont.FreeTypeFont, tracking: float, fill) -> None:
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += font.getlength(ch) + tracking


def render_sunset(q: QuoteData) -> Image.Image:
    img = _sunset_background().copy()
    w, h = img.size
    max_w = w - 2 * 150
    # The bright horizon starts around y=320, so the whole block has to fit
    # in the sky between TOP and BOTTOM.
    TOP, BOTTOM = 40, 300
    max_quote_h = (BOTTOM - TOP) - 70  # leave room for the gap + name

    quote = f"“{q.text.upper()}”"
    font = lines = None
    for size in range(50, 17, -2):
        font = _font(SANS_BOLD, size)
        tracking = size * 0.12
        lh = _line_height(font, 1.3)
        lines = _tracked_wrap(quote, font, tracking, max_w)
        if len(lines) * lh <= max_quote_h:
            break
    else:
        keep = max(1, max_quote_h // lh)
        if len(lines) > keep:
            lines = lines[:keep]
            lines[-1] = _tracked_ellipsize(lines[-1] + "…", font, tracking, max_w)

    name_size = max(16, min(24, int(font.size * 0.55)))
    name_tracking = name_size * 0.3
    name_font = _font(SANS_BOLD, name_size)
    name = _tracked_ellipsize(q.display_name.upper(), name_font, name_tracking, max_w)
    name_h = _line_height(name_font, 1.2)

    gap = max(18, int(font.size * 0.6))
    total = len(lines) * lh + gap + name_h
    # Centered around y=165, but never above TOP or spilling past BOTTOM.
    y = max(TOP, min(165 - total / 2, BOTTOM - total))

    items = []
    for line in lines:
        items.append((w / 2 - _tracked_width(line, font, tracking) / 2, y, line, font, tracking))
        y += lh
    y += gap
    items.append((w / 2 - _tracked_width(name, name_font, name_tracking) / 2, y, name, name_font, name_tracking))

    bounds = _items_bounds([(x, y, _tracked_width(t, f, tr), f) for x, y, t, f, tr in items], 0, 4)

    def paint(sd: ImageDraw.ImageDraw, ox: int, oy: int) -> None:
        for x, y, text, f, tr in items:
            _draw_tracked(sd, x - ox, y + 4 - oy, text, f, tr, (0, 0, 0, 170))

    _paste_blurred(img, bounds, max(6, font.size // 6), paint)

    draw = ImageDraw.Draw(img)
    for x, y, text, f, tr in items:
        _draw_tracked(draw, x, y, text, f, tr, (255, 255, 255))
    return img


def render_last_words(q: QuoteData) -> Image.Image:
    rng = random.Random(q.message_id)
    img = _gradient([(6, 8, 22), (18, 24, 48), (30, 36, 62)], diag=0.0)
    draw = ImageDraw.Draw(img)

    for _ in range(90):
        x, y = rng.randrange(WIDTH), rng.randrange(0, 480)
        r = rng.choice((1, 1, 1, 2))
        shade = rng.randrange(150, 255)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(shade, shade, min(255, shade + 15)))

    # Moon with a soft glow
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((990, 40, 1130, 180), fill=(230, 230, 200, 90))
    glow = glow.filter(ImageFilter.GaussianBlur(25))
    img.paste(glow, (0, 0), glow)
    draw = ImageDraw.Draw(img)
    draw.ellipse((1015, 65, 1105, 155), fill=(236, 233, 214))

    # Gravestone: rounded top + rectangle body
    sx0, sx1, arch_top, body_top, bottom = 300, 900, 40, 200, 590
    def stone_shape(dx: int = 0, dy: int = 0) -> Image.Image:
        mask = Image.new("L", img.size, 0)
        md = ImageDraw.Draw(mask)
        md.ellipse((sx0 + dx, arch_top + dy, sx1 + dx, arch_top + 2 * (body_top - arch_top) + dy), fill=255)
        md.rectangle((sx0 + dx, body_top + dy, sx1 + dx, bottom + dy), fill=255)
        return mask

    stone_mask = stone_shape()
    def stone_shadow(md: ImageDraw.ImageDraw, ox: int, oy: int) -> None:
        dx, dy = 14 - ox, 8 - oy
        md.ellipse((sx0 + dx, arch_top + dy, sx1 + dx, arch_top + 2 * (body_top - arch_top) + dy), fill=255)
        md.rectangle((sx0 + dx, body_top + dy, sx1 + dx, bottom + dy), fill=255)

    _paste_blurred(img, (sx0 + 14, arch_top + 8, sx1 + 14, bottom + 8), 14, stone_shadow, color=(0, 0, 0))
    # MaxFilter(7) only reaches 3px, so filtering a padded box around the
    # stone gives the same outline as filtering the whole canvas.
    ex0, ey0 = max(0, sx0 - 8), max(0, arch_top - 8)
    ex1, ey1 = min(WIDTH, sx1 + 9), min(HEIGHT, bottom + 9)
    edge = stone_mask.crop((ex0, ey0, ex1, ey1)).filter(ImageFilter.MaxFilter(7))
    img.paste((70, 72, 78), (ex0, ey0, ex1, ey1), edge)
    stone_fill = Image.new("RGB", img.size)
    sd = ImageDraw.Draw(stone_fill)
    for y in range(arch_top, bottom + 1):
        t = (y - arch_top) / (bottom - arch_top)
        g = int(158 - 45 * t)
        sd.line((sx0, y, sx1, y), fill=(g, g + 2, g + 6))
    img.paste(stone_fill, (0, 0), stone_mask)

    draw = ImageDraw.Draw(img)
    dark, light = (52, 54, 60), (190, 193, 198)

    def engraved(x: float, y: float, text: str, font: ImageFont.FreeTypeFont) -> None:
        draw.text((x + 1, y + 2), text, font=font, fill=light)
        draw.text((x, y), text, font=font, fill=dark)

    cx = (sx0 + sx1) / 2
    head_font, head = _fit_line(f"here lies @{q.username}", SERIF_BOLD, 470, 38, 16)
    engraved(cx - head_font.getlength(head) / 2, 120, head, head_font)

    sub_font = _font(SERIF_ITALIC, 26)
    engraved(cx - sub_font.getlength("last words:") / 2, 180, "last words:", sub_font)

    draw.line((cx - 120, 228, cx + 120, 228), fill=dark, width=2)
    draw.line((cx - 120, 230, cx + 120, 230), fill=light, width=1)

    font, lines, lh = _fit(f"“{q.text}”", SERIF, 480, 520 - 252, 40, 16)
    y = 252 + ((520 - 252) - len(lines) * lh) / 2
    for line in lines:
        engraved(cx - font.getlength(line) / 2, y, line, font)
        y += lh

    # Grass in front of everything
    draw.rectangle((0, 560, WIDTH, HEIGHT), fill=(20, 42, 22))
    draw.ellipse((-200, 535, WIDTH + 200, 640), fill=(24, 50, 26))
    for _ in range(420):
        x = rng.randrange(-10, WIDTH + 10)
        base = rng.randrange(560, HEIGHT + 5)
        h = rng.randrange(12, 38)
        lean = rng.randrange(-8, 9)
        color = rng.choice(((38, 82, 36), (50, 104, 44), (30, 66, 30), (62, 120, 52)))
        draw.line((x, base, x + lean, base - h), fill=color, width=rng.choice((2, 2, 3)))
    return img


def _greentext_lines(q: QuoteData) -> list[str]:
    parts: list[str] = []
    for line in q.text.split("\n"):
        for piece in re.split(r"(?<=[.!?])\s+", line):
            piece = piece.lstrip(">").strip()
            if piece:
                parts.append(f">{piece}")
    return [f">be @{q.username}", *parts]


def render_greentext(q: QuoteData) -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), (255, 255, 238))
    draw = ImageDraw.Draw(img)
    draw.rectangle((24, 24, WIDTH - 24, HEIGHT - 24), fill=(240, 224, 214), outline=(217, 191, 183), width=2)

    maroon, name_green, green = (128, 0, 0), (17, 119, 67), (120, 153, 34)
    header_font = _font(SANS, 22)
    name_font, name = _fit_line(q.display_name, SANS_BOLD, 420, 22, 14)
    stamp = q.created_at.astimezone(EASTERN).strftime("%m/%d/%y(%a)%H:%M:%S")
    x = 44
    draw.text((x, 42), name, font=name_font, fill=name_green)
    x += name_font.getlength(name) + 12
    draw.text((x, 42), f"{stamp} No.{q.message_id}", font=header_font, fill=maroon)

    small = _font(SANS, 16)
    draw.text((44, 82), f"File: {q.username}.png (170x170)", font=small, fill=maroon)
    img.paste(_avatar(q, 170), (44, 110))

    tx0, tx1, ty0, ty1 = 240, WIDTH - 50, 110, HEIGHT - 44
    font, lines, lh = _fit("\n".join(_greentext_lines(q)), SANS, tx1 - tx0, ty1 - ty0, 38, 15, spacing=1.3)
    y = ty0
    for line in lines:
        draw.text((tx0, y), line, font=font, fill=green)
        y += lh
    return img


@dataclass(frozen=True)
class Style:
    label: str
    emoji: str
    render: Callable[[QuoteData], Image.Image]
    avatar_size: int | None = None  # None = style doesn't draw the avatar


STYLES: dict[str, Style] = {
    "classic": Style("Classic", "🖤", render_classic, avatar_size=512),
    "sunset": Style("Sunset", "🌅", render_sunset),
    "lastwords": Style("Last words", "🪦", render_last_words),
    "greentext": Style("Greentext", "🟩", render_greentext, avatar_size=256),
}
DEFAULT_STYLE = "classic"


@dataclass
class Rendered:
    file: discord.File
    render_ms: float
    encode_ms: float


def render_bytes(style: str, q: QuoteData) -> tuple[bytes, str, float, float]:
    """Render + encode. Returns (data, filename, render_ms, encode_ms)."""
    t0 = time.perf_counter()
    img = STYLES[style].render(q)
    t1 = time.perf_counter()
    buf = io.BytesIO()
    if style == "sunset":
        # Photo background: JPEG is way smaller and faster than PNG here.
        img.save(buf, format="JPEG", quality=90)
        filename = "quote.jpg"
    else:
        img.save(buf, format="PNG", optimize=False, compress_level=1)
        filename = "quote.png"
    t2 = time.perf_counter()
    return buf.getvalue(), filename, (t1 - t0) * 1000, (t2 - t1) * 1000


async def render_file(style: str, q: QuoteData) -> Rendered:
    data, filename, render_ms, encode_ms = await asyncio.to_thread(render_bytes, style, q)
    return Rendered(discord.File(io.BytesIO(data), filename=filename), render_ms, encode_ms)


def _log_timings(style: str, q: QuoteData, avatar: str, r: Rendered, send_ms: float) -> None:
    log.debug(
        "quote %s style=%s avatar=%s render=%.0fms encode=%.0fms send=%.0fms",
        q.message_id,
        style,
        avatar,
        r.render_ms,
        r.encode_ms,
        send_ms,
    )


async def fetch_avatar(asset: discord.Asset | None, size: int) -> bytes | None:
    if asset is None:
        return None
    try:
        return await asset.replace(format="png", size=size).read()
    except (discord.HTTPException, ValueError):
        return None


# ============================================
# Quote book (SQLite, same setup as warningsCog's warnings.db)
# ============================================

@dataclass(frozen=True)
class QuoteSource:
    """Where a quote came from, needed to add it to the book."""
    guild_id: int
    channel_id: int
    author_id: int


@dataclass(frozen=True)
class BookEntry:
    id: int
    guild_id: int
    channel_id: int
    message_id: int
    author_id: int
    author_display_name: str
    author_username: str
    text: str
    style: str
    added_by: int
    added_at: str

    @property
    def render_style(self) -> str:
        return self.style if self.style in STYLES else DEFAULT_STYLE

    def to_quote(self) -> QuoteData:
        return QuoteData(
            text=self.text,
            display_name=self.author_display_name,
            username=self.author_username,
            avatar=None,
            created_at=discord.utils.snowflake_time(self.message_id),
            message_id=self.message_id,
        )

    def to_source(self) -> QuoteSource:
        return QuoteSource(self.guild_id, self.channel_id, self.author_id)


_BOOK_COLUMNS = (
    "id, guild_id, channel_id, message_id, author_id, author_display_name, "
    "author_username, text, style, added_by, added_at"
)


class QuoteStore:
    def __init__(self) -> None:
        self._init_db()

    def _init_db(self) -> None:
        os.makedirs(DB_DIR, exist_ok=True)
        conn = sqlite3.connect(DB_PATH)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS quote_book (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                author_display_name TEXT NOT NULL,
                author_username TEXT NOT NULL,
                text TEXT NOT NULL,
                style TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                added_at TEXT NOT NULL,
                UNIQUE (guild_id, message_id)
            )
            """
        )
        conn.commit()

        # Migration from the old per-person saves (saved_quotes): keep the
        # earliest save of each message, with its saver as who added it. The
        # old table is renamed rather than dropped so nothing is lost, and the
        # rename means this only ever runs once.
        has_old = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'saved_quotes'"
        ).fetchone()
        if has_old:
            with conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO quote_book (guild_id, channel_id, message_id, author_id,
                        author_display_name, author_username, text, style, added_by, added_at)
                    SELECT guild_id, channel_id, message_id, author_id, author_display_name,
                        author_username, text, style, saver_id, saved_at
                    FROM (
                        SELECT *, ROW_NUMBER() OVER (
                            PARTITION BY guild_id, message_id ORDER BY saved_at, id
                        ) AS rn
                        FROM saved_quotes
                    )
                    WHERE rn = 1
                    ORDER BY saved_at, id
                    """
                )
                conn.execute("DROP INDEX IF EXISTS idx_saved_quotes_guild_saver")
                conn.execute("ALTER TABLE saved_quotes RENAME TO saved_quotes_premigration")
        conn.close()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(DB_PATH)

    def add(self, quote: QuoteData, source: QuoteSource, style: str, added_by: int) -> bool:
        """True if newly added, False if the message is already in the book."""
        conn = self._conn()
        cur = conn.execute(
            "INSERT OR IGNORE INTO quote_book (guild_id, channel_id, message_id, author_id, "
            "author_display_name, author_username, text, style, added_by, added_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source.guild_id,
                source.channel_id,
                quote.message_id,
                source.author_id,
                quote.display_name,
                quote.username,
                quote.text,
                style,
                added_by,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    def get(self, guild_id: int, message_id: int) -> BookEntry | None:
        conn = self._conn()
        row = conn.execute(
            f"SELECT {_BOOK_COLUMNS} FROM quote_book WHERE guild_id = ? AND message_id = ?",
            (guild_id, message_id),
        ).fetchone()
        conn.close()
        return BookEntry(*row) if row else None

    def random_in(self, guild_id: int) -> BookEntry | None:
        # One row per message, so every quote is equally likely.
        conn = self._conn()
        row = conn.execute(
            f"SELECT {_BOOK_COLUMNS} FROM quote_book WHERE guild_id = ? ORDER BY RANDOM() LIMIT 1",
            (guild_id,),
        ).fetchone()
        conn.close()
        return BookEntry(*row) if row else None

    def remove(self, guild_id: int, message_id: int) -> int:
        conn = self._conn()
        cur = conn.execute(
            "DELETE FROM quote_book WHERE guild_id = ? AND message_id = ?", (guild_id, message_id)
        )
        conn.commit()
        conn.close()
        return cur.rowcount


def _is_mod(user: discord.abc.User) -> bool:
    return isinstance(user, discord.Member) and any(r.id == MOD_ROLE_ID for r in user.roles)


# ============================================
# Buttons
# ============================================

class StyleButton(discord.ui.Button["QuoteView"]):
    def __init__(self, key: str, style: Style):
        super().__init__(label=style.label, emoji=style.emoji, style=discord.ButtonStyle.secondary, row=0)
        self.key = key

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.switch(interaction, self.key)


class QuoteBookButton(discord.ui.Button["QuoteView"]):
    def __init__(self) -> None:
        super().__init__(label="Quote Book", emoji="📖", style=discord.ButtonStyle.success, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.add_to_book(interaction)


class DeleteButton(discord.ui.Button["QuoteView"]):
    def __init__(self) -> None:
        super().__init__(label="Delete", emoji="🗑️", style=discord.ButtonStyle.danger, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.delete(interaction)


class QuoteView(discord.ui.View):
    def __init__(
        self,
        quote: QuoteData,
        current: str,
        avatar_asset: discord.Asset | None,
        source: QuoteSource,
        store: QuoteStore,
        invoker_id: int,
        deletable: bool = False,
    ):
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.quote = quote
        self.current = current
        self.avatar_asset = avatar_asset
        self.source = source
        self.store = store
        # Only whoever ran the command can restyle; the book button is open to all.
        self.invoker_id = invoker_id
        # Avatar bytes per size, fetched at most once each, so switching
        # styles never re-downloads.
        self._avatars: dict[int, bytes | None] = {}
        self.message: discord.Message | None = None
        self._lock = asyncio.Lock()
        for key, style in STYLES.items():
            self.add_item(StyleButton(key, style))
        self.add_item(QuoteBookButton())
        if deletable:
            self.add_item(DeleteButton())
        self._sync_buttons()

    async def quote_for(self, style: str) -> tuple[QuoteData, str]:
        """Quote data with the avatar size this style wants, plus a label
        for the timing log (fetch time, "cached", or "none")."""
        size = STYLES[style].avatar_size
        if size is None:
            return self.quote, "none"
        label = "cached"
        if size not in self._avatars:
            t0 = time.perf_counter()
            self._avatars[size] = await fetch_avatar(self.avatar_asset, size)
            label = f"{(time.perf_counter() - t0) * 1000:.0f}ms"
        return replace(self.quote, avatar=self._avatars[size]), label

    def _sync_buttons(self) -> None:
        for item in self.children:
            if isinstance(item, StyleButton):
                active = item.key == self.current
                item.disabled = active
                item.style = discord.ButtonStyle.primary if active else discord.ButtonStyle.secondary

    async def switch(self, interaction: discord.Interaction, key: str) -> None:
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message(
                "only whoever made this one can restyle it. run `=quote` yourself!", ephemeral=True
            )
            return
        await interaction.response.defer()
        async with self._lock:
            if key == self.current:
                return
            try:
                quote, avatar = await self.quote_for(key)
                rendered = await render_file(key, quote)
            except Exception:
                log.exception("quote re-render failed (style=%s)", key)
                await interaction.followup.send("couldn't redo that one, sorry. try another style?", ephemeral=True)
                return
            self.current = key
            self._sync_buttons()
            t0 = time.perf_counter()
            try:
                await interaction.edit_original_response(attachments=[rendered.file], view=self)
            except discord.HTTPException:
                log.warning("couldn't edit quote message", exc_info=True)
            _log_timings(key, quote, avatar, rendered, (time.perf_counter() - t0) * 1000)

    async def add_to_book(self, interaction: discord.Interaction) -> None:
        # Goes in the server's book in whatever style is showing right now.
        if self.store.add(self.quote, self.source, self.current, interaction.user.id):
            text = "added to the quote book 📖"
        else:
            text = "that one's already in the quote book"
        await interaction.response.send_message(text, ephemeral=True)

    async def delete(self, interaction: discord.Interaction) -> None:
        entry = self.store.get(self.source.guild_id, self.quote.message_id)
        if entry is None:
            await interaction.response.send_message("that one's already out of the quote book", ephemeral=True)
            return
        user = interaction.user
        if user.id not in (entry.author_id, entry.added_by) and not _is_mod(user):
            await interaction.response.send_message("that one's not yours to delete 👀", ephemeral=True)
            return
        self.store.remove(entry.guild_id, entry.message_id)
        await interaction.response.send_message("gone, took it out of the quote book 🗑️", ephemeral=True)
        # Take the posted image down too.
        self.stop()
        try:
            await interaction.message.delete()
        except (discord.HTTPException, AttributeError):
            pass

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        try:
            await self.message.edit(view=None)
        except discord.HTTPException:
            pass


# ============================================
# Cog
# ============================================

class QuoteError(Exception):
    """User-facing problem; the message gets shown as-is."""


class QuoteCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.store = QuoteStore()

    async def avatar_asset_for(self, guild: discord.Guild, author_id: int) -> discord.Asset | None:
        """Fresh avatar for re-renders; default avatar if they left."""
        member = guild.get_member(author_id)
        if member is None:
            try:
                member = await guild.fetch_member(author_id)
            except discord.HTTPException:
                member = None
        if member is not None:
            return member.display_avatar
        try:
            user = self.bot.get_user(author_id) or await self.bot.fetch_user(author_id)
        except discord.HTTPException:
            return None
        return user.default_avatar

    async def _channel_from_link(self, ctx: commands.Context, guild_id: int, channel_id: int):
        if ctx.guild is None or guild_id != ctx.guild.id:
            raise QuoteError("that link's from a different server, I can only quote stuff from here")
        channel = ctx.guild.get_channel_or_thread(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                raise QuoteError("can't find that channel, or I can't see it")
        if not isinstance(channel, discord.abc.Messageable) or getattr(channel, "guild", None) != ctx.guild:
            raise QuoteError("that link doesn't point at a message I can grab")

        # Don't let people quote out of channels they can't read themselves.
        mine = channel.permissions_for(ctx.guild.me)
        theirs = channel.permissions_for(ctx.author)
        if not (theirs.view_channel and theirs.read_message_history):
            raise QuoteError("you can't see that channel, so neither can I 👀")
        if not (mine.view_channel and mine.read_message_history):
            raise QuoteError("I can't read that channel, sorry")
        return channel

    async def _find_target(self, ctx: commands.Context, arg: str | None) -> discord.Message:
        arg = (arg or "").strip().strip("<>")
        if arg:
            link = MESSAGE_LINK_RE.search(arg)
            try:
                if link:
                    guild_id, channel_id, message_id = map(int, link.groups())
                    channel = await self._channel_from_link(ctx, guild_id, channel_id)
                    return await channel.fetch_message(message_id)
                if arg.isdigit():
                    return await ctx.channel.fetch_message(int(arg))
            except discord.NotFound:
                raise QuoteError("couldn't find that message, maybe it got deleted?")
            except discord.Forbidden:
                raise QuoteError("I'm not allowed to read that message")
            except discord.HTTPException:
                raise QuoteError("discord didn't give me that message, try again in a sec")
            raise QuoteError("that doesn't look like a message link or ID")

        ref = ctx.message.reference if ctx.interaction is None else None
        if ref is None or ref.message_id is None:
            raise QuoteError("reply to a message with `=quote`, or give me a message link/ID")
        if isinstance(ref.resolved, discord.Message):
            return ref.resolved
        try:
            return await ctx.channel.fetch_message(ref.message_id)
        except discord.HTTPException:
            raise QuoteError("couldn't grab the message you replied to, maybe it got deleted?")

    async def _build_quote(self, ctx: commands.Context, target: discord.Message) -> tuple[QuoteData, discord.Asset]:
        """Returns the quote data (no avatar yet) plus the avatar asset; the
        view fetches the avatar at whatever size each style needs."""
        text = prepare_text(target.clean_content)
        if not text:
            raise QuoteError("there's no text in that message to quote lol")

        author = target.author
        if ctx.guild is not None and not isinstance(author, discord.Member):
            author = ctx.guild.get_member(author.id) or author

        return QuoteData(
            text=text,
            display_name=author.display_name,
            username=author.name,
            avatar=None,
            created_at=target.created_at,
            message_id=target.id,
        ), author.display_avatar

    async def _fail(self, ctx: commands.Context, text: str) -> None:
        interaction = ctx.interaction
        if interaction is None:
            await ctx.reply(text, mention_author=False)
            return
        # Already deferred publicly, so swap the "thinking..." message for an
        # ephemeral one instead of yelling the error at the whole channel.
        try:
            await interaction.delete_original_response()
        except discord.HTTPException:
            pass
        await interaction.followup.send(text, ephemeral=True)

    @commands.hybrid_command(name="quote", description="Turn a message into a quote image")
    @app_commands.describe(message="Link or ID of the message to quote")
    @commands.guild_only()
    async def quote(self, ctx: commands.Context, *, message: str | None = None):
        await ctx.defer()
        try:
            target = await self._find_target(ctx, message)
            quote, avatar_asset = await self._build_quote(ctx, target)
        except QuoteError as e:
            await self._fail(ctx, str(e))
            return

        source = QuoteSource(ctx.guild.id, target.channel.id, target.author.id)
        view = QuoteView(quote, DEFAULT_STYLE, avatar_asset, source, self.store, ctx.author.id)
        try:
            styled, avatar = await view.quote_for(DEFAULT_STYLE)
            rendered = await render_file(DEFAULT_STYLE, styled)
        except Exception:
            log.exception("quote render failed for message %s", quote.message_id)
            view.stop()
            await self._fail(ctx, "something broke while making that, sorry. try again?")
            return

        t0 = time.perf_counter()
        view.message = await ctx.send(file=rendered.file, view=view)
        _log_timings(DEFAULT_STYLE, styled, avatar, rendered, (time.perf_counter() - t0) * 1000)

    # Plain `=quotes` (and `=quotes random`, the extra word is ignored) and
    # `/quotes random` all land here via the group's fallback.
    @commands.hybrid_group(
        name="quotes", fallback="random", invoke_without_command=True,
        description="Post a random quote from this server's quote book",
    )
    @commands.guild_only()
    async def quotes(self, ctx: commands.Context):
        await ctx.defer()
        entry = self.store.random_in(ctx.guild.id)
        if entry is None:
            await self._fail(ctx, "the quote book's empty. hit 📖 Quote Book under a quote to start it")
            return

        asset = await self.avatar_asset_for(ctx.guild, entry.author_id)
        view = QuoteView(
            entry.to_quote(), entry.render_style, asset, entry.to_source(), self.store,
            ctx.author.id, deletable=True,
        )
        try:
            styled, avatar = await view.quote_for(entry.render_style)
            rendered = await render_file(entry.render_style, styled)
        except Exception:
            log.exception("random quote render failed (entry %s)", entry.id)
            view.stop()
            await self._fail(ctx, "something broke while making that, sorry. try again?")
            return

        t0 = time.perf_counter()
        view.message = await ctx.send(file=rendered.file, view=view)
        _log_timings(entry.render_style, styled, avatar, rendered, (time.perf_counter() - t0) * 1000)


async def setup(bot: commands.Bot):
    await bot.add_cog(QuoteCog(bot))

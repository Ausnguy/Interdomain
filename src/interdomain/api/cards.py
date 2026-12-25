"""The picture and the tags a link to an event shows in a chat."""

import html
import io
import json
import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).parent / "assets"
WIDTH, HEIGHT = 1200, 630
GROUND, LAND, INK = "#ffcf1a", "#efb700", "#1a1a1a"
ACCENT = {"visibility_loss": "#c8200d", "origin_change": "#3a35c9", "flapping": "#00694d"}
GAP = 8.1
TURN = math.pi * (3 - math.sqrt(5))
KINDS = {"visibility_loss": "Visibility loss", "origin_change": "Origin change", "flapping": "Flapping"}


@lru_cache(maxsize=1)
def _world() -> dict:
    return json.loads((ASSETS / "world.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=16)
def _font(size: int, weight: int, width: int = 100) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(ASSETS / "archivo.woff2"), size)
    font.set_variation_by_axes([weight, width])
    return font


def _separate(a: list, b: list) -> None:
    dx, dy = (b[0] - a[0]) or 0.01, (b[1] - a[1]) or 0.01
    distance = math.hypot(dx, dy)
    overlap = a[2] + b[2] + 3 - distance

    if overlap > 0:
        share = b[2] ** 2 / (a[2] ** 2 + b[2] ** 2)
        a[0] -= dx / distance * overlap * share
        a[1] -= dy / distance * overlap * share
        b[0] += dx / distance * overlap * (1 - share)
        b[1] += dy / distance * overlap * (1 - share)


def dots(collectors: dict[str, list[float]]) -> list[tuple[float, float]]:
    """Same layout as frontend/src/spread.js."""
    world = _world()
    counts: dict[str, int] = {}

    for collector, times in collectors.items():
        city = world["collectors"].get(collector)

        if city:
            counts[city] = counts.get(city, 0) + len(times)

    blobs = [[*world["cities"][city], GAP * 0.56 * math.sqrt(n) + 4, city, n] for city, n in counts.items()]

    for round_ in range(260):
        for blob in blobs if round_ < 200 else ():
            home = world["cities"][blob[3]]
            blob[0] += (home[0] - blob[0]) * 0.02
            blob[1] += (home[1] - blob[1]) * 0.02

        for i, a in enumerate(blobs):
            for b in blobs[i + 1 :]:
                _separate(a, b)

    return [
        (
            x + GAP * 0.56 * math.sqrt(i + 0.5) * math.cos(i * TURN),
            y + GAP * 0.56 * math.sqrt(i + 0.5) * math.sin(i * TURN),
        )
        for x, y, _, _, n in blobs
        for i in range(n)
    ]


def _wrap(text: str, font, width: int, lines: int) -> list[str]:
    out = [""]

    for word in text.split():
        trial = f"{out[-1]} {word}".strip()

        if font.getlength(trial) <= width or not out[-1]:
            out[-1] = trial
        else:
            out.append(word)

    if len(out) > lines:
        out = [*out[: lines - 1], out[lines - 1].rstrip(" .,") + "…"]

    return out


def picture(event: dict) -> bytes:
    scale = 2  # drawn large and shrunk, for smooth edges
    image = Image.new("RGB", (WIDTH * scale, HEIGHT * scale), GROUND)
    draw = ImageDraw.Draw(image)
    world = _world()
    accent = ACCENT[event["kind"]]
    zoom = 0.9 * scale
    left, top = 150 * scale, 200 * scale

    def place(x: float, y: float) -> tuple[float, float]:
        return left + x * zoom, top + y * zoom

    for ring in world["land"]:
        draw.polygon([place(x, y) for x, y in ring], fill=LAND)

    for x, y in dots((event.get("spread") or {}).get("collectors", {})):
        cx, cy = place(x, y)
        r = 3.2 * zoom
        fill = "#ffffff" if event["kind"] == "visibility_loss" else accent
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill, outline=accent, width=round(1.7 * zoom))

    image = image.resize((WIDTH, HEIGHT), Image.LANCZOS)
    # Keep the map clear of the title.
    shade = Image.new("L", (1, HEIGHT))
    shade.putdata([max(0, min(255, round(255 * (1 - (y - 130) / 40)))) for y in range(HEIGHT)])
    image.paste(GROUND, (0, 0), shade.resize((WIDTH, HEIGHT)))
    draw = ImageDraw.Draw(image)

    size = 54 if len(event["summary"]) < 62 else 42
    title = _font(size, 800, 118)

    for n, line in enumerate(_wrap(event["summary"], title, WIDTH - 120, 3)):
        draw.text((60, 44 + n * size * 1.16), line, font=title, fill=INK)

    small = _font(27, 550)
    when = event["started_at"][:16].replace("T", " ") + " UTC"
    draw.text((60, HEIGHT - 62), f"{KINDS[event['kind']]}, {when}", font=small, fill=accent)
    draw.text((WIDTH - 60, HEIGHT - 62), f"Seen by {event['peers']} peers", font=small, fill=INK, anchor="ra")
    name = _font(30, 850, 125)
    draw.text((WIDTH - 60, HEIGHT - 100), "Interdomain", font=name, fill=INK, anchor="ra")
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def page(event: dict, site: str) -> str:
    """HTML with preview tags, served only to link-preview bots."""
    title = html.escape(event["summary"], quote=True)
    link = html.escape(f"{site}/event/{event['id']}", quote=True)
    facts = html.escape(
        f"{KINDS[event['kind']]}, started {event['started_at'][:16].replace('T', ' ')} UTC. "
        f"Seen by {event['peers']} peers.",
        quote=True,
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="description" content="{facts}">
<meta property="og:site_name" content="Interdomain">
<meta property="og:type" content="article">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{facts}">
<meta property="og:url" content="{link}">
<meta property="og:image" content="{html.escape(site, quote=True)}/v1/events/{event['id']}/card.png">
<meta property="og:image:width" content="{WIDTH}"><meta property="og:image:height" content="{HEIGHT}">
<meta name="twitter:card" content="summary_large_image">
</head><body><h1>{title}</h1><p>{facts}</p><p><a href="{link}">Open the event</a></p></body></html>
"""

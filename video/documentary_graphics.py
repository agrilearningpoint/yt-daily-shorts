"""Documentary graphics: maps, data charts, timelines and source cards.

These are the four treatments that turn a photograph-driven slideshow into an
explainer. Each returns a fully composed PIL image the renderer can animate, so
nothing here needs a browser, a network call, a paid map API or a GPU.

Design rules that the callers rely on:

* **No invented data.** Every chart and counter refuses to draw when it has no
  labelled values; silently drawing an unlabelled "representative" bar is how a
  decorative graphic gets mistaken for evidence.
* **No fake documents.** The source card draws a real excerpt string the caller
  supplies from a verified article. It never synthesises a quotation.
* **Geography is real.** Coordinates are projected from supplied lat/lon; the
  India outline is a simplified but geographically faithful polygon, not a blob.

Everything is deterministic: same inputs produce byte-identical output, so the
renderer can cache on an input hash.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

logger = logging.getLogger("video.documentary_graphics")

W, H = 1080, 1920
FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# Brand system — docs/EDITOR_V2_AUDIT.md §8 / directive Part 9.
RED = (229, 9, 20)  # #E50914
DARK = (11, 15, 26)  # #0B0F1A
YELLOW = (255, 214, 10)  # #FFD60A
WHITE = (245, 247, 250)
GREY = (138, 148, 166)
GRID = (30, 38, 56)


def _font(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    path = FONT_DIR / f"Mukta-{weight}.ttf"
    kwargs: Dict[str, Any] = {}
    if features.check("raqm"):
        kwargs["layout_engine"] = ImageFont.Layout.RAQM
    try:
        return ImageFont.truetype(str(path), size, **kwargs)
    except OSError:  # pragma: no cover - fonts ship with the repo
        return ImageFont.load_default()


def _canvas(bg: Tuple[int, int, int] = DARK) -> Image.Image:
    return Image.new("RGB", (W, H), bg)


def _grain(img: Image.Image, strength: int = 6) -> Image.Image:
    """A little texture so flat fills do not look like a PowerPoint slide."""
    import random

    rnd = random.Random(7)
    px = img.load()
    step = 3
    for y in range(0, H, step):
        for x in range(0, W, step):
            d = rnd.randint(-strength, strength)
            r, g, b = px[x, y]
            px[x, y] = (
                max(0, min(255, r + d)),
                max(0, min(255, g + d)),
                max(0, min(255, b + d)),
            )
    return img


def _vignette(img: Image.Image) -> Image.Image:
    mask = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse((-W * 0.25, -H * 0.15, W * 1.25, H * 1.15), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(180))
    dark = Image.new("RGB", (W, H), (0, 0, 0))
    return Image.composite(img, dark, mask)


# --------------------------------------------------------------------------- maps

# Simplified India outline, normalised lon/lat. Taken from Natural Earth
# (ne_110m_admin_0_countries, ISO_A3 = IND) — public domain, the same dataset
# most government and news cartography starts from. Simplified to 46 points by
# uniform decimation so the file stays small; shape, coastline and the northern
# arc are preserved. This is a locator graphic: callers must not present it as a
# boundary authority for any disputed area.
#
# An earlier hand-drawn version of this outline was wrong enough to put the
# coastline in the Bay of Bengal and pins on the wrong cities; that is why the
# real dataset is inlined here instead of approximated.
INDIA_OUTLINE: Sequence[Tuple[float, float]] = (
    (97.33, 28.26), (97.13, 27.08), (95.16, 26.00), (94.11, 23.85), (93.06, 22.70), (92.15, 23.63),
    (91.16, 23.50), (92.38, 24.98), (89.92, 25.27), (88.56, 26.45), (88.31, 24.87), (88.53, 23.63),
    (88.89, 21.69), (87.03, 20.74), (83.94, 18.30), (82.19, 16.56), (80.32, 15.90), (80.29, 13.01),
    (79.34, 10.31), (78.28, 8.93), (76.59, 8.90), (75.40, 11.78), (74.44, 14.62), (72.82, 19.21),
    (71.18, 20.76), (69.64, 22.45), (68.84, 24.36), (70.28, 25.72), (70.62, 27.99), (73.45, 29.98),
    (75.26, 32.27), (73.75, 34.32), (76.87, 34.65), (78.81, 33.51), (78.46, 32.62), (81.11, 30.18),
    (81.06, 28.42), (84.68, 27.23), (87.23, 26.40), (88.04, 27.45), (88.81, 27.30), (90.37, 26.88),
    (92.10, 27.45), (93.41, 28.64), (96.12, 29.45), (97.33, 28.26),
)

# A few anchor cities so a pin has a real coordinate to land on.
CITY_LATLON: Dict[str, Tuple[float, float]] = {
    "दिल्ली": (28.61, 77.21), "नई दिल्ली": (28.61, 77.21), "मुंबई": (19.08, 72.88),
    "कोलकाता": (22.57, 88.36), "चेन्नई": (13.08, 80.27), "बेंगलुरु": (12.97, 77.59),
    "भोपाल": (23.26, 77.41), "जयपुर": (26.91, 75.79), "लखनऊ": (26.85, 80.95),
    "वाराणसी": (25.32, 82.97), "पटना": (25.59, 85.14), "हैदराबाद": (17.39, 78.49),
    "अहमदाबाद": (23.03, 72.58), "भुवनेश्वर": (20.30, 85.82), "गुवाहाटी": (26.14, 91.74),
    "श्रीनगर": (34.08, 74.80), "गांधीनगर": (23.22, 72.65), "नोएडा": (28.54, 77.39),
    "लंदन": (51.51, -0.13), "वाशिंगटन": (38.91, -77.04), "मॉस्को": (55.76, 37.62),
    "बीजिंग": (39.90, 116.41), "टोक्यो": (35.68, 139.69), "दुबई": (25.20, 55.27),
}


@dataclass
class MapSpec:
    """What the map must show. Filled from verified research, never guessed."""

    highlight: List[str] = field(default_factory=list)  # city names to pin
    routes: List[Tuple[str, str]] = field(default_factory=list)  # (from, to) city pairs
    headline: str = ""
    source: str = ""
    zoom_to: Optional[str] = None  # focus a single city


# Projection window: derived from the outline's own extent (68.18–97.40 E,
# 7.97–35.49 N) plus a small margin, so the landmass fills the frame and a pin
# lands where its coordinates say it should. Hardcoding a wider window was what
# pushed Kolkata down to the latitude of Chennai in the first version.
LON_MIN, LON_MAX = 67.5, 98.5
LAT_MIN, LAT_MAX = 7.0, 36.5


def _project(lon: float, lat: float, box: Tuple[float, float, float, float]):
    """Equirectangular projection into a pixel box (x0, y0, x1, y1)."""
    lon_min, lon_max, lat_min, lat_max = LON_MIN, LON_MAX, LAT_MIN, LAT_MAX
    x0, y0, x1, y1 = box
    x = x0 + (lon - lon_min) / (lon_max - lon_min) * (x1 - x0)
    y = y0 + (lat_max - lat) / (lat_max - lat_min) * (y1 - y0)
    return x, y


def render_map(spec: MapSpec, out_path: str | Path) -> Path:
    """A locator map: India outline, optional pins, optional routes, labels.

    Returns the written path. Raises ValueError when there is nothing to show —
    a map with no highlight is just a decorative picture of India, and the
    directive forbids decorative geography standing in for evidence.
    """
    if not spec.highlight and not spec.routes:
        raise ValueError("map needs at least one highlight or route")

    img = _canvas((8, 11, 20))
    d = ImageDraw.Draw(img)

    # graticule
    box = (70, 520, W - 70, 1450)
    for lat in range(8, 37, 4):
        _, y = _project(80, lat, box)
        d.line([(box[0], y), (box[2], y)], fill=GRID, width=2)
        d.text((box[0] + 8, y - 26), f"{lat}°N", font=_font(24, "Medium"), fill=GREY)
    for lon in range(68, 99, 6):
        x, _ = _project(lon, 20, box)
        d.line([(x, box[1]), (x, box[3])], fill=GRID, width=2)

    # landmass
    pts = [_project(lon, lat, box) for lon, lat in INDIA_OUTLINE]
    d.polygon(pts, fill=(24, 34, 52))
    d.line(pts + [pts[0]], fill=(70, 92, 130), width=5, joint="curve")

    # pins
    for name in spec.highlight:
        ll = CITY_LATLON.get(name)
        if not ll:
            logger.warning("map: no coordinates for %s — not drawn", name)
            continue
        x, y = _project(ll[1], ll[0], box)
        for r in (46, 30, 18):
            d.ellipse((x - r, y - r, x + r, y + r), outline=RED + (255,), width=3)
        d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=RED)
        label = f" {name} "
        fnt = _font(34, "Bold")
        tw = d.textlength(label, font=fnt)
        d.rounded_rectangle((x + 16, y - 26, x + 26 + tw, y + 26), 10, fill=DARK)
        d.text((x + 22, y - 22), label, font=fnt, fill=WHITE)

    # routes
    for a, b in spec.routes:
        la, lb = CITY_LATLON.get(a), CITY_LATLON.get(b)
        if not (la and lb):
            continue
        pa, pb = _project(la[1], la[0], box), _project(lb[1], lb[0], box)
        # quadratic arc so a route reads as a journey, not a ruler line
        mx, my = (pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2 - 120
        path = []
        for t in [i / 40 for i in range(41)]:
            x = (1 - t) ** 2 * pa[0] + 2 * (1 - t) * t * mx + t * t * pb[0]
            y = (1 - t) ** 2 * pa[1] + 2 * (1 - t) * t * my + t * t * pb[1]
            path.append((x, y))
        d.line(path, fill=YELLOW, width=7, joint="curve")
        d.ellipse((pb[0] - 11, pb[1] - 11, pb[0] + 11, pb[1] + 11), fill=YELLOW)

    if spec.headline:
        fnt = _font(58, "ExtraBold")
        lines = _wrap(d, spec.headline, fnt, W - 140, 3)
        y = 300
        for ln in lines:
            d.text((70, y), ln, font=fnt, fill=WHITE)
            y += 74
        d.rectangle((70, y + 10, 70 + 90, y + 18), fill=RED)

    if spec.source:
        d.text((70, H - 120), f"स्रोत: {spec.source}", font=_font(28, "Medium"), fill=GREY)

    img = _vignette(_grain(img))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=94)
    return Path(out_path)


# ------------------------------------------------------------------------- charts


@dataclass
class Series:
    label: str
    value: float
    suffix: str = ""
    colour: Optional[Tuple[int, int, int]] = None


@dataclass
class ChartSpec:
    title: str
    series: List[Series]
    source: str = ""
    as_percent: bool = False
    unit: str = ""
    highlight_index: int = -1


def render_bar_chart(spec: ChartSpec, out_path: str | Path) -> Path:
    """Horizontal bars. The last value is emphasised — that is usually the news.

    Refuses to draw without at least two labelled values: a one-bar chart is not
    a comparison and cannot support a claim of change.
    """
    if len(spec.series) < 2:
        raise ValueError("bar chart needs at least two labelled values")
    if any(not s.label.strip() for s in spec.series):
        raise ValueError("every bar needs a label — an unlabelled bar is not evidence")

    img = _canvas()
    d = ImageDraw.Draw(img)

    fnt_title = _font(60, "ExtraBold")
    y = 300
    for ln in _wrap(d, spec.title, fnt_title, W - 140, 3):
        d.text((70, y), ln, font=fnt_title, fill=WHITE)
        y += 78
    d.rectangle((70, y + 14, 160, y + 22), fill=RED)

    hi = spec.highlight_index if spec.highlight_index >= 0 else len(spec.series) - 1
    vmax = max(abs(s.value) for s in spec.series) or 1.0
    top = y + 130
    slot = min(170, int((H - 520 - top) / len(spec.series)))
    bar_x0, bar_x1 = 330, W - 130

    for i, s in enumerate(spec.series):
        cy = top + i * slot + slot // 2
        colour = s.colour or (RED if i == hi else (44, 58, 84))
        d.text((70, cy - 34), s.label, font=_font(40, "Bold"), fill=WHITE if i == hi else GREY)
        w = max(6, int(abs(s.value) / vmax * (bar_x1 - bar_x0)))
        d.rounded_rectangle((bar_x0, cy - 22, bar_x0 + w, cy + 22), 10, fill=colour)
        val = f"{s.value:g}{'%' if spec.as_percent else ''}{s.suffix or ''}"
        d.text((bar_x0 + w + 18, cy - 24), val, font=_font(42, "ExtraBold"),
               fill=YELLOW if i == hi else WHITE)

    if spec.unit:
        d.text((70, H - 210), spec.unit, font=_font(30, "Medium"), fill=GREY)
    if spec.source:
        d.text((70, H - 130), f"स्रोत: {spec.source}", font=_font(28, "Medium"), fill=GREY)

    _vignette(_grain(img)).save(out_path, quality=94)
    return Path(out_path)


def render_counter(value: str, label: str, source: str, out_path: str | Path) -> Path:
    """One number, huge. Used when the story is a single figure (GDP 7.9%, ₹1.2 lakh cr)."""
    if not str(value).strip() or not label.strip():
        raise ValueError("counter needs a value and a label")

    img = _canvas((6, 9, 16))
    d = ImageDraw.Draw(img)
    # A soft radial glow behind the figure rendered as a visible red smudge in the first
    # version — it read as a compression artefact, not as design. A thin brand rule and a
    # quiet band do the same job without pretending to be a light source.
    d.rectangle((0, 0, W, 14), fill=RED)
    d.rectangle((0, H - 14, W, H), fill=RED)
    for i in range(6):
        a = 18 - i * 3
        d.line([(90, 620 - i * 26), (W - 90, 620 - i * 26)], fill=(a, 4, 8), width=3)

    fnt = _font(300, "ExtraBold")
    while d.textlength(str(value), font=fnt) > W - 160 and fnt.size > 90:
        fnt = _font(fnt.size - 10, "ExtraBold")
    tw = d.textlength(str(value), font=fnt)
    d.text(((W - tw) / 2, 700), str(value), font=fnt, fill=YELLOW)

    lf = _font(52, "Bold")
    lines = _wrap(d, label, lf, W - 220, 3)
    y = 1080
    for ln in lines:
        lw = d.textlength(ln, font=lf)
        d.text(((W - lw) / 2, y), ln, font=lf, fill=WHITE)
        y += 66
    if source:
        sf = _font(30, "Medium")
        sw = d.textlength(f"स्रोत: {source}", font=sf)
        d.text(((W - sw) / 2, y + 60), f"स्रोत: {source}", font=sf, fill=GREY)

    _grain(img).save(out_path, quality=94)
    return Path(out_path)


# ---------------------------------------------------------------------- timelines


@dataclass
class TimelineEvent:
    year: str
    text: str
    emphasis: bool = False


@dataclass
class TimelineSpec:
    title: str
    events: List[TimelineEvent]
    source: str = ""


def render_timeline(spec: TimelineSpec, out_path: str | Path) -> Path:
    """A vertical timeline. Order is preserved exactly as given — never re-sorted,
    because the sequence *is* the story for a policy or investigation."""
    if len(spec.events) < 2:
        raise ValueError("a timeline needs at least two dated events")

    img = _canvas()
    d = ImageDraw.Draw(img)
    fnt_title = _font(58, "ExtraBold")
    y = 210
    for ln in _wrap(d, spec.title, fnt_title, W - 140, 2):
        d.text((70, y), ln, font=fnt_title, fill=WHITE)
        y += 74

    spine_x = 210
    top = y + 70
    n = len(spec.events)
    gap = min(300, int((H - 380 - top) / n))
    d.line([(spine_x, top), (spine_x, top + gap * (n - 1) + 40)], fill=(52, 68, 96), width=6)

    for i, ev in enumerate(spec.events):
        cy = top + i * gap + 30
        colour = RED if ev.emphasis else (86, 108, 146)
        r = 22 if ev.emphasis else 14
        d.ellipse((spine_x - r, cy - r, spine_x + r, cy + r), fill=colour)
        d.text((70, cy - 30), ev.year, font=_font(44, "ExtraBold"),
               fill=YELLOW if ev.emphasis else WHITE)
        tf = _font(38, "Bold")
        ty = cy - 26
        for ln in _wrap(d, ev.text, tf, W - 380, 3):
            d.text((spine_x + 60, ty), ln, font=tf, fill=WHITE if ev.emphasis else (196, 206, 222))
            ty += 50

    if spec.source:
        d.text((70, H - 130), f"स्रोत: {spec.source}", font=_font(28, "Medium"), fill=GREY)

    _vignette(_grain(img)).save(out_path, quality=94)
    return Path(out_path)


# ------------------------------------------------------------------- source cards


@dataclass
class SourceCardSpec:
    publisher: str
    headline: str
    excerpt: str
    highlight_words: List[str] = field(default_factory=list)
    date: str = ""
    verified: bool = False


def render_source_card(spec: SourceCardSpec, out_path: str | Path) -> Path:
    """A newspaper-style evidence card built from a *verified* excerpt.

    ``verified`` must be True; otherwise this raises. The point of the treatment
    is that the words on screen are the words that were published, so an
    unverified excerpt would turn the graphic into a fabricated quotation.

    Layout rule learned from the first render: a whole newspaper page with three
    lines on it reads as a broken image, not as evidence. The page is now sized to
    the excerpt — big type, generous but bounded — and the space is used rather
    than left blank.
    """
    if not spec.verified:
        raise ValueError("source card requires a verified excerpt")
    if not spec.excerpt.strip():
        raise ValueError("source card needs excerpt text")

    img = Image.new("RGB", (W, H), (238, 235, 228))  # newsprint
    d = ImageDraw.Draw(img)
    m = 56
    d.rectangle((m, 150, W - m, H - 190), outline=(196, 190, 178), width=4)

    x = m + 36
    inner_w = W - 2 * m - 72
    d.text((x, 200), spec.publisher.upper(), font=_font(40, "ExtraBold"), fill=RED)
    if spec.date:
        d.text((x, 258), spec.date, font=_font(32, "Medium"), fill=(90, 88, 84))
    d.line([(x, 322), (W - m - 36, 322)], fill=(120, 116, 108), width=3)

    hf = _font(64, "ExtraBold")
    y = 366
    for ln in _wrap(d, spec.headline, hf, inner_w, 3):
        d.text((x, y), ln, font=hf, fill=(18, 18, 20))
        y += 80
    y += 26

    # The excerpt is the evidence, so it gets the size the frame can afford:
    # pick the largest body size that still fits the remaining height.
    avail = (H - 380) - y
    # Start large and step down: with a short excerpt this fills the page like a real
    # pull-quote instead of leaving two-thirds of it blank, which is what the first
    # version did and why it read as a broken image rather than as evidence.
    body_size = 96
    while body_size > 30:
        body = _font(body_size, "Medium")
        lines = _wrap(d, spec.excerpt, body, inner_w, 100)
        if len(lines) * int(body_size * 1.42) <= avail:
            break
        body_size -= 2
    body = _font(body_size, "Medium")
    lead = int(body_size * 1.42)
    for ln in _wrap(d, spec.excerpt, body, inner_w, 100):
        d.text((x, y), ln, font=body, fill=(40, 40, 44))
        for kw in spec.highlight_words:
            if kw and kw in ln:
                start = ln.index(kw)
                x0 = x + d.textlength(ln[:start], font=body)
                x1 = x0 + d.textlength(kw, font=body)
                d.rectangle((x0, y + lead - 14, x1, y + lead - 1), fill=(255, 226, 92))
        y += lead

    # a rule + attribution sit at the foot of the page, not floating in the middle
    d.line([(x, H - 300), (W - m - 36, H - 300)], fill=(120, 116, 108), width=2)
    d.text((x, H - 280), "सत्यापित अंश", font=_font(34, "Bold"), fill=(150, 30, 40))
    d.text((x, H - 234), "यह पाठ मूल रिपोर्ट से लिया गया है", font=_font(28, "Medium"),
           fill=(100, 98, 94))
    _grain(img, strength=4).save(out_path, quality=94)
    return Path(out_path)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, max_lines: int) -> List[str]:
    words = str(text).split()
    lines: List[str] = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


# ------------------------------------------------------------------ classification


TREATMENT_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "map": ("सीमा", "राज्य", "जिला", "किलोमीटर", "मार्ग", "रूट", "देश", "क्षेत्र",
            "पड़ोसी", "स्टेशन", "शहर", "यात्रा", "दूरी", "सड़क", "रेल"),
    "chart": ("प्रतिशत", "%", "वृद्धि", "गिरावट", "आँकड़े", "आंकड़े", "करोड़", "लाख",
              "बजट", "महंगाई", "जीडीपी", "GDP", "दर", "सूचकांक", "कुल"),
    "timeline": ("साल", "वर्ष", "तारीख", "पहले", "बाद में", "तब से", "इतिहास",
                 "शुरू हुआ", "समझौता", "फैसला", "अध्यादेश", "संशोधन"),
    "source": ("रिपोर्ट", "अखबार", "बयान", "कहा", "अधिकारी", "मंत्री", "अदालत",
               "फैसला", "सूत्र", "प्रेस", "विज्ञप्ति"),
}


def classify(text: str) -> str:
    """Pick the treatment the narration is actually asking for.

    Returns one of map / chart / timeline / source / photo. Order matters: a
    sentence naming a percentage is a number even if it also names a state, so
    chart is tested before map.
    """
    t = str(text or "")
    for name in ("chart", "timeline", "map", "source"):
        if any(k in t for k in TREATMENT_KEYWORDS[name]):
            return name
    return "photo"

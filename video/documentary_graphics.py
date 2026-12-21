"""Nitish Rajput-style Editorial Documentary Graphics Engine (1080x1920 Vertical Shorts).

Replaces noisy TV-news 'LIVE' / ticker clutter with clean, investigative documentary
visual hierarchy:
  * Minimal matte-glass top editorial bar (channel identity + date + slim progress bar)
  * Refined category pill + story counter ('01 / 08') without loud red spam
  * Editorial lower-third headline card with automatic highlighter emphasis on numbers/stats
  * Floating documentary Stat / Proof Callout cards for numbers, amounts, and percentages
  * Subtle source attribution strip ('स्रोत: ...') for journalistic credibility
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, features

from video.scene_composer import shape_devanagari

logger = logging.getLogger("video.documentary_graphics")

W, H = 1080, 1920
FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# Editorial Documentary Palette (Obsidian Matte + Gold/Amber + Subtle Category Accents)
DOC_CATEGORY_ACCENTS: Dict[str, Tuple[int, int, int]] = {
    "राष्ट्रीय": (234, 179, 8),       # Warm Documentary Gold
    "अंतरराष्ट्रीय": (56, 189, 248),  # Editorial Sky Blue
    "कारोबार": (16, 185, 129),        # Financial Emerald
    "अर्थव्यवस्था": (16, 185, 129),
    "रक्षा": (239, 68, 68),           # Strategic Crimson
    "विज्ञान": (167, 139, 250),       # Research Violet
    "खेल": (245, 158, 11),            # Amber
    "आज": (251, 146, 60),             # Saffron
    "बड़ी खबर": (239, 68, 68),        # Deep Crimson
    "विश्लेषण": (212, 175, 55),       # Classic Gold
    "default": (212, 175, 55),        # Classic Gold
}

# Regex to highlight numbers, currency, percentages, and years in Devanagari/Latin text
_HIGHLIGHT_TOKEN_RE = re.compile(
    r"^(₹?\d[\d,.\-]*%?|(?:19|20)\d{2}|करोड़|लाख|हज़ार|हजार|अरब|प्रतिशत)$"
)


def _get_font(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    path = FONT_DIR / f"Mukta-{weight}.ttf"
    kwargs = {}
    if features.check("raqm"):
        kwargs["layout_engine"] = ImageFont.Layout.RAQM
    try:
        return ImageFont.truetype(str(path), size, **kwargs)
    except OSError:
        return ImageFont.load_default()


def _wrap_lines(
    draw: ImageDraw.ImageDraw, text: str, fnt, max_w: int, max_lines: int = 2
) -> List[str]:
    words = text.split()
    lines: List[str] = []
    curr = ""
    for w in words:
        test = f"{curr} {w}".strip()
        if draw.textlength(test, font=fnt) <= max_w or not curr:
            curr = test
        else:
            lines.append(curr)
            curr = w
    if curr:
        lines.append(curr)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(",।") + "…"
    return lines


def _draw_highlighted_line(
    draw: ImageDraw.ImageDraw,
    x_start: float,
    y: float,
    line: str,
    fnt: ImageFont.FreeTypeFont,
    accent: Tuple[int, int, int],
) -> None:
    """Draw a Devanagari/Latin line with documentary marker highlights on key figures."""
    words = line.split()
    x = x_start
    space_w = draw.textlength(" ", font=fnt)
    for idx, word in enumerate(words):
        shaped = shape_devanagari(word)
        ww = draw.textlength(shaped, font=fnt)
        clean = word.strip(".,।!?:;()\"'")
        is_key = bool(_HIGHLIGHT_TOKEN_RE.match(clean)) or any(ch.isdigit() for ch in clean)
        if is_key and len(clean) >= 1:
            # Subtle warm documentary highlighter pill behind numbers/stats
            pad_x, pad_y = 8, 4
            draw.rounded_rectangle(
                [x - pad_x, y + pad_y, x + ww + pad_x, y + fnt.size + 6],
                radius=10,
                fill=(accent[0], accent[1], accent[2], 235),
            )
            draw.text((x, y), shaped, font=fnt, fill=(10, 14, 24, 255))
        else:
            draw.text(
                (x, y),
                shaped,
                font=fnt,
                fill=(248, 250, 252, 255),
                stroke_width=2,
                stroke_fill=(0, 0, 0, 185),
            )
        x += ww + (space_w if idx + 1 < len(words) else 0)


def compose_documentary_overlay(
    out_path: str,
    headline: str,
    category: str = "विश्लेषण",
    story_index: int = 0,
    total_stories: int = 1,
    date_str: str = "",
    is_hook: bool = False,
    channel_name: str = "BHARAT KI SOCH",
    source_label: str = "",
    editorial_tagline: str = "ख़बर नहीं, सच की पड़ताल",
) -> str:
    """Compose a clean 1080x1920 Nitish Rajput-style documentary transparent PNG overlay."""
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 0. CINEMATIC TOP & BOTTOM DARK GRADIENT SCRIM (keeps photo crystal-clear in middle, makes text razor-sharp)
    for y_top in range(0, 290, 4):
        alpha = int(175 * (1.0 - y_top / 290.0) ** 1.4)
        if alpha > 0:
            d.rectangle([0, y_top, W, min(290, y_top + 4)], fill=(6, 10, 20, alpha))
    for y_bot in range(1372, 1568, 4):
        frac = (y_bot - 1372) / float(1568 - 1372)
        alpha = int(165 * (frac ** 1.25))
        if alpha > 0:
            d.rectangle([0, y_bot, W, min(1568, y_bot + 4)], fill=(6, 10, 20, alpha))

    cat_clean = (category or "विश्लेषण").strip()
    accent = DOC_CATEGORY_ACCENTS.get(cat_clean, DOC_CATEGORY_ACCENTS["default"])

    # -----------------------------------------------------------------
    # 1. ULTRA-SLIM TOP PROGRESS BAR (clean documentary timeline)
    # -----------------------------------------------------------------
    if total_stories > 1 and not is_hook:
        progress = min(1.0, max(0.05, story_index / max(total_stories, 1)))
        d.rectangle([0, 0, W, 7], fill=(255, 255, 255, 35))
        d.rectangle([0, 0, int(W * progress), 7], fill=accent + (240,))

    # -----------------------------------------------------------------
    # 2. MINIMAL EDITORIAL HEADER BAR (no fake 'LIVE' red clutter)
    # -----------------------------------------------------------------
    d.rounded_rectangle([44, 52, W - 44, 128], radius=18, fill=(10, 14, 24, 210))
    d.rounded_rectangle([44, 52, W - 44, 128], radius=18, outline=(255, 255, 255, 35), width=2)
    # Left gold brand accent bar
    d.rounded_rectangle([54, 66, 62, 114], radius=4, fill=accent + (255,))

    fnt_brand = _get_font(34, "ExtraBold")
    d.text((78, 66), channel_name.upper(), font=fnt_brand, fill=(248, 250, 252, 245))

    if date_str:
        fnt_date = _get_font(28, "Medium")
        sd_date = shape_devanagari(date_str)
        dw = d.textlength(sd_date, font=fnt_date)
        d.text((W - 68 - dw, 70), sd_date, font=fnt_date, fill=(203, 213, 225, 225))
    elif editorial_tagline:
        fnt_tag = _get_font(26, "Medium")
        sd_tag = shape_devanagari(editorial_tagline)
        tw = d.textlength(sd_tag, font=fnt_tag)
        d.text((W - 68 - tw, 72), sd_tag, font=fnt_tag, fill=(212, 175, 55, 220))

    # -----------------------------------------------------------------
    # 3. REFINED CATEGORY TAG & STORY COUNTER (minimalist editorial pills)
    # -----------------------------------------------------------------
    pill_x = 44
    pill_y = 144
    if not is_hook and story_index > 0:
        counter_txt = f"{story_index:02d} / {max(total_stories, 1):02d}"
        fnt_cnt = _get_font(30, "ExtraBold")
        cw = d.textlength(counter_txt, font=fnt_cnt)
        d.rounded_rectangle(
            [pill_x, pill_y, pill_x + cw + 34, pill_y + 52],
            radius=12,
            fill=accent + (240,),
        )
        d.text((pill_x + 17, pill_y + 6), counter_txt, font=fnt_cnt, fill=(10, 14, 24, 255))
        pill_x += int(cw) + 46

    cat_label = shape_devanagari(cat_clean)
    fnt_cat = _get_font(30, "Bold")
    cat_w = d.textlength(cat_label, font=fnt_cat)
    d.rounded_rectangle(
        [pill_x, pill_y, pill_x + cat_w + 36, pill_y + 52],
        radius=12,
        fill=(15, 23, 42, 225),
        outline=accent + (180,),
        width=2,
    )
    d.text((pill_x + 18, pill_y + 6), cat_label, font=fnt_cat, fill=(248, 250, 252, 245))

    # -----------------------------------------------------------------
    # 4. EDITORIAL LOWER-THIRD HEADLINE CARD (with auto stat highlighter)
    # -----------------------------------------------------------------
    if headline and headline.strip():
        fnt_head = _get_font(58, "ExtraBold") if is_hook else _get_font(50, "Bold")
        lines = _wrap_lines(d, headline.strip(), fnt_head, W - 156, max_lines=2)
        line_h = 72 if is_hook else 64
        has_src = bool(source_label and source_label.strip())
        src_extra = 38 if has_src else 0
        box_h = len(lines) * line_h + 40 + src_extra
        # Cleanly positioned below captions (~y=1300) and above YouTube Shorts UI chrome (~y=1760)
        box_y = 1564 - box_h

        layout_mode = 0 if is_hook else (story_index % 4)
        # Subtle drop shadow shared across all layouts
        d.rounded_rectangle(
            [48, box_y + 4, W - 40, box_y + box_h + 4],
            radius=22 if layout_mode != 3 else 14,
            fill=(0, 0, 0, 135),
        )
        if layout_mode == 0:
            # Layout 0: Classic Documentary Matte Card + Left Accent Bar
            d.rounded_rectangle(
                [44, box_y, W - 44, box_y + box_h],
                radius=22,
                fill=(10, 14, 24, 236),
                outline=(255, 255, 255, 42),
                width=2,
            )
            d.rounded_rectangle(
                [44, box_y + 12, 56, box_y + box_h - 12],
                radius=6,
                fill=accent + (255,),
            )
        elif layout_mode == 1:
            # Layout 1: Top-Rule Broadcast Strap (crisp full-width thin accent rule)
            d.rounded_rectangle(
                [44, box_y, W - 44, box_y + box_h],
                radius=18,
                fill=(13, 19, 33, 240),
                outline=(accent[0], accent[1], accent[2], 95),
                width=2,
            )
            d.rounded_rectangle(
                [44, box_y, W - 44, box_y + 7],
                radius=4,
                fill=accent + (255,),
            )
        elif layout_mode == 2:
            # Layout 2: Deep Slate Split Card with Double Corner Accent
            d.rounded_rectangle(
                [44, box_y, W - 44, box_y + box_h],
                radius=20,
                fill=(15, 23, 42, 238),
                outline=(255, 255, 255, 50),
                width=2,
            )
            d.rounded_rectangle(
                [W - 56, box_y + 14, W - 44, box_y + box_h - 14],
                radius=6,
                fill=accent + (255,),
            )
        else:
            # Layout 3: Clean Floating Minimal Plate (borderless modern editorial)
            d.rounded_rectangle(
                [44, box_y, W - 44, box_y + box_h],
                radius=14,
                fill=(8, 12, 20, 224),
            )
            d.rectangle(
                [76, box_y + box_h - 6, 220, box_y + box_h - 2],
                fill=accent + (245,),
            )

        ty = box_y + 18
        for line in lines:
            _draw_highlighted_line(d, 76, ty, line, fnt_head, accent)
            ty += line_h

        if has_src:
            fnt_src = _get_font(26, "Medium")
            src_txt = shape_devanagari(f"स्रोत: {source_label.strip()[:42]}")
            d.text((76, ty + 4), src_txt, font=fnt_src, fill=(148, 163, 184, 220))

    # -----------------------------------------------------------------
    # 5. SEGMENTED BOTTOM TIMELINE DOTS (subtle editorial indicator)
    # -----------------------------------------------------------------
    if total_stories > 1 and not is_hook:
        bar_y = H - 56
        avail_w = W - 88
        gap = 8
        seg_w = max(6.0, (avail_w - (total_stories - 1) * gap) / total_stories)
        for idx in range(total_stories):
            x0 = 44 + idx * (seg_w + gap)
            x1 = x0 + seg_w
            fill_c = accent + (235,) if idx < story_index else (255, 255, 255, 55)
            d.rounded_rectangle([x0, bar_y, x1, bar_y + 6], radius=3, fill=fill_c)

    img.save(str(out_file), "PNG")
    return str(out_file)


def compose_stat_callout(
    out_path: str,
    stat_value: str,
    label: str = "मुख्य आंकड़ा",
    accent: Tuple[int, int, int] = (234, 179, 8),
) -> Optional[str]:
    """Create a sleek Nitish Rajput-style floating Stat/Proof Callout PNG chip."""
    if not stat_value or not stat_value.strip():
        return None
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    fnt_lbl = _get_font(26, "Bold")
    fnt_val = _get_font(66, "ExtraBold")

    tmp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    td = ImageDraw.Draw(tmp)
    val_s = shape_devanagari(stat_value.strip())
    lbl_s = shape_devanagari(label.strip())
    vw = td.textlength(val_s, font=fnt_val)
    lw = td.textlength(lbl_s, font=fnt_lbl)

    cw = min(W - 100, int(max(vw, lw) + 92))
    ch = 152

    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Shadow + obsidian matte body
    d.rounded_rectangle([4, 6, cw - 2, ch - 2], radius=22, fill=(0, 0, 0, 140))
    d.rounded_rectangle(
        [0, 0, cw - 6, ch - 8],
        radius=22,
        fill=(12, 17, 30, 238),
        outline=accent + (210,),
        width=3,
    )
    # Left gold bar
    d.rounded_rectangle([0, 14, 12, ch - 22], radius=6, fill=accent + (255,))
    d.text((34, 14), lbl_s, font=fnt_lbl, fill=accent + (245,))
    d.text((34, 48), val_s, font=fnt_val, fill=(255, 255, 255, 255))

    img.save(str(out_file), "PNG")
    return str(out_file)

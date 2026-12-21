"""Documentary & Broadcast Motion Graphics Engine for 1080x1920 Vertical Shorts.

Delegates to the Nitish Rajput-style Editorial Documentary graphics engine by default
(clean matte-glass header, auto-highlighted numbers/stats, source attribution strip,
and refined progress bar) while preserving full backward compatibility with all
existing callers and tests.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import ImageFont, features

from video.documentary_graphics import (
    DOC_CATEGORY_ACCENTS,
    compose_documentary_overlay,
    compose_stat_callout,
)

logger = logging.getLogger("video.motion_graphics")

W, H = 1080, 1920
FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# Retained for backward compatibility with any external imports
CATEGORY_COLORS: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int]]] = {
    k: (v, (10, 14, 24)) for k, v in DOC_CATEGORY_ACCENTS.items()
}


def _get_font(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    path = FONT_DIR / f"Mukta-{weight}.ttf"
    kwargs = {}
    if features.check("raqm"):
        kwargs["layout_engine"] = ImageFont.Layout.RAQM
    try:
        return ImageFont.truetype(str(path), size, **kwargs)
    except OSError:
        return ImageFont.load_default()


def _wrap_headline(draw, text: str, fnt, max_w: int, max_lines: int = 2) -> List[str]:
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
    return lines[:max_lines]


class MotionGraphicsEngine:
    """Generates clean documentary-grade transparent overlay cards and stat callouts."""

    def __init__(self, channel_name: str = "BHARAT KI SOCH"):
        self.channel_name = channel_name

    def compose_broadcast_overlay(
        self,
        out_path: str,
        headline: str,
        category: str,
        story_index: int,
        total_stories: int,
        date_str: str = "",
        is_hook: bool = False,
        source_label: str = "",
    ) -> str:
        """Compose a full 1080x1920 editorial documentary transparent PNG overlay."""
        return compose_documentary_overlay(
            out_path=out_path,
            headline=headline,
            category=category,
            story_index=story_index,
            total_stories=total_stories,
            date_str=date_str,
            is_hook=is_hook,
            channel_name=self.channel_name,
            source_label=source_label,
        )

    def compose_stat_card(
        self,
        out_path: str,
        stat_value: str,
        label: str = "मुख्य आंकड़ा",
        category: str = "विश्लेषण",
    ) -> Optional[str]:
        """Compose a floating documentary Stat / Proof Callout PNG chip."""
        accent = DOC_CATEGORY_ACCENTS.get((category or "").strip(), DOC_CATEGORY_ACCENTS["default"])
        return compose_stat_callout(
            out_path=out_path,
            stat_value=stat_value,
            label=label,
            accent=accent,
        )

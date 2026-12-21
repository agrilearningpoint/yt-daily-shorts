"""Word-synced Hindi captions: HarfBuzz/PIL documentary phrase PNGs + ASS + plain SRT export."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Sequence

logger = logging.getLogger("video.subtitles")

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_KEY_WORD_RE = re.compile(
    r"^(₹?\d[\d,.\-]*%?|(?:19|20)\d{2}|करोड़|लाख|हज़ार|हजार|अरब|प्रतिशत)$"
)


def _format_timestamp(seconds: float) -> str:
    """SRT timestamp HH:MM:SS,mmm"""
    ms_total = int(round(max(seconds, 0) * 1000))
    h, rem = divmod(ms_total, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_time(seconds: float) -> str:
    cs_total = int(round(max(seconds, 0) * 100))
    h, rem = divmod(cs_total, 360_000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_color(hex_color: str, alpha: str = "00") -> str:
    v = hex_color.lstrip("#")
    r, g, b = v[0:2], v[2:4], v[4:6]
    return f"&H{alpha}{b}{g}{r}".upper()


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    v = hex_color.lstrip("#")
    if len(v) != 6:
        return (255, 214, 10)
    return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))


def _escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")")


def group_words(
    words: Sequence[Dict[str, Any]], max_words: int = 3, max_chars: int = 20
) -> List[List[Dict[str, Any]]]:
    groups: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    for w in words:
        clip_changed = bool(
            cur
            and w.get("clip_idx") is not None
            and cur[-1].get("clip_idx") is not None
            and w.get("clip_idx") != cur[-1].get("clip_idx")
        )
        candidate = " ".join(x["word"] for x in cur + [w])
        if cur and (clip_changed or len(cur) >= max_words or len(candidate) > max_chars):
            groups.append(cur)
            cur = []
        cur.append(w)
        if w["word"].endswith(("।", ".", "?", "!", ",")):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


class SubtitleGenerator:
    """Creates subtitle files. Words are dicts: {word, start, end} in seconds (absolute)."""

    def generate_pil_caption_cues(
        self,
        words: Sequence[Dict[str, Any]],
        out_dir: str,
        highlight_color: str = "#FFD60A",
        width: int = 1080,
        height: int = 1920,
        font_size: int = 72,
        y_center: int = 1340,
    ) -> List[Dict[str, Any]]:
        """Render Devanagari-shaped documentary phrase captions via Pillow + HarfBuzz (raqm).

        Avoids libass Devanagari matra shaping defects on Linux FFmpeg builds while producing
        clean, calm Nitish Rajput-style phrase callouts (highlighting numbers/key words in gold).
        """
        from PIL import Image, ImageDraw, ImageFont, features
        from video.scene_composer import shape_devanagari

        out_root = Path(out_dir)
        out_root.mkdir(parents=True, exist_ok=True)

        font_path = FONT_DIR / "Mukta-ExtraBold.ttf"
        fkwargs: Dict[str, Any] = {}
        if features.check("raqm"):
            fkwargs["layout_engine"] = ImageFont.Layout.RAQM
        try:
            fnt = ImageFont.truetype(str(font_path), font_size, **fkwargs)
        except OSError:
            fnt = ImageFont.load_default()

        hl_rgb = _hex_to_rgb(highlight_color)
        groups = group_words(list(words), max_words=4, max_chars=26)
        cues: List[Dict[str, Any]] = []

        for gi, grp in enumerate(groups):
            start = float(grp[0]["start"])
            g_end = float(grp[-1]["end"])
            clip_end = grp[-1].get("clip_end")
            if gi + 1 < len(groups):
                same_clip = (
                    grp[-1].get("clip_idx") is None
                    or groups[gi + 1][0].get("clip_idx") is None
                    or grp[-1].get("clip_idx") == groups[gi + 1][0].get("clip_idx")
                )
                if same_clip:
                    g_end = max(g_end, min(float(groups[gi + 1][0]["start"]), g_end + 0.35))
            if clip_end is not None:
                g_end = min(g_end, float(clip_end))
            if g_end - start < 0.08:
                continue

            tokens = [str(w["word"]).strip() for w in grp if str(w["word"]).strip()]
            if not tokens:
                continue

            # Measure full phrase to render compact strip PNG (fast FFmpeg overlay)
            tmp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
            td = ImageDraw.Draw(tmp)
            shaped_tokens = [shape_devanagari(t) for t in tokens]
            space_w = td.textlength(" ", font=fnt)
            widths = [td.textlength(st, font=fnt) for st in shaped_tokens]
            total_w = sum(widths) + space_w * max(len(widths) - 1, 0)

            pad_x, pad_y = 34, 20
            box_w = min(width - 80, int(total_w + pad_x * 2))
            box_h = int(font_size + pad_y * 2 + 12)

            canvas = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
            d = ImageDraw.Draw(canvas)

            # Soft matte translucent pill behind phrase for effortless readability
            d.rounded_rectangle(
                [0, 0, box_w - 1, box_h - 1],
                radius=20,
                fill=(10, 14, 24, 195),
                outline=(255, 255, 255, 35),
                width=2,
            )

            x = max(pad_x, (box_w - total_w) / 2.0)
            y = pad_y - 4
            for raw_tok, sh_tok, tw in zip(tokens, shaped_tokens, widths):
                clean = raw_tok.strip(".,।!?:;()\"'")
                is_hl = bool(_KEY_WORD_RE.match(clean)) or any(ch.isdigit() for ch in clean)
                fill_c = hl_rgb + (255,) if is_hl else (255, 255, 255, 255)
                d.text(
                    (x, y),
                    sh_tok,
                    font=fnt,
                    fill=fill_c,
                    stroke_width=3,
                    stroke_fill=(0, 0, 0, 220),
                )
                x += tw + space_w

            png_path = out_root / f"cap_{gi:04d}.png"
            canvas.save(png_path, "PNG")
            cues.append(
                {
                    "png": str(png_path),
                    "start": round(start, 3),
                    "end": round(g_end, 3),
                    "x": int((width - box_w) / 2),
                    "y": int(y_center - box_h / 2),
                }
            )

        logger.info("Generated %d HarfBuzz/PIL documentary caption PNG cues in %s", len(cues), out_root)
        return cues

    def generate_ass(
        self,
        words: Sequence[Dict[str, Any]],
        output_path: str,
        highlight_color: str = "#FFD60A",
        font_name: str = "Mukta ExtraBold",
        width: int = 1080,
        height: int = 1920,
        font_size: int = 104,
        margin_v: int = 560,
    ) -> str:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,0,0,1,9,4,2,70,70,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        hl = _ass_color(highlight_color)
        lines = []
        groups = group_words(list(words))
        for gi, grp in enumerate(groups):
            g_end = grp[-1]["end"]
            clip_end = grp[-1].get("clip_end")
            if gi + 1 < len(groups):
                same_clip = (
                    grp[-1].get("clip_idx") is None
                    or groups[gi + 1][0].get("clip_idx") is None
                    or grp[-1].get("clip_idx") == groups[gi + 1][0].get("clip_idx")
                )
                if same_clip:
                    g_end = max(g_end, min(groups[gi + 1][0]["start"], g_end + 0.6))
            if clip_end is not None:
                g_end = min(g_end, float(clip_end))
            for wi, w in enumerate(grp):
                start = w["start"]
                end = grp[wi + 1]["start"] if wi + 1 < len(grp) else g_end
                if end - start < 0.05:
                    continue
                parts = []
                for wj, x in enumerate(grp):
                    token = _escape(x["word"])
                    if wj == wi:
                        parts.append(
                            f"{{\\c{hl}\\fscx108\\fscy108}}{token}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}"
                        )
                    else:
                        parts.append(token)
                pop = "{\\fad(60,0)}" if wi == 0 else ""
                lines.append(
                    f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Cap,,0,0,0,,{pop}{' '.join(parts)}"
                )
        out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
        logger.info("Generated ASS captions (%d groups): %s", len(groups), out)
        return str(out)

    def generate_srt_from_words(self, words: Sequence[Dict[str, Any]], output_path: str) -> str:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        blocks = []
        for i, grp in enumerate(group_words(list(words), max_words=6, max_chars=40), 1):
            blocks.append(
                f"{i}\n{_format_timestamp(grp[0]['start'])} --> {_format_timestamp(grp[-1]['end'])}\n"
                + " ".join(w["word"] for w in grp)
                + "\n"
            )
        out.write_text("\n".join(blocks), encoding="utf-8")
        return str(out)

    # Back-compat: scene-level SRT with estimated timings ---------------------
    def generate_srt(self, scenes: List[Dict[str, Any]], output_path: str) -> str:
        words: List[Dict[str, Any]] = []
        t = 0.0
        for scene in scenes:
            narration = scene.get("narration", "").strip()
            duration = float(scene.get("duration", 15.0))
            toks = narration.split()
            if not toks:
                t += duration
                continue
            step = duration / len(toks)
            for tok in toks:
                words.append({"word": tok, "start": t, "end": t + step})
                t += step
        return self.generate_srt_from_words(words, output_path)

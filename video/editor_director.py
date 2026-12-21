"""Editor Director agent: a different, professional edit every day that keeps learning.

* plan()   picks today's "edit recipe" (colour palette, cut effects, motion, grade, ticker, bumper style)
           from a style space. Options that scored well before are picked more often (simple bandit),
           yesterday's look is never repeated, and the reviewer's notes are applied.
* review() a reviewer agent (Gemini vision) watches a contact sheet of the finished video like a senior
           TV news editor and scores it 1-10 with concrete notes. Scores + notes are stored in
           data/editor_memory.json (kept between runs by the Actions cache) and steer the next plan().
"""

from __future__ import annotations

import base64
import json
import logging
import random
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger("video.editor")
MEMORY = Path("data/editor_memory.json")

STYLE_SPACE: Dict[str, List[Any]] = {
    # accent, dark, highlight (lower-third / badge / ticker colours) - broadcast palettes
    "palette": [
        [
            "#E50914",
            "#0B0F1A",
            "#FFD60A",
        ],  # BHARAT KI SOCH brand: red breaking + yellow highlight (fixed identity)
    ],
    "cut_fx": [
        ["punch"],
        ["whip"],
        ["flash"],
        ["punch", "whip"],
    ],  # story changes only; parts are clean cuts
    "motion": ["kenburns_in", "kenburns_mix", "parallax_pan", "slow_push"],
    "grade": ["cinematic_documentary", "cinematic_warm", "news_crisp", "cool_studio"],
    "zoom": [1.10, 1.14, 1.18],
    "vignette": [True, False],
    "ticker": [False],  # clean Nitish Rajput documentary framing without TV news ticker clutter
    "flash_color": ["white"],
}

GRADES = {
    "news_crisp": "eq=contrast=1.08:saturation=1.12:brightness=0.01,unsharp=5:5:0.6",
    "warm_film": "colorbalance=rs=0.05:gs=0.01:bs=-0.05,eq=contrast=1.05:saturation=1.08",
    "cool_studio": "colorbalance=rs=-0.03:bs=0.05,eq=contrast=1.07:saturation=1.05",
    "punchy": "eq=contrast=1.15:saturation=1.25,unsharp=5:5:0.8",
    "neutral": "eq=contrast=1.03:saturation=1.04",
    "broadcast_crisp": "eq=contrast=1.12:saturation=1.20:brightness=0.02,unsharp=5:5:0.8:5:5:0.4",
    "vivid_news": "eq=contrast=1.15:saturation=1.25,unsharp=5:5:0.9",
    "cinematic_warm": "colorbalance=rs=0.06:gs=0.02:bs=-0.04,eq=contrast=1.08:saturation=1.10",
    "punchy_hdr": "eq=contrast=1.18:saturation=1.22:brightness=0.01,unsharp=7:7:1.0",
    "cinematic_documentary": "colorbalance=rs=0.03:gs=0.01:bs=-0.03,eq=contrast=1.10:saturation=1.08:brightness=-0.01,unsharp=5:5:0.7",
}


def _load() -> Dict[str, Any]:
    try:
        return json.loads(MEMORY.read_text())
    except Exception:
        return {"runs": [], "option_scores": {}, "notes": []}


def _save(mem: Dict[str, Any]) -> None:
    MEMORY.parent.mkdir(parents=True, exist_ok=True)
    mem["runs"] = mem.get("runs", [])[-60:]
    mem["notes"] = mem.get("notes", [])[-12:]
    MEMORY.write_text(json.dumps(mem, ensure_ascii=False, indent=1))


class EditorDirector:
    def __init__(self, gemini_key: str = "", models: Optional[List[str]] = None):
        self.key = gemini_key
        self.models = models or [
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
        ]
        self.mem = _load()

    # ------------------------------------------------------------------ plan
    def plan(self, video_type: str = "news") -> Dict[str, Any]:
        scores = self.mem.get("option_scores", {})
        last = (self.mem.get("runs") or [{}])[-1].get("recipe", {})
        rng = random.Random(datetime.now(timezone.utc).strftime("%Y%m%d%H") + video_type)
        recipe: Dict[str, Any] = {}
        for key, options in STYLE_SPACE.items():
            weights = []
            for opt in options:
                s = scores.get(f"{key}={json.dumps(opt)}")
                w = (s["sum"] / s["n"]) if s and s.get("n") else 7.0  # unknown options get explored
                if opt == last.get(key) and len(options) > 1:
                    w *= 0.15  # never the same look two days running
                weights.append(max(w, 0.5) ** 2)
            recipe[key] = rng.choices(options, weights=weights, k=1)[0]
        recipe["notes"] = self.mem.get("notes", [])[-3:]
        logger.info(
            "Editor recipe: palette=%s fx=%s motion=%s grade=%s",
            recipe["palette"][0],
            recipe["cut_fx"],
            recipe["motion"],
            recipe["grade"],
        )
        return recipe

    @staticmethod
    def theme(recipe: Dict[str, Any], base: Any = None) -> dict:
        if isinstance(base, dict):
            t = dict(base)
        else:
            t = {"theme_name": str(base)} if base else {}
        # If base already provides a clear brand/creative palette, preserve it
        if isinstance(base, dict) and base.get("primary_color"):
            acc = base.get("primary_color")
            dark = base.get("background_color", "#0B0F1A")
            hi = base.get("caption_highlight", "#FFD60A")
        else:
            palette = recipe.get("palette", ["#E50914", "#0B0F1A", "#FFD60A"])
            if isinstance(palette, (list, tuple)) and len(palette) >= 3:
                acc, dark, hi = palette[0], palette[1], palette[2]
            elif isinstance(palette, (list, tuple)) and len(palette) > 0:
                acc = palette[0]
                dark = palette[1] if len(palette) > 1 else "#0B0F1A"
                hi = "#FFD60A"
            else:
                acc, dark, hi = "#E50914", "#0B0F1A", "#FFD60A"
        t.update(
            {
                "primary_color": acc,
                "background_color": dark,
                "secondary_color": dark,
                "caption_highlight": hi,
                "theme_name": t.get("theme_name") or f"editor-{acc}",
            }
        )
        return t

    def unify_creative_plan(
        self,
        creative_brief: Optional[Dict[str, Any]] = None,
        vfx_plan: Optional[List[Dict[str, Any]]] = None,
        motion_plan: Optional[List[Dict[str, Any]]] = None,
        video_type: str = "news",
    ) -> Dict[str, Any]:
        """Harmonizes CreativeDirector, VFX, and Motion Graphics into a unified master recipe."""
        recipe = self.plan(video_type)
        if creative_brief:
            if creative_brief.get("primary_color"):
                recipe["palette"] = [
                    creative_brief.get("primary_color", "#E50914"),
                    creative_brief.get("background_color", "#0B0F1A"),
                    creative_brief.get("caption_highlight", "#FFD60A"),
                ]
            if creative_brief.get("color_grade"):
                recipe["grade"] = creative_brief.get("color_grade")

        # Attach unified sub-plans
        recipe["vfx_plan"] = vfx_plan or []
        recipe["motion_plan"] = motion_plan or []
        return recipe

    # ---------------------------------------------------------------- review
    def review(
        self, video_path: str, recipe: Dict[str, Any], out_dir: str, learn: bool = True
    ) -> Dict[str, Any]:
        result: Dict[str, Any] = {"score": None, "notes": [], "bad_tiles": []}
        sheet = str(Path(out_dir) / "editor_sheet.jpg")
        try:
            try:
                dur = float(
                    subprocess.run(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-show_entries",
                            "format=duration",
                            "-of",
                            "csv=p=0",
                            video_path,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    ).stdout.strip()
                    or 120
                )
            except Exception:
                dur = 120.0
            rows = max(1, -(-int(dur // 3 + 1) // 8))
            subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    video_path,
                    "-vf",
                    f"fps=1/3,scale=200:-1,tile=8x{rows}",
                    "-frames:v",
                    "1",
                    sheet,
                ],
                capture_output=True,
                timeout=120,
            )
        except Exception:
            pass
        if self.key and Path(sheet).exists():
            prompt = (
                "You are the senior video editor of a top Indian TV news channel. This is a contact sheet "
                "(one frame every 3 s) of today's vertical Hindi news Short. Judge it like a pro: "
                "eye-catching? professional motion graphics? images relevant and varied? text readable? "
                "boring or repetitive? Also check Shorts editing rules: the first frame (tile 0) must hook instantly with a "
                "big readable headline and a strong picture (no logo/intro card first); a visual change at least every "
                "2-3 s; no two neighbouring tiles look the same; captions never cover faces; the last tile should loop "
                "back into the start. Tiles are numbered left-to-right, top-to-bottom from 0 (tile n = second 3n). "
                "List tiles whose PICTURE is irrelevant, generic (random building/plane/stock), repeated, "
                'blurry or a screenshot. Reply JSON only: {"score": 1-10, "bad_tiles": [numbers], '
                '"notes": [3 short concrete improvement instructions for tomorrow\'s edit]}'
            )
            body = {
                "contents": [
                    {
                        "parts": [
                            {"text": prompt},
                            {
                                "inline_data": {
                                    "mime_type": "image/jpeg",
                                    "data": base64.b64encode(Path(sheet).read_bytes()).decode(),
                                }
                            },
                        ]
                    }
                ],
                "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
            }
            for m in self.models:
                try:
                    r = requests.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                        params={"key": self.key},
                        json=body,
                        timeout=60,
                    )
                    if r.status_code != 200:
                        continue
                    txt = "".join(
                        p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"]
                    )
                    data = json.loads(txt[txt.find("{") : txt.rfind("}") + 1])
                    raw_score = data.get("score")
                    try:
                        sc = (
                            max(1.0, min(10.0, float(raw_score))) if raw_score is not None else None
                        )
                    except (TypeError, ValueError):
                        sc = None
                    result = {
                        "score": sc,
                        "notes": [str(n) for n in (data.get("notes") or [])][:3],
                        "bad_tiles": [
                            int(x) for x in (data.get("bad_tiles") or []) if str(x).isdigit()
                        ][:12],
                    }
                    break
                except Exception as exc:
                    logger.debug("editor review %s failed: %s", m, exc)
        if learn:
            self._learn(recipe, result)
        logger.info("Editor review: score=%s notes=%s", result["score"], result["notes"])
        return result

    def _learn(self, recipe: Dict[str, Any], result: Dict[str, Any]) -> None:
        mem = self.mem
        clean = {k: v for k, v in recipe.items() if k in STYLE_SPACE}
        mem.setdefault("runs", []).append(
            {
                "at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
                "recipe": clean,
                "score": result.get("score"),
            }
        )
        if result.get("score"):
            for k, v in clean.items():
                s = mem.setdefault("option_scores", {}).setdefault(
                    f"{k}={json.dumps(v)}", {"sum": 0.0, "n": 0}
                )
                s["sum"] += result["score"]
                s["n"] += 1
        mem.setdefault("notes", []).extend(n for n in result.get("notes", []) if isinstance(n, str))
        _save(mem)

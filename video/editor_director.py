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

from video.deterministic_inspection import scene_at, scene_map, read_stream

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
    "grade": ["news_crisp", "warm_film", "cool_studio", "punchy", "neutral"],
    "zoom": [1.10, 1.14, 1.18],
    "vignette": [True, False],
    "ticker": [True],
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


    # ---------------------------------------------------------- readable review frames
    SHEET_FRAME_W = 540  # was 200: at 200 px wide a matra is a smudge and a caption is unreadable
    SHEET_COLS = 3

    def review_frames(
        self,
        video_path: str,
        out_dir: str,
        timestamps: Optional[List[float]] = None,
        duration: float = 0.0,
        per_sheet: int = 6,
    ) -> List[str]:
        """Extract readable frames and tile them into numbered contact sheets.

        The old review shipped ONE sheet of 200-px thumbnails, one per 3 s. At that
        size the reviewer could not see a clipped matra, a caption over a face, or a
        graphic that appears for half a second — so it judged "looks repetitive" and
        returned a number. The directive (Part 11) requires frames a human could use.

        Frames are cut at the MIDPOINT of each scene when a timeline is supplied,
        because a scene's midpoint shows what the scene actually is; sampling only on
        a 3-second grid can land twice inside one shot and never inside the next.

        Returns the sheet paths, in order.
        """
        w = self.SHEET_FRAME_W
        h = int(w * 1920 / 1080)
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        if not timestamps:
            if not duration:
                return []
            step = 2.5
            timestamps = [round(step / 2 + i * step, 2) for i in range(int(duration // step) + 1)]
        timestamps = [t for t in timestamps if t < (duration or t + 1)]
        frames: List[tuple[float, str]] = []
        for i, t in enumerate(timestamps):
            dest = out / f"review_frame_{i:03d}_{t:05.1f}s.jpg"
            if not dest.exists():
                try:
                    subprocess.run(
                        ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{t:.3f}",
                         "-i", video_path, "-frames:v", "1", "-q:v", "3", str(dest)],
                        capture_output=True, timeout=60,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("frame %s failed: %s", t, exc)
            if dest.exists() and dest.stat().st_size > 2000:
                frames.append((t, str(dest)))
        if not frames:
            return []

        # tile, with the timestamp burned into each cell
        try:
            from PIL import Image, ImageDraw
        except ImportError:  # pragma: no cover
            return []
        sheets: List[str] = []
        cols = self.SHEET_COLS
        for s_i in range(0, len(frames), per_sheet):
            chunk = frames[s_i : s_i + per_sheet]
            rows = max(1, -(-len(chunk) // cols))
            sheet = Image.new("RGB", (cols * w, rows * (h + 34)), (10, 12, 18))
            d = ImageDraw.Draw(sheet)
            for k, (t, fpath) in enumerate(chunk):
                try:
                    im = Image.open(fpath).convert("RGB").resize((w, h))
                except Exception:  # noqa: BLE001
                    continue
                x, y = (k % cols) * w, (k // cols) * (h + 34)
                sheet.paste(im, (x, y))
                d.rectangle((x, y + h, x + w, y + h + 34), fill=(16, 20, 30))
                d.text((x + 8, y + h + 8), f"#{s_i + k}  {t:.1f}s", fill=(255, 214, 10))
            path = out / f"editor_sheet_{s_i // per_sheet + 1}.jpg"
            sheet.save(path, quality=88)
            sheets.append(str(path))
        logger.info("Editor review frames: %d frames in %d sheet(s) at %dpx",
                    len(frames), len(sheets), w)
        return sheets

    def scene_timestamps(self, timeline: Any) -> List[float]:
        """One timestamp per scene: its midpoint, first and last where they differ.

        Midpoints alone can miss a 0.6 s graphic that flashes and leaves; the
        opening and closing frames of a scene bracket those.
        """
        segs = (
            timeline.get("segments", [])
            if isinstance(timeline, dict)
            else getattr(timeline, "segments", []) or []
        )
        out: List[float] = []
        for i, s in enumerate(segs):
            get = s.get if isinstance(s, dict) else lambda k, d=None, _s=s: getattr(_s, k, d)
            st = float(get("visual_start") or get("audio_start") or 0.0)
            en = float(get("visual_end") or get("audio_end") or st)
            if en <= st:
                continue
            span = en - st
            out.append(round(st + 0.12, 2))
            out.append(round(st + span * 0.5, 2))
            if span > 2.5:
                out.append(round(en - 0.15, 2))
        return out

    # ---------------------------------------------------------------- structured review
    REVIEW_PROMPT = (
        "You are the senior documentary editor of an Indian Hindi news channel. You are "
        "reviewing a render of a {kind} before release. Below are {n} contact sheets of the "
        "actual decoded video, {w}px wide per frame, each cell labelled '#k  Ts' where k is "
        "the frame index and T is its timestamp in seconds. Scenes are: {scene_hint}"
        "\n\nUse the sheet images, not this text, as evidence. Judge as a professional editor:\n"
        "- Does the FIRST frame hook with the main story? A logo, an empty card, a blurry or "
        "unrelated picture is a critical failure.\n"
        "- Does every picture actually explain the line being spoken at that moment?\n"
        "- Is there real visual variety, or is the same composition/graphic repeated?\n"
        "- Are graphics readable: Devanagari matras intact, nothing clipped, captions off faces?\n"
        "- Is the pacing alive — a meaningful change roughly every 2-4 seconds without a cut "
        "that interrupts something the viewer is still reading?\n"
        "- Does the ending deliver one clear CTA rather than several repeated cards?\n\n"
        "Every issue you report MUST cite the exact frame index/time you saw it in and give a "
        "practical repair — 'replace X with a map of Y', 'cut the date card to 0.8s', "
        "'move the caption below the face'. Vague notes are useless to the team.\n\n"
        "Reply with JSON only:\n"
        "{{\n"
        '  "overall_score": 0-10,\n'
        '  "hook_score": 0-10,\n'
        '  "storytelling_score": 0-10,\n'
        '  "visual_relevance_score": 0-10,\n'
        '  "visual_variety_score": 0-10,\n'
        '  "editing_pacing_score": 0-10,\n'
        '  "motion_graphics_score": 0-10,\n'
        '  "typography_score": 0-10,\n'
        '  "continuity_score": 0-10,\n'
        '  "bad_time_ranges": [{{"t": seconds, "why": "what is wrong there"}}],\n'
        '  "issues": [{{"t": seconds, "severity": "critical|major|minor", '
        '"problem": "...", "fix": "..."}}],\n'
        '  "critical_issues": ["one line each, empty list if none"],\n'
        '  "notes": ["<= 3 concrete instructions for the next edit"],\n'
        '  "review_confidence": 0.0-1.0\n'
        "}}"
    )

    SCORE_KEYS = (
        "overall_score", "hook_score", "storytelling_score", "visual_relevance_score",
        "visual_variety_score", "editing_pacing_score", "motion_graphics_score",
        "typography_score", "continuity_score",
    )

    def _call_review_model(self, sheets: List[str], prompt: str) -> Optional[Dict[str, Any]]:
        if not self.key or not sheets:
            return None
        parts: List[Dict[str, Any]] = [{"text": prompt}]
        for sh in sheets:
            try:
                data = base64.b64encode(Path(sh).read_bytes()).decode()
            except OSError:
                continue
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": data}})
        body = {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }
        for m in self.models:
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                    params={"key": self.key}, json=body, timeout=120,
                )
                if r.status_code != 200:
                    logger.debug("review model %s -> HTTP %s", m, r.status_code)
                    continue
                txt = "".join(
                    p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"]
                )
                return json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
            except Exception as exc:  # noqa: BLE001
                logger.debug("review model %s failed: %s", m, exc)
        return None

    def _normalise_review(self, data: Dict[str, Any], mapping: Dict[str, Dict[str, float]]) -> Dict[str, Any]:
        """Clamp scores, map every timestamp onto a stable scene id, keep the reasons."""
        out: Dict[str, Any] = {}
        for k in self.SCORE_KEYS:
            try:
                v = data.get(k)
                out[k] = max(0.0, min(10.0, float(v))) if v is not None else None
            except (TypeError, ValueError):
                out[k] = None
        out["score"] = out.get("overall_score")

        issues = []
        for it in data.get("issues") or []:
            if not isinstance(it, dict):
                continue
            try:
                t = float(it.get("t", it.get("time", 0)) or 0)
            except (TypeError, ValueError):
                t = 0.0
            issues.append(
                {
                    "time": round(t, 2),
                    "scene_id": scene_at(t, mapping) if mapping else "",
                    "severity": str(it.get("severity") or "major").lower(),
                    "problem": str(it.get("problem") or "")[:400],
                    "fix": str(it.get("fix") or "")[:400],
                }
            )
        out["issues"] = issues
        out["critical_issues"] = [
            (f"{scene_at(float(r.get('t', 0) or 0), mapping) or ''} {r.get('why', '')}").strip()
            if isinstance(r, dict) else str(r)
            for r in (data.get("bad_time_ranges") or [])
            if isinstance(r, dict) and "critical" in str(r.get("why", "")).lower()
        ] + [str(x) for x in (data.get("critical_issues") or []) if x]
        out["bad_time_ranges"] = data.get("bad_time_ranges") or []
        out["notes"] = [str(n)[:300] for n in (data.get("notes") or [])][:5]
        out["bad_tiles"] = [
            int(i["time"] // 3) for i in issues if i["severity"] in ("critical", "major")
        ]
        try:
            out["review_confidence"] = max(0.0, min(1.0, float(data.get("review_confidence", 0.5))))
        except (TypeError, ValueError):
            out["review_confidence"] = 0.5
        return out

    def review_video(
        self,
        video_path: str,
        out_dir: str,
        timeline: Any = None,
        duration: float = 0.0,
        kind: str = "vertical Hindi news Short",
        learn: bool = False,
        recipe: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """The review the directive asks for: readable frames, structured verdict, scene ids.

        Returns a dict that always carries ``score`` (None when unmeasured) and
        ``review_available``, so the publish gate can tell "the model said 4/10"
        apart from "nobody looked" — both of which block, for different reasons.
        """
        mapping = scene_map(timeline) if timeline is not None else {}
        stamps = self.scene_timestamps(timeline) if timeline is not None else []
        if not stamps:
            if not duration and Path(video_path).is_file():
                duration = read_stream(video_path).duration
            stamps = None  # let review_frames pick an even grid
        sheets = self.review_frames(video_path, out_dir, timestamps=stamps, duration=duration)
        result: Dict[str, Any] = {
            "score": None,
            "review_available": False,
            "sheets": sheets,
            "scene_ids": sorted(mapping)[:60],
            "notes": [],
            "issues": [],
            "critical_issues": [],
        }
        if not sheets:
            result["reason"] = "no frames could be extracted"
            return result
        scene_hint = ", ".join(sorted(mapping)[:40]) or "none supplied"
        prompt = self.REVIEW_PROMPT.format(
            kind=kind, n=len(sheets), w=self.SHEET_FRAME_W, scene_hint=scene_hint
        )
        data = self._call_review_model(sheets, prompt)
        if data is None:
            result["reason"] = "review model unavailable — unmeasured is not approved"
            return result
        result.update(self._normalise_review(data, mapping))
        result["review_available"] = True
        if learn and recipe is not None:
            try:
                self._learn(recipe, result)
            except Exception:  # noqa: BLE001
                pass
        logger.info(
            "Editor review (v2): overall=%s hook=%s issues=%d sheets=%d",
            result.get("score"), result.get("hook_score"), len(result.get("issues") or []), len(sheets),
        )
        return result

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

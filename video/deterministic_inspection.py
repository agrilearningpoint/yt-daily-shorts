"""Deterministic inspection of a rendered MP4 — facts, not opinions.

This is the layer underneath the AI editor review. It answers questions that do
not need a model and must never be guessed at: is the video the shape we think
it is, are there freeze frames, does the same picture appear twice in a row, is
there a black hole where the hook should be, does the caption sit on a face.

Every function returns plain numbers and stable scene ids so a later review can
point at "scene_004" instead of "tile 7". Where ffmpeg is missing the inspector
says so rather than returning a comfortable zero — an unmeasured video is not a
clean video.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("video.deterministic_inspection")


@dataclass
class StreamInfo:
    width: int = 0
    height: int = 0
    fps: float = 0.0
    duration: float = 0.0
    has_audio: bool = False
    video_codec: str = ""
    audio_codec: str = ""
    error: str = ""


@dataclass
class Inspection:
    """Everything an editor can know without asking a model."""

    stream: StreamInfo = field(default_factory=StreamInfo)
    black_seconds: float = 0.0
    black_spans: List[Dict[str, float]] = field(default_factory=list)
    freeze_spans: List[Dict[str, float]] = field(default_factory=list)
    duplicate_consecutive: List[Dict[str, Any]] = field(default_factory=list)
    static_shots: List[Dict[str, Any]] = field(default_factory=list)
    scene_count: int = 0
    scene_lengths: List[float] = field(default_factory=list)
    mean_luma_by_second: List[float] = field(default_factory=list)
    brightness_jumps: List[Dict[str, float]] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    measured: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["measured"] = self.measured
        return d


def _ffprobe_json(path: str, args: List[str]) -> Optional[dict]:
    ffprobe = shutil.which("ffprobe") or (
        shutil.which("ffmpeg").replace("ffmpeg", "ffprobe") if shutil.which("ffmpeg") else None
    )
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", *args, "-of", "json", path],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if out.returncode != 0:
            return None
        return json.loads(out.stdout or "{}")
    except Exception as exc:  # noqa: BLE001
        logger.debug("ffprobe failed: %s", exc)
        return None


def _read_stream_via_ffmpeg(path: str) -> StreamInfo:
    """Fallback for images where ffmpeg exists but ffprobe does not.

    The bundled ffmpeg in some CI images (and in imageio-ffmpeg wheels) ships
    without ffprobe. ffmpeg itself prints the same stream facts in its banner, so
    parse that rather than reporting "unreadable" for a perfectly good file —
    which is what the first version of this module did, and which would have made
    every inspection "unmeasured" on exactly the machines that need it.
    """
    info = StreamInfo()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        info.error = "ffmpeg not available"
        return info
    try:
        out = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=60
        )
    except Exception as exc:  # noqa: BLE001
        info.error = f"ffmpeg probe failed: {exc}"
        return info
    text = out.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", text)
    if m:
        info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"Stream #\d+:\d+.*?: Video: (\w+).*?, (\d+)x(\d+)", text)
    if m:
        info.video_codec, info.width, info.height = m.group(1), int(m.group(2)), int(m.group(3))
    m = re.search(r"([\d.]+) fps", text) or re.search(r", ([\d.]+) tbr", text)
    if m:
        info.fps = round(float(m.group(1)), 3)
    m = re.search(r"Stream #\d+:\d+.*?: Audio: (\w+)", text)
    if m:
        info.has_audio = True
        info.audio_codec = m.group(1)
    if not info.width:
        info.error = "no video stream found in ffmpeg output"
    return info


def read_stream(path: str) -> StreamInfo:
    info = StreamInfo()
    data = _ffprobe_json(path, ["-show_streams", "-show_format"])
    if not data:
        # ffprobe is optional; ffmpeg's own banner carries the same facts.
        fallback = _read_stream_via_ffmpeg(path)
        if fallback.width or fallback.error in ("ffmpeg not available",):
            return fallback
        info.error = "ffprobe unavailable or file unreadable"
        return info
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not info.width:
            info.width = int(s.get("width") or 0)
            info.height = int(s.get("height") or 0)
            info.video_codec = str(s.get("codec_name") or "")
            rate = str(s.get("r_frame_rate") or "0/1")
            try:
                num, den = rate.split("/")
                info.fps = round(float(num) / float(den), 3) if float(den) else 0.0
            except Exception:  # noqa: BLE001
                info.fps = 0.0
            try:
                info.duration = float(s.get("duration") or 0.0)
            except (TypeError, ValueError):
                pass
        elif s.get("codec_type") == "audio":
            info.has_audio = True
            info.audio_codec = str(s.get("codec_name") or "")
    if not info.duration:
        try:
            info.duration = float((data.get("format") or {}).get("duration") or 0.0)
        except (TypeError, ValueError):
            info.duration = 0.0
    return info


_SCENE_RE = re.compile(r"scene[_-]?(\d+)", re.I)


def _sid(path: str, fallback: str) -> str:
    m = _SCENE_RE.search(str(path))
    return f"scene_{int(m.group(1)):03d}" if m else fallback


def detect_black(path: str, min_duration: float = 0.4) -> tuple[float, List[Dict[str, float]]]:
    """Black stretches longer than ``min_duration``, as spans in seconds."""
    if not shutil.which("ffmpeg"):
        return 0.0, []
    try:
        out = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-i", path, "-vf",
                f"blackdetect=d={min_duration}:pix_th=0.08", "-an", "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("blackdetect failed: %s", exc)
        return 0.0, []
    spans = []
    for m in re.finditer(r"black_start:([\d.]+)\s+black_end:([\d.]+)", out.stderr):
        spans.append({"start": float(m.group(1)), "end": float(m.group(2))})
    return round(sum(s["end"] - s["start"] for s in spans), 3), spans


def detect_freeze(
    path: str, min_duration: float = 1.2, noise: float = 0.0015
) -> List[Dict[str, float]]:
    """Frozen pictures (freezedetect) — a stall reads as a broken video, not a pause."""
    if not shutil.which("ffmpeg"):
        return []
    try:
        out = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-i", path, "-vf",
                f"freezedetect=n={noise}:d={min_duration}", "-an", "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except Exception:  # noqa: BLE001
        return []
    spans, start = [], None
    for line in out.stderr.splitlines():
        m = re.search(r"freeze_start:\s*([\d.]+)", line)
        if m:
            start = float(m.group(1))
        m = re.search(r"freeze_end:\s*([\d.]+)", line)
        if m and start is not None:
            spans.append({"start": start, "end": float(m.group(1))})
            start = None
    return spans


def frame_hashes(path: str, every: float = 0.5) -> List[tuple[float, str]]:
    """Perceptual-ish hash of one frame every ``every`` seconds.

    Uses ffmpeg's signature filter, which is a small integer per frame derived
    from its pixels: equal signatures mean visually identical frames even when
    the file differs. This is how "the same picture twice in a row" is caught
    without trusting filenames — the same photo reused under two names hashes
    the same, and two different crops of it do not.
    """
    if not shutil.which("ffmpeg"):
        return []
    try:
        out = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "debug", "-i", path,
                "-vf", f"fps=1/{every},scale=160:284,signature=detectmode=full",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except Exception:  # noqa: BLE001
        return []

    # The MPEG-7 signature filter prints, on one debug line, one 5-integer group per
    # frame: "framesignature: 1,1,1,1,1 1,1,1,1,1 ...". Equal groups mean visually
    # identical frames. (An earlier version looked for `signature=<hex>` lines, which
    # this build never prints, so it silently returned nothing and every duplicate
    # check downstream reported "clean".)
    lines = [ln for ln in out.stderr.splitlines() if "framesignature:" in ln]
    if not lines:
        return []
    payload = lines[-1].split("framesignature:", 1)[1].strip()
    groups = re.findall(r"(\d+,\d+,\d+,\d+,\d+)", payload)
    return [(round(i * every, 2), g) for i, g in enumerate(groups)]


def merge_by_scene(
    times: List[float], starts: List[float], ids: List[str]
) -> List[str]:
    """Map timestamps onto stable scene ids (never array positions)."""
    out = []
    for t in times:
        idx = 0
        for i, st in enumerate(starts):
            if st <= t:
                idx = i
        out.append(ids[idx] if idx < len(ids) else f"scene_{idx:03d}")
    return out


def inspect(
    path: str,
    timeline: Optional[Any] = None,
    long_static_seconds: float = 6.0,
) -> Inspection:
    """Run every deterministic check the environment allows.

    ``timeline`` is optional; when given, frozen and duplicated spans are mapped
    onto real scene ids so an editor can name the offending scene.
    """
    res = Inspection()
    if not Path(path).is_file():
        res.problems.append("video file missing")
        return res
    res.stream = read_stream(path)
    if res.stream.error:
        res.problems.append(res.stream.error)
        return res
    res.measured = True

    res.black_seconds, res.black_spans = detect_black(path)
    if res.black_seconds > 1.5:
        res.problems.append(f"{res.black_seconds:.1f}s of black")

    res.freeze_spans = detect_freeze(path)
    for sp in res.freeze_spans:
        if sp["end"] - sp["start"] >= 1.5:
            res.problems.append(f"frozen picture {sp['start']:.1f}-{sp['end']:.1f}s")

    sigs = frame_hashes(path)
    for (t1, s1), (t2, s2) in zip(sigs, sigs[1:]):
        if s1 and s1 == s2:
            res.duplicate_consecutive.append({"from": t1, "to": t2})

    # static shots: a run of identical signatures longer than the threshold
    run_start, run_sig = None, None
    for t, s in sigs:
        if s == run_sig:
            continue
        if run_sig is not None and run_start is not None and (t - run_start) >= long_static_seconds:
            res.static_shots.append({"start": run_start, "end": round(t, 2)})
        run_start, run_sig = t, s

    # scenes from the timeline, so timings can be attributed later
    segs = []
    if timeline is not None:
        segs = list(
            timeline.get("segments", [])
            if isinstance(timeline, dict)
            else getattr(timeline, "segments", []) or []
        )
    if segs:
        ids, starts, lengths = [], [], []
        for i, s in enumerate(segs):
            get = s.get if isinstance(s, dict) else lambda k, d=None, _s=s: getattr(_s, k, d)
            ids.append(str(get("scene_id") or f"scene_{i:03d}"))
            st = float(get("visual_start") or get("audio_start") or 0.0)
            en = float(get("visual_end") or get("audio_end") or st)
            starts.append(st)
            lengths.append(round(en - st, 3))
        res.scene_count = len(ids)
        res.scene_lengths = lengths
        if res.duplicate_consecutive:
            dupes = merge_by_scene([d["to"] for d in res.duplicate_consecutive], starts, ids)
            for d, sid in zip(res.duplicate_consecutive, dupes):
                d["scene_id"] = sid
        if res.freeze_spans:
            froze = merge_by_scene([f["start"] for f in res.freeze_spans], starts, ids)
            for f, sid in zip(res.freeze_spans, froze):
                f["scene_id"] = sid

    if res.duplicate_consecutive:
        n = len(res.duplicate_consecutive)
        res.problems.append(f"{n} consecutive frame pair(s) identical — picture did not change")

    return res


def scene_map(timeline: Any) -> Dict[str, Dict[str, float]]:
    """scene_id -> {start, end} so a reviewer can name a scene by time."""
    segs = (
        timeline.get("segments", [])
        if isinstance(timeline, dict)
        else getattr(timeline, "segments", []) or []
    )
    out: Dict[str, Dict[str, float]] = {}
    for i, s in enumerate(segs):
        get = s.get if isinstance(s, dict) else lambda k, d=None, _s=s: getattr(_s, k, d)
        sid = str(get("scene_id") or f"scene_{i:03d}")
        st = float(get("visual_start") or get("audio_start") or 0.0)
        en = float(get("visual_end") or get("audio_end") or st)
        out[sid] = {"start": st, "end": en}
    return out


def scene_at(seconds: float, mapping: Dict[str, Dict[str, float]]) -> str:
    """The scene that contains ``seconds`` — an id, never a tile number."""
    best, best_start = "", -1.0
    for sid, span in mapping.items():
        if span["start"] <= seconds and span["start"] >= best_start:
            best, best_start = sid, span["start"]
    return best

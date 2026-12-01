"""Post-render vision audit: does the finished video actually show what the voice says?

The pipeline already had a VLM judge, but it only looked at *candidate* assets while they were
being downloaded, and only for sources it did not trust. Nothing ever looked at the finished MP4.
That is how a "2026 WORLD PRESS PHOTO" poster ended up on screen under the sentence
"आज 28 नवंबर 2026, शनिवार का दिन है" while every QA number said the video was fine: the numbers
measured duration, black frames and silence — never content.

This module samples real frames from the rendered video, pairs each with the line spoken at that
moment (from the master timeline), and asks a vision model whether the picture fits the words.
It returns a structured report the publish gate can block on:

    {"approved": bool, "checked": n, "rejected": [{"time": .., "text": .., "reason": ..}]}

Three deliberate rules, learned from the failure above:

* **Sampling is per beat, not per second** — one frame from the middle of each beat, so the audit
  covers every story instead of spending the budget on long beats.
* **Fail-open on quota, fail-closed on rejection.** A dead key returns ``checked: 0`` and is
  reported as "not measured" (the gate can decide), but a model that actually says NO is a
  blocking reason — that is a picture the model looked at.
* **The frames are saved.** ``output/<id>/vision_frames/`` keeps the exact JPEG that was judged, so
  a human can verify the verdict without re-rendering.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger("video.vision_audit")

# the VLM prompt for a finished frame: stricter than the asset-sourcing one, because here the
# question is not "could this be related" but "does this illustrate THIS sentence"
FRAME_PROMPT = (
    'A Hindi news Short is on screen. The anchor is saying: "{text}"\n'
    "Look at the picture behind the text.\n"
    "Would a viewer accept this picture as illustrating that sentence? A portrait of the person "
    "named, the place named, the object named, a clearly relevant news photo, or a news-style "
    "title card naming the same subject all count as YES. A poster, logo, advertisement, calendar "
    "page, unrelated product, or a picture of a different subject counts as NO.\n"
    "Answer strictly YES or NO."
)


class VisionAuditor:
    """Samples frames from a rendered video and judges picture-vs-words."""

    def __init__(
        self,
        judge: Callable[[str, str], bool | None] | None = None,
        ffmpeg: str | None = None,
        max_frames: int = 12,
    ) -> None:
        self.judge = judge
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg")
        self.max_frames = max_frames

    # -- frames -------------------------------------------------------
    def extract_frame(self, video_path: str, at_seconds: float, dest: Path) -> bool:
        """One JPEG at ``at_seconds``. Returns True when the file really exists and has bytes."""
        if not self.ffmpeg or not Path(video_path).is_file():
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            res = subprocess.run(
                [
                    self.ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{max(0.0, at_seconds):.3f}",
                    "-i",
                    video_path,
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(dest),
                ],
                capture_output=True,
                timeout=120,
                check=False,
            )
        except Exception as exc:  # noqa: BLE001 - a frame we cannot grab is reported, not raised
            logger.debug("frame extraction failed at %.2fs: %s", at_seconds, exc)
            return False
        return res.returncode == 0 and dest.is_file() and dest.stat().st_size > 1024

    # -- the audit ----------------------------------------------------
    def audit(
        self,
        video_path: str,
        timeline: dict[str, Any] | None = None,
        out_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Judge one frame per beat. Returns the report described in the module docstring."""
        report: dict[str, Any] = {
            "approved": True,
            "checked": 0,
            "rejected": [],
            "skipped": [],
            "frames_dir": str(out_dir or ""),
            "reason": "",
            # Coverage is reported, not implied. `eligible` counts the beats that actually
            # have a picture to judge (designed cards are excluded — there is no photograph
            # to be wrong there), and the publish gate compares checked/eligible against a
            # real threshold instead of accepting `checked > 0`.
            "eligible": 0,
            "coverage": 0.0,
        }
        beats = _beats(timeline)
        report["eligible"] = sum(1 for b in beats if b.get("visual_path"))
        if not beats:
            report["reason"] = "no timeline segments to audit"
            return report
        if self.judge is None:
            report["reason"] = "no vision model configured"
            return report
        if not self.ffmpeg or not Path(video_path).is_file():
            report["reason"] = "no video file to audit"
            return report

        frames_dir = Path(out_dir or "vision_frames")
        sampled = _balanced_sample(beats, self.max_frames)

        for i, beat in enumerate(sampled):
            if not beat.get("visual_path"):
                # A beat with no photograph is a DESIGNED CARD (big headline over a gradient).
                # There is no picture to be wrong; judging it only produces false alarms.
                report["skipped"].append({"time": beat.get("start", 0), "why": "designed card"})
                continue
            mid = (float(beat.get("start", 0.0)) + float(beat.get("end", 0.0))) / 2.0
            dest = frames_dir / f"frame_{i:02d}_{mid:.1f}s.jpg"
            if not self.extract_frame(video_path, mid, dest):
                report["skipped"].append({"time": round(mid, 2), "why": "frame extraction failed"})
                continue
            text = str(beat.get("text") or "").strip()
            try:
                verdict = self.judge(str(dest), FRAME_PROMPT.format(text=text[:400]))
            except Exception as exc:  # noqa: BLE001
                logger.debug("judge failed: %s", exc)
                verdict = None
            if verdict is None:
                report["skipped"].append({"time": round(mid, 2), "why": "no vision opinion"})
                continue
            report["checked"] += 1
            if verdict is False:
                report["rejected"].append(
                    {
                        "time": round(mid, 2),
                        "text": text[:120],
                        "frame": dest.name,
                    }
                )

        report["approved"] = not report["rejected"]
        # Coverage is the honest measure of what was proved. `approved` only says "nothing
        # was rejected", which is also true of a video nothing looked at.
        report["coverage"] = (
            round(report["checked"] / report["eligible"], 3) if report.get("eligible") else 0.0
        )
        if not report["checked"]:
            report["reason"] = "no frame could be judged (quota or tooling), nothing was proved"
        logger.info(
            "Vision audit: %d judged, %d rejected, %d skipped",
            report["checked"],
            len(report["rejected"]),
            len(report["skipped"]),
        )
        return report

    def audit_saved_frames(
        self, timeline: dict[str, Any] | None, frames_dir: Path
    ) -> dict[str, Any]:
        """Judge assets directly (used when a render is not available yet)."""
        report: dict[str, Any] = {"approved": True, "checked": 0, "rejected": [], "skipped": []}
        beats = _beats(timeline)
        for i, beat in enumerate(beats[: self.max_frames]):
            path = beat.get("visual_path")
            if not path or not Path(str(path)).is_file():
                report["skipped"].append({"beat": i, "why": "no visual"})
                continue
            verdict = (
                self.judge(str(path), FRAME_PROMPT.format(text=str(beat.get("text", ""))[:400]))
                if self.judge
                else None
            )
            if verdict is None:
                report["skipped"].append({"beat": i, "why": "no vision opinion"})
                continue
            report["checked"] += 1
            if verdict is False:
                report["rejected"].append({"beat": i, "text": str(beat.get("text", ""))[:120]})
        report["approved"] = not report["rejected"]
        report["coverage"] = (
            round(report["checked"] / report["eligible"], 3) if report.get("eligible") else 0.0
        )
        return report


def _balanced_sample(beats: list[dict[str, Any]], max_frames: int) -> list[dict[str, Any]]:
    """Pick beats so that every story is represented, including the last one.

    The old sampler was ``beats[::step][:max_frames]`` with ``step = len//max``,
    which starts at index 0 and stops when the list runs out — with 40 beats and
    a cap of 12 it judged beats 0, 3, 6 … 33 and **never looked at beats 34-39**,
    so the closing stories and the outro were always invisible to the audit
    while the report said "approved".

    This picks by story first, then divides each story's beats evenly. If there
    are more stories than slots, the first (hook) and last (outro) are always
    kept, because those are where the failures are most visible to a viewer.
    """
    if not beats:
        return []
    if len(beats) <= max_frames:
        return list(beats)

    # group by story id when the timeline carries one
    groups: list[list[dict[str, Any]]] = []
    for b in beats:
        sid = b.get("story_id") or b.get("scene_id") or b.get("beat_id") or "_"
        if groups and groups[-1][0].get("story_id", groups[-1][0].get("scene_id")) == sid:
            groups[-1].append(b)
        else:
            groups.append([b])

    # always reserve the first and last beat: hook and outro
    picked: list[dict[str, Any]] = [beats[0]]
    budget = max_frames - 2
    if budget <= 0:
        return picked[:max_frames]

    middle = groups
    if len(middle) <= budget:
        # Spread the whole budget, not just the floor of it: with 8 stories and 10 slots a
        # flat `per = budget // stories` spends 8 and silently drops 2 frames of evidence.
        base = budget // max(1, len(middle))
        extra = budget - base * len(middle)
        for gi, g in enumerate(middle):
            per = base + (1 if gi < extra else 0)
            if per <= 0:
                continue
            if len(g) <= per:
                picked.extend(g)
            else:
                step = (len(g) - 1) / max(1, per - 1)
                picked.extend(g[min(len(g) - 1, round(i * step))] for i in range(per))
    else:
        step = (len(middle) - 1) / max(1, budget)
        for i in range(budget):
            g = middle[min(len(middle) - 1, round(i * step))]
            picked.append(g[len(g) // 2])

    if beats[-1] not in picked:
        picked.append(beats[-1])

    # de-duplicate by identity while keeping order, then cap
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for b in picked:
        if id(b) in seen:
            continue
        seen.add(id(b))
        out.append(b)

    # Group sampling can repeat the hook/outro beats; rather than hand back fewer frames
    # than the caller allowed, spend the leftover slots on evenly spaced beats that are not
    # yet covered. Fewer frames than max_frames is fewer facts than the audit could have had.
    if len(out) < min(max_frames, len(beats)):
        remaining = [b for b in beats if id(b) not in seen]
        need = min(max_frames, len(beats)) - len(out)
        if remaining and need > 0:
            step = (len(remaining) - 1) / max(1, need - 1) if need > 1 else 0
            for i in range(need):
                b = remaining[min(len(remaining) - 1, round(i * step))]
                if id(b) in seen:
                    continue
                seen.add(id(b))
                out.append(b)
            out.sort(key=lambda b: beats.index(b))
    return out[:max_frames]


def _beats(timeline: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Segments from a MasterEditingTimeline dataclass, its dict form, or a production payload."""
    if not timeline:
        return []
    if isinstance(timeline, dict) and "segments" not in timeline:
        # someone passed the production payload: dig out the timeline inside it
        inner = timeline.get("master_timeline") or timeline.get("timeline")
        if inner:
            timeline = inner
    segs = (
        timeline.get("segments")
        if isinstance(timeline, dict)
        else getattr(timeline, "segments", None)
    )
    out: list[dict[str, Any]] = []
    for seg in segs or []:
        data = seg if isinstance(seg, dict) else vars(seg)
        out.append(
            {
                "text": data.get("text") or data.get("narration") or "",
                "start": data.get("audio_start", data.get("start", 0.0)),
                "end": data.get("audio_end", data.get("end", 0.0)),
                "visual_path": data.get("visual_path", ""),
            }
        )
    return [b for b in out if b["text"]]

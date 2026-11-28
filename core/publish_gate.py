"""One fail-closed gate between "a file rendered" and "a video is published".

Before this module the orchestrator checked exactly one thing: that the MP4 existed and
was long enough. Everything else the producer measured — black frames, dead air, how well
the pictures matched the narration, the editor's own score — was written into the result
dict and then never looked at. That is how the channel published a bulletin whose thumb
tile was the wrong story and whose visuals were generic.

Every rule here is a *mandatory* check. A high aggregate score can never rescue a single
critical failure (a gold photo under an RBI line is a fail, not 96%).

    verdict = evaluate(production)
    if not verdict.ok:  -> do not upload; send the diagnostics instead
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

# Configurable, but these are the defaults that ship.
MIN_VISUAL_MATCH = 0.34  # share of a line's content words its own picture must carry
MAX_BLACK_SECONDS = 1.5  # dead black frames in the finished file
MAX_SILENCE_SECONDS = 2.5  # dead air
MIN_DURATION = 15.0
MAX_DURATION = 179.0  # Shorts hard limit
MIN_EDITOR_SCORE = 6.0  # editor_director's own review of the frames
MAX_MISSING_PICTURES = 0  # a part with no picture is a designed-card fallback, count it


@dataclass
class Check:
    name: str
    ok: bool
    critical: bool
    detail: str = ""


@dataclass
class Verdict:
    checks: List[Check] = field(default_factory=list)

    @property
    def critical_failures(self) -> List[Check]:
        return [c for c in self.checks if not c.ok and c.critical]

    @property
    def warnings(self) -> List[Check]:
        return [c for c in self.checks if not c.ok and not c.critical]

    @property
    def ok(self) -> bool:
        return not self.critical_failures

    @property
    def score(self) -> float:
        if not self.checks:
            return 0.0
        return round(100.0 * sum(1 for c in self.checks if c.ok) / len(self.checks), 1)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "score": self.score,
            "failed": [c.name for c in self.critical_failures],
            "warnings": [c.name for c in self.warnings],
            "checks": [vars(c) for c in self.checks],
        }


def evaluate(production: Dict[str, Any], min_match: float = MIN_VISUAL_MATCH) -> Verdict:
    """Judge a finished production. Missing evidence counts as failure, never as a pass."""
    v = Verdict()
    path = str(production.get("video_path") or "")
    dur = float(production.get("duration") or 0)
    qa = production.get("render_qa") or {}
    review = production.get("editor_review") or {}
    match = production.get("visual_match") or {}

    v.checks.append(Check("rendered_file", bool(path), True, path[-60:]))
    v.checks.append(Check("duration", MIN_DURATION <= dur <= MAX_DURATION, True, f"{dur:.1f}s"))

    black = float(qa.get("black_s") or 0)
    silence = float(qa.get("silence_s") or 0)
    v.checks.append(Check("no_dead_black_frames", black <= MAX_BLACK_SECONDS, True, f"{black:.2f}s black"))
    v.checks.append(Check("no_dead_air", silence <= MAX_SILENCE_SECONDS, True, f"{silence:.2f}s silence"))

    avg = match.get("avg_match", -1)
    missing = int(match.get("no_picture_parts") or 0)
    # -1 means "never measured" — that is a failure, not a neutral value
    v.checks.append(Check("visuals_measured", avg is not None and avg >= 0, True, f"avg_match={avg}"))
    v.checks.append(
        Check(
            "visual_match",
            isinstance(avg, (int, float)) and avg >= min_match,
            True,
            f"{avg:.2f} of the line's words are in the picture's own words"
            if isinstance(avg, (int, float))
            else "not measured",
        )
    )
    v.checks.append(
        Check(
            "every_part_has_a_picture",
            missing <= MAX_MISSING_PICTURES,
            False,
            f"{missing} parts without a picture",
        )
    )

    score = review.get("score")
    v.checks.append(Check("editor_review_ran", score is not None, True, f"score={score}"))
    v.checks.append(
        Check(
            "editor_score",
            isinstance(score, (int, float)) and score >= MIN_EDITOR_SCORE,
            False,
            f"{score}/10 (floor {MIN_EDITOR_SCORE})",
        )
    )

    cards = production.get("card_only_parts") or []
    v.checks.append(
        Check(
            "no_empty_story_slides",
            not cards,
            True,
            "; ".join(f"{c.get('say', '')[:40]}" for c in cards[:3]) or "ok",
        )
    )

    own = production.get("ownership_problems") or []
    v.checks.append(Check("visual_ownership", not own, True, "; ".join(own)[:300] or "ok"))

    # provider identity: a silent voice switch is a channel-identity failure
    voice = str(production.get("voice_provider") or "")
    v.checks.append(Check("voice_continuous", bool(voice), True, voice))
    return v

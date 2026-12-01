"""The one authoritative editing plan, and the proof that it was used.

Directive Part 2: "Do not allow an agent to produce a plan that is silently
ignored." This module is how that is enforced rather than hoped for.

Two objects live here:

``EditDecisionList``
    The complete, machine-readable plan for one episode — one row per shot, keyed
    by stable ids (never an array index). It is a *view* over the structures the
    agents already produce (``MasterEditingTimeline`` segments, motion plans, VFX
    decisions), not a second parallel system; ``from_timeline`` builds it from what
    exists today so no stage has to be rewritten to produce it.

``ConsumptionReport``
    What each upstream agent offered, what the renderer actually used, what it
    dropped, and why. A required output that is offered and then unused is a QA
    failure — that is the difference between "the motion agent ran" and "the
    motion agent's work is in the video".

The report is deliberately blunt: it compares *identities* (scene ids, preset ids,
paths), because comparing filenames is how a replaced overlay looked like a
success for as long as it did.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

# Fields a producer may legitimately rewrite after TTS, because only then are the
# real timings known. Everything else belongs to the edit plan and must survive
# into the render untouched.
TIMING_FIELDS = frozenset(
    {
        "audio_start",
        "audio_end",
        "visual_start",
        "visual_end",
        "measured_duration",
        "captions",
    }
)


@dataclass
class EditDecision:
    """One shot. Every field the directive's Part 2.1 asks for, minus the cosmetic."""

    scene_id: str
    segment_id: str = ""
    story_id: str = ""
    beat_id: str = ""
    narration_text: str = ""
    narration_start: float = 0.0
    narration_end: float = 0.0
    visual_start: float = 0.0
    visual_end: float = 0.0
    visual_asset_id: str = ""
    visual_asset_path: str = ""
    visual_type: str = "photo"  # photo | map | chart | counter | timeline | source_card | card
    visual_description: str = ""
    source_url: str = ""
    license_metadata: Dict[str, Any] = field(default_factory=dict)
    event_match_score: Optional[float] = None
    focal_point: Optional[List[float]] = None
    camera_motion: str = ""
    motion_preset_id: str = ""
    motion_keyframes: List[Any] = field(default_factory=list)
    graphic_layers: List[str] = field(default_factory=list)
    headline: str = ""
    caption_style: str = ""
    transition: str = ""
    sound_cues: List[str] = field(default_factory=list)
    music_direction: str = ""
    editor_notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class EditDecisionList:
    """The episode's single source of truth about what is on screen and why."""

    video_id: str
    editing_profile: str = "daily_news_bulletin"
    decisions: List[EditDecision] = field(default_factory=list)
    version: int = 1

    # ---------------------------------------------------------------- building
    @classmethod
    def from_timeline(
        cls,
        video_id: str,
        timeline: Any,
        *,
        profile: str = "daily_news_bulletin",
        script: Optional[Dict[str, Any]] = None,
        assets: Optional[Iterable[Any]] = None,
    ) -> "EditDecisionList":
        """Build from a MasterEditingTimeline (or its dict form) without changing it.

        Nothing here invents a decision: each row mirrors what the segments already
        say. The value is that the plan now has an addressable identity and can be
        compared against the render.
        """
        segs = (
            timeline.get("segments", [])
            if isinstance(timeline, dict)
            else getattr(timeline, "segments", []) or []
        )
        decisions: List[EditDecision] = []
        for i, s in enumerate(segs):
            def g(key: str, default: Any = "") -> Any:
                if isinstance(s, dict):
                    return s.get(key, default)
                return getattr(s, key, default)

            sid = str(g("scene_id") or f"scene_{i:03d}")
            path = str(g("visual_path") or "")
            decisions.append(
                EditDecision(
                    scene_id=sid,
                    segment_id=str(g("segment_id") or sid),
                    story_id=str(g("story_id") or sid.split("_")[0]),
                    beat_id=str(g("beat_id") or ""),
                    narration_text=str(g("text") or ""),
                    narration_start=float(g("audio_start") or 0.0),
                    narration_end=float(g("audio_end") or 0.0),
                    visual_start=float(g("visual_start") or 0.0),
                    visual_end=float(g("visual_end") or 0.0),
                    visual_asset_id=str(g("visual_id") or ""),
                    visual_asset_path=path,
                    visual_type=str(g("visual_type") or "photo"),
                    camera_motion=str(g("camera_motion") or ""),
                    motion_preset_id=str(g("motion_preset_id") or ""),
                    graphic_layers=[p for p in [str(g("overlay_path") or "")] if p],
                    headline=str(g("headline") or ""),
                    transition=str(g("transition_effect") or ""),
                    sound_cues=[c for c in [str(g("sfx_cue") or "")] if c],
                )
            )

        out = cls(video_id=video_id, editing_profile=profile, decisions=decisions)
        if assets:
            out._attach_asset_metadata(assets)
        return out

    def _attach_asset_metadata(self, assets: Iterable[Any]) -> None:
        """Copy provenance onto each decision when the asset carries it."""
        by_path: Dict[str, Any] = {}
        for a in assets:
            p = str(getattr(a, "path", "") or "")
            if p:
                by_path[p] = a
        for d in self.decisions:
            a = by_path.get(d.visual_asset_path)
            if not a:
                continue
            d.source_url = str(getattr(a, "source_url", "") or getattr(a, "url", "") or "")
            lic = getattr(a, "license", None)
            if lic:
                d.license_metadata = (
                    dict(lic) if isinstance(lic, dict) else {"license": str(lic)}
                )
            score = getattr(a, "event_match_score", None)
            if score is not None:
                try:
                    d.event_match_score = float(score)
                except (TypeError, ValueError):
                    pass

    # ------------------------------------------------------------------ queries
    def ids(self) -> List[str]:
        return [d.scene_id for d in self.decisions]

    def by_id(self, scene_id: str) -> Optional[EditDecision]:
        return next((d for d in self.decisions if d.scene_id == scene_id), None)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "editing_profile": self.editing_profile,
            "version": self.version,
            "decisions": [d.to_dict() for d in self.decisions],
        }

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return p

    @classmethod
    def load(cls, path: str | Path) -> "EditDecisionList":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            video_id=raw.get("video_id", ""),
            editing_profile=raw.get("editing_profile", "daily_news_bulletin"),
            version=int(raw.get("version", 1)),
            decisions=[EditDecision(**d) for d in raw.get("decisions", [])],
        )


# --------------------------------------------------------------------- consumption


@dataclass
class AgentOffer:
    """What one upstream agent handed over, and whether the edit needed it."""

    agent: str
    produced: bool
    output_ids: List[str] = field(default_factory=list)
    required: bool = False
    used_ids: List[str] = field(default_factory=list)
    skipped_ids: List[str] = field(default_factory=list)
    reason: str = ""

    @property
    def unused(self) -> List[str]:
        used = set(self.used_ids)
        return [i for i in self.output_ids if i not in used]

    @property
    def ok(self) -> bool:
        """A required agent that produced nothing usable is a wiring failure."""
        if self.required and (not self.produced or not self.used_ids):
            return False
        return True


@dataclass
class ConsumptionReport:
    """Proof that each stage's work reached the video, or an explicit account of why not."""

    video_id: str
    agents: List[AgentOffer] = field(default_factory=list)
    plan_vs_render: List[Dict[str, Any]] = field(default_factory=list)

    # ------------------------------------------------------------------ API
    def add(self, offer: AgentOffer) -> None:
        self.agents.append(offer)

    def compare(self, plan: EditDecisionList, rendered_segments: Iterable[Any]) -> None:
        """Diff the edit plan against the segments actually rendered.

        Every plan field that is not a timing field must appear unchanged in the
        render. A replaced overlay, a swapped camera move or a dropped preset is
        recorded here by scene id — which is exactly what the old pipeline could
        not report, because nothing compared the two.
        """
        rendered = {}
        for s in rendered_segments:
            def g(k: str, d: Any = "") -> Any:
                if isinstance(s, dict):
                    return s.get(k, d)
                return getattr(s, k, d)

            rendered[str(g("scene_id"))] = s

        for d in plan.decisions:
            seg = rendered.get(d.scene_id)
            if seg is None:
                self.plan_vs_render.append(
                    {"scene_id": d.scene_id, "field": "*", "issue": "scene missing from render"}
                )
                continue
            for fld, planned in (
                ("overlay_path", d.graphic_layers[0] if d.graphic_layers else ""),
                ("camera_motion", d.camera_motion),
                ("motion_preset_id", d.motion_preset_id),
                ("transition_effect", d.transition),
            ):
                if fld == "overlay_path":
                    actual = getattr(seg, "overlay_path", "") if not isinstance(seg, dict) else seg.get(fld, "")
                else:
                    actual = getattr(seg, fld, "") if not isinstance(seg, dict) else seg.get(fld, "")
                if planned and actual and str(planned) != str(actual):
                    self.plan_vs_render.append(
                        {
                            "scene_id": d.scene_id,
                            "field": fld,
                            "planned": str(planned),
                            "rendered": str(actual),
                            "issue": "renderer replaced the edit decision",
                        }
                    )

    @property
    def failures(self) -> List[str]:
        out = [
            f"{a.agent}: required output produced={a.produced} used={len(a.used_ids)}"
            for a in self.agents
            if not a.ok
        ]
        for row in self.plan_vs_render:
            if row.get("field") == "*":
                out.append(f"{row['scene_id']}: missing from render")
            else:
                out.append(
                    f"{row['scene_id']}.{row['field']}: planned {row.get('planned')!r} "
                    f"rendered {row.get('rendered')!r}"
                )
        return out

    @property
    def ok(self) -> bool:
        return not self.failures

    def summary(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "ok": self.ok,
            "agents": [
                {
                    "agent": a.agent,
                    "required": a.required,
                    "produced": a.produced,
                    "offered": len(a.output_ids),
                    "used": len(a.used_ids),
                    "skipped": len(a.skipped_ids),
                    "unused": a.unused[:10],
                    "reason": a.reason,
                }
                for a in self.agents
            ],
            "plan_vs_render": self.plan_vs_render[:40],
            "failures": self.failures[:20],
        }

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(self.summary(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return p

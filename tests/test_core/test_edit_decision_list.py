"""An edit plan nobody can ignore, and a report that proves it wasn't.

Directive Part 2 asks for two things: ONE authoritative plan, and a record of
whether each agent's output actually reached the video. The measured failure was
`seg.overlay_path = sc_clip.overlay` (agents/video_producer/agent.py): the
producer replaced the editor's overlays unconditionally, every scene, and every
stage still reported success.

These tests pin the plan's identity rules, and the comparison that makes a
replaced decision audible.
"""

from __future__ import annotations

import json

from core.agent_contracts import MasterEditingTimeline, TimelineSegmentContract
from core.edit_decision_list import (
    AgentOffer,
    ConsumptionReport,
    EditDecision,
    EditDecisionList,
)


def _seg(scene_id: str, **kw) -> TimelineSegmentContract:
    base = dict(
        scene_id=scene_id,
        segment_id=f"{scene_id}_seg",
        text=f"line for {scene_id}",
        audio_path="a.mp3",
        audio_start=0.0,
        audio_end=2.0,
        measured_duration=2.0,
        visual_id=f"asset_{scene_id}",
        visual_path=f"/tmp/{scene_id}.jpg",
        visual_start=0.0,
        visual_end=2.0,
        visual_source="news",
        transition_effect="punch",
        camera_motion="push_in",
        overlay_path=f"/tmp/{scene_id}_ov.png",
        motion_preset_id="photo_slow_push_in",
        sfx_cue="whoosh",
    )
    base.update(kw)
    return TimelineSegmentContract(**base)


def _timeline(*segs) -> MasterEditingTimeline:
    return MasterEditingTimeline(video_id="v1", total_duration=2.0 * len(segs), segments=list(segs))


# ------------------------------------------------------------------ building


def test_plan_is_built_from_the_existing_timeline_without_changing_it():
    tl = _timeline(_seg("scene_000"), _seg("scene_001"))
    edl = EditDecisionList.from_timeline("v1", tl)
    assert edl.ids() == ["scene_000", "scene_001"]
    assert edl.decisions[1].motion_preset_id == "photo_slow_push_in"
    assert edl.decisions[1].transition == "punch"
    # the timeline object itself is untouched
    assert tl.segments[0].overlay_path == "/tmp/scene_000_ov.png"


def test_ids_are_stable_strings_not_array_positions():
    """Directive 2.1: never depend on an array index as identity."""
    tl = _timeline(_seg("scene_007"), _seg("scene_003"))
    edl = EditDecisionList.from_timeline("v1", tl)
    assert edl.by_id("scene_007").scene_id == "scene_007"
    assert edl.by_id("scene_003").scene_id == "scene_003"
    assert edl.by_id("0") is None


def test_missing_scene_id_falls_back_to_a_zero_padded_id():
    tl = _timeline(_seg(""))
    edl = EditDecisionList.from_timeline("v1", tl)
    assert edl.ids() == ["scene_000"]


def test_every_directive_field_exists_in_the_decision():
    """Part 2.1's per-shot fields. video_id/editing_profile live on the list, below."""
    required = {
        "scene_id", "story_id", "beat_id", "narration_text",
        "narration_start", "narration_end", "visual_start", "visual_end", "visual_asset_id",
        "visual_asset_path", "visual_type", "visual_description", "source_url",
        "license_metadata", "event_match_score", "focal_point", "camera_motion",
        "motion_preset_id", "motion_keyframes", "graphic_layers", "headline", "caption_style",
        "transition", "sound_cues", "music_direction", "editor_notes",
    }
    d = EditDecision(scene_id="scene_000")
    keys = set(d.to_dict())
    assert required <= keys, f"missing from EditDecision: {sorted(required - keys)}"

    # the episode-level fields the directive also names
    edl_keys = set(EditDecisionList(video_id="v").to_dict())
    assert {"video_id", "editing_profile", "decisions"} <= edl_keys


def test_round_trips_through_disk(tmp_path):
    edl = EditDecisionList.from_timeline("v9", _timeline(_seg("scene_000")))
    p = edl.save(tmp_path / "edl.json")
    back = EditDecisionList.load(p)
    assert back.video_id == "v9"
    assert back.ids() == edl.ids()


def test_asset_provenance_lands_on_the_decision():
    class A:
        path = "/tmp/scene_000.jpg"
        source_url = "https://example.com/story"
        license = "PTI"
        event_match_score = 0.91

    edl = EditDecisionList.from_timeline("v1", _timeline(_seg("scene_000")), assets=[A()])
    d = edl.by_id("scene_000")
    assert d.source_url == "https://example.com/story"
    assert d.license_metadata == {"license": "PTI"}
    assert d.event_match_score == 0.91


# ---------------------------------------------------------------- consumption


def test_required_agent_that_produced_nothing_fails():
    r = ConsumptionReport(video_id="v1")
    r.add(AgentOffer(agent="MotionGraphicsAgent", produced=False, required=True))
    assert not r.ok
    assert "MotionGraphicsAgent" in r.failures[0]


def test_required_agent_that_produced_but_was_unused_fails():
    """The exact defect: work exists, render ignores it, every stage says OK."""
    r = ConsumptionReport(video_id="v1")
    r.add(
        AgentOffer(
            agent="MotionGraphicsAgent",
            produced=True,
            required=True,
            output_ids=["scene_000", "scene_001"],
            used_ids=[],
            reason="producer replaced overlays",
        )
    )
    assert not r.ok


def test_optional_agent_unused_is_not_a_failure():
    r = ConsumptionReport(video_id="v1")
    r.add(
        AgentOffer(agent="VFXAgent", produced=True, required=False, output_ids=["x"], used_ids=[])
    )
    assert r.ok


def test_plan_vs_render_flags_a_replaced_overlay():
    tl = _timeline(_seg("scene_000"))
    edl = EditDecisionList.from_timeline("v1", tl)
    # the producer's version: same scene, its OWN overlay
    rendered = [_seg("scene_000", overlay_path="/tmp/producer_own_ov.png")]
    r = ConsumptionReport(video_id="v1")
    r.compare(edl, rendered)
    assert not r.ok
    row = r.plan_vs_render[0]
    assert row["scene_id"] == "scene_000"
    assert row["field"] == "overlay_path"
    assert "producer_own_ov" in row["rendered"]


def test_plan_vs_render_flags_a_swapped_camera_move():
    edl = EditDecisionList.from_timeline("v1", _timeline(_seg("scene_000")))
    r = ConsumptionReport(video_id="v1")
    r.compare(edl, [_seg("scene_000", camera_motion="pan_left")])
    assert any(row["field"] == "camera_motion" for row in r.plan_vs_render)


def test_plan_vs_render_is_clean_when_the_render_honours_the_plan():
    tl = _timeline(_seg("scene_000"), _seg("scene_001"))
    edl = EditDecisionList.from_timeline("v1", tl)
    r = ConsumptionReport(video_id="v1")
    r.compare(edl, tl.segments)
    assert r.ok, r.failures


def test_scene_missing_from_the_render_is_reported():
    edl = EditDecisionList.from_timeline("v1", _timeline(_seg("scene_000"), _seg("scene_001")))
    r = ConsumptionReport(video_id="v1")
    r.compare(edl, [_seg("scene_000")])
    assert any(row.get("issue") == "scene missing from render" for row in r.plan_vs_render)


def test_timing_fields_are_allowed_to_change():
    """Only TTS-measured timings may be rewritten; the creative decisions may not."""
    tl = _timeline(_seg("scene_000", audio_start=0.0, audio_end=2.0))
    edl = EditDecisionList.from_timeline("v1", tl)
    rendered = [_seg("scene_000", audio_start=0.0, audio_end=2.37, measured_duration=2.37)]
    r = ConsumptionReport(video_id="v1")
    r.compare(edl, rendered)
    assert r.ok


def test_summary_is_serialisable_and_names_the_failures(tmp_path):
    edl = EditDecisionList.from_timeline("v1", _timeline(_seg("scene_000")))
    r = ConsumptionReport(video_id="v1")
    r.compare(edl, [_seg("scene_000", transition_effect="whip")])
    p = r.save(tmp_path / "consumption.json")
    data = json.loads(p.read_text())
    assert data["ok"] is False
    assert data["failures"]

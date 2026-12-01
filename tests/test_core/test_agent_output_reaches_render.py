"""The motion agent's overlays must reach the render, and the plan must win.

Measured defect (docs/EDITOR_V2_AUDIT.md §2): MotionGraphicsAgent drew a hook
card, a category badge, a story counter and a headline strap for every scene,
addressed each by scene_id, returned success — and the producer rendered its own
`frame` instead. `seg.overlay_path = sc_clip.overlay` then wrote the producer's
choice back over the plan, so the mismatch was not even visible afterwards.

These tests run the real producer's decision logic rather than a copy of it: the
selection is a small pure step, extracted here so it can be asserted directly.
"""

from __future__ import annotations

from pathlib import Path

from agents.video_producer.agent import choose_scene_overlay


def _file(tmp_path: Path, name: str, size: int = 4000) -> str:
    p = tmp_path / name
    p.write_bytes(b"x" * size)
    return str(p)


def test_agent_overlay_is_preferred_over_the_producers_own(tmp_path):
    agent_ov = _file(tmp_path, "overlay_scene_001.png")
    own_ov = _file(tmp_path, "frame_scene_001.png")
    motion = {"scene_001": {"overlay_path": agent_ov, "motion_preset_id": "headline_bottom_up"}}
    overlay, preset = choose_scene_overlay("scene_001", motion, own_ov, "photo_slow_push_in")
    assert overlay == agent_ov
    assert preset == "headline_bottom_up"


def test_missing_agent_overlay_falls_back_to_the_producers_frame(tmp_path):
    own_ov = _file(tmp_path, "frame.png")
    overlay, preset = choose_scene_overlay("scene_001", {}, own_ov, "photo_slow_push_in")
    assert overlay == own_ov
    assert preset == "photo_slow_push_in"


def test_empty_agent_overlay_file_is_treated_as_a_gap(tmp_path):
    """A 0-byte PNG is a failed draw, not an edit decision."""
    agent_ov = _file(tmp_path, "overlay.png", size=0)
    own_ov = _file(tmp_path, "frame.png")
    motion = {"scene_001": {"overlay_path": agent_ov}}
    overlay, _ = choose_scene_overlay("scene_001", motion, own_ov, "")
    assert overlay == own_ov


def test_agent_overlay_that_does_not_exist_is_a_gap(tmp_path):
    own_ov = _file(tmp_path, "frame.png")
    motion = {"scene_001": {"overlay_path": str(tmp_path / "nope.png")}}
    overlay, _ = choose_scene_overlay("scene_001", motion, own_ov, "")
    assert overlay == own_ov


def test_hook_scene_is_addressed_as_the_agent_names_it(tmp_path):
    """The agent calls the hook scene 'scene_000_hook'; the producer must use that key."""
    hook_ov = _file(tmp_path, "overlay_hook.png")
    own_ov = _file(tmp_path, "frame.png")
    motion = {"scene_000_hook": {"overlay_path": hook_ov}}
    overlay, _ = choose_scene_overlay("scene_000_hook", motion, own_ov, "")
    assert overlay == hook_ov


def test_producer_preset_is_kept_when_the_agent_has_none(tmp_path):
    agent_ov = _file(tmp_path, "overlay.png")
    own_ov = _file(tmp_path, "frame.png")
    motion = {"scene_001": {"overlay_path": agent_ov}}
    _, preset = choose_scene_overlay("scene_001", motion, own_ov, "photo_slow_push_in")
    assert preset == "photo_slow_push_in"

"""A rendered file is not a publishable video. These tests are the difference."""

from __future__ import annotations

from core.publish_gate import evaluate


def good_production(**over):
    p = {
        "video_path": "output/vid/final_short.mp4",
        "duration": 103.0,
        "render_qa": {"black_s": 0.0, "silence_s": 0.4},
        "editor_review": {"score": 7.5},
        "visual_match": {"avg_match": 0.58, "no_picture_parts": 0},
        "visual_ownership": [],
        "ownership_problems": [],
        "voice_provider": "edge:hi-IN-SwaraNeural",
    }
    p.update(over)
    return p


def test_a_clean_production_passes():
    v = evaluate(good_production())
    assert v.ok and v.score >= 90


def test_unrelated_visuals_block_publication():
    """The gold-photo-under-an-RBI-line case."""
    v = evaluate(good_production(visual_match={"avg_match": 0.11, "no_picture_parts": 0}))
    assert not v.ok and "visual_match" in [c.name for c in v.critical_failures]


def test_unmeasured_visuals_are_a_failure_not_a_pass():
    v = evaluate(good_production(visual_match={}))
    assert not v.ok
    names = [c.name for c in v.critical_failures]
    assert "visuals_measured" in names


def test_black_frames_and_dead_air_block_publication():
    v = evaluate(good_production(render_qa={"black_s": 6.0, "silence_s": 5.0}))
    names = [c.name for c in v.critical_failures]
    assert "no_dead_black_frames" in names and "no_dead_air" in names


def test_missing_story_picture_blocks_even_with_a_high_score():
    v = evaluate(good_production(ownership_problems=["story_003 has no picture"]))
    assert not v.ok
    assert "visual_ownership" in [c.name for c in v.critical_failures]


def test_editor_review_that_never_ran_blocks():
    v = evaluate(good_production(editor_review={}))
    assert not v.ok and "editor_review_ran" in [c.name for c in v.critical_failures]


def test_low_editor_score_warns_but_does_not_alone_block():
    v = evaluate(good_production(editor_review={"score": 4.0}))
    assert v.ok  # not critical by itself…
    assert "editor_score" in [c.name for c in v.warnings]  # …but always reported


def test_duration_outside_shorts_window_blocks():
    assert not evaluate(good_production(duration=200.0)).ok
    assert not evaluate(good_production(duration=4.0)).ok


def test_empty_story_slide_blocks_publication():
    """A story line that rendered as a text card instead of a picture is an empty slide."""
    v = evaluate(good_production(card_only_parts=[{"say": "सेंसेक्स 800 अंक चढ़ा", "visual": "stock screen"}]))
    assert not v.ok
    assert "no_empty_story_slides" in [c.name for c in v.critical_failures]

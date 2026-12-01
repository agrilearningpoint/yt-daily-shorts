"""The vision audit must look at the whole video, not just its first third.

The old sampler was ``beats[::len//max][:max]``. With 40 beats and a cap of 12 it
judged indices 0, 3, 6 … 33 and never inspected beats 34-39 — the closing stories
and the outro were permanently invisible to the audit while the report said
"approved". These tests pin coverage of the opening, every story, and the end.
"""

from __future__ import annotations

from video.vision_audit import _balanced_sample


def _beats(n: int, story_size: int = 5, visual: bool = True):
    return [
        {
            "beat_id": i,
            "story_id": f"story_{i // story_size}",
            "visual_path": "a.jpg" if visual else "",
            "start": i * 2.0,
            "end": i * 2.0 + 2.0,
        }
        for i in range(n)
    ]


def test_last_beat_is_always_sampled():
    beats = _beats(40)
    picked = {b["beat_id"] for b in _balanced_sample(beats, 12)}
    assert 39 in picked, "the outro was never inspected"


def test_first_beat_is_always_sampled():
    beats = _beats(40)
    picked = {b["beat_id"] for b in _balanced_sample(beats, 12)}
    assert 0 in picked


def test_every_story_is_represented():
    beats = _beats(40, story_size=5)  # 8 stories
    picked = _balanced_sample(beats, 12)
    stories = {b["story_id"] for b in picked}
    assert len(stories) == 8, f"only {sorted(stories)} were inspected"


def test_old_sampler_would_have_missed_the_end():
    """Keeps the regression honest: the old formula is reproduced and shown to fail."""
    beats = _beats(40)
    step = max(1, len(beats) // 12)
    old = {b["beat_id"] for b in (beats[::step][:12])}
    assert 39 not in old
    assert 39 in {b["beat_id"] for b in _balanced_sample(beats, 12)}


def test_short_video_is_fully_sampled():
    beats = _beats(6)
    assert len(_balanced_sample(beats, 12)) == 6


def test_cap_is_respected():
    beats = _beats(40)
    assert len(_balanced_sample(beats, 12)) == 12


def test_fewer_slots_than_stories_still_covers_both_ends():
    beats = _beats(60, story_size=4)  # 15 stories
    picked = {b["beat_id"] for b in _balanced_sample(beats, 6)}
    assert 0 in picked and 59 in picked


def test_no_duplicate_frames_are_returned():
    beats = _beats(40)
    ids = [b["beat_id"] for b in _balanced_sample(beats, 12)]
    assert len(ids) == len(set(ids))


def test_empty_beats_does_not_crash():
    assert _balanced_sample([], 12) == []

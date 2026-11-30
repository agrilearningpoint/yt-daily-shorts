"""Unit and integration tests for YouTube Shorts centralized duration policy.

Enforces (policy updated 2026-11-30, when YouTube has allowed 3-minute Shorts since Oct 2024):
- SHORTS_HARD_LIMIT = 179.5s
- SHORTS_SAFE_MAX = 178.5s
- SHORTS_MIN_DURATION = 15.0s
- NEWS_TARGET_DURATION = 120.0s (owner wants a full 2-minute bulletin)
"""

import pytest
from types import SimpleNamespace

from core.duration import (
    SHORTS_HARD_LIMIT,
    SHORTS_SAFE_MAX,
    SHORTS_MIN_DURATION,
    NEWS_TARGET_DURATION,
    is_duration_valid,
    bounds,
    news_targets,
)
from agents.publisher.agent import PublisherAgent
from video.qa_inspector import VideoQAInspector


def test_duration_constants():
    assert SHORTS_HARD_LIMIT == 179.5
    assert SHORTS_SAFE_MAX == 178.5
    assert SHORTS_MIN_DURATION == 15.0
    assert NEWS_TARGET_DURATION == 120.0
    # the whole point of the change: a 2-minute bulletin must be a valid Short
    assert SHORTS_HARD_LIMIT < 180.0  # YouTube's ceiling is exactly 3:00


@pytest.mark.parametrize(
    "duration, expected",
    [
        (14.9, False),
        (15.0, True),
        (25.0, True),
        (55.0, True),
        (56.0, True),
        (58.0, True),
        (59.5, True),
        (59.9, True),
        (60.0, True),  # a 60-second vertical clip has been a Short since Oct 2024
        (65.0, True),
        (120.0, True),  # the owner's 2-minute bulletin
        (130.0, True),
        (150.0, True),
        (178.5, True),
        (179.0, True),  # still under the 179.5 ceiling
        (179.5, True),
        (180.0, False),  # exactly 3:00 is the hard wall
    ],
)
def test_is_duration_valid(duration, expected):
    assert is_duration_valid(duration) == expected


def test_bounds_news_never_exceeds_safe_max():
    cfg = SimpleNamespace(
        news_max_duration=150.0,
        min_duration=10.0,
        max_duration=180.0,
    )
    lo, hi = bounds(cfg, "news")
    assert lo >= SHORTS_MIN_DURATION
    assert hi <= SHORTS_SAFE_MAX

    lo_k, hi_k = bounds(cfg, "knowledge")
    assert lo_k >= SHORTS_MIN_DURATION
    assert hi_k <= SHORTS_SAFE_MAX


def test_news_targets_capped_at_safe_max():
    cfg = SimpleNamespace(
        news_national_count=20,
        news_international_count=10,
        news_target_duration=120.0,
    )
    items = [{"region": "national"}] * 30 + [{"region": "international"}] * 10
    targets = news_targets(cfg, items)
    assert targets["seconds"] <= SHORTS_SAFE_MAX
    assert targets["seconds"] >= SHORTS_MIN_DURATION


def test_video_qa_inspector_duration_bounds():
    inspector = VideoQAInspector()
    assert inspector.max_duration == SHORTS_HARD_LIMIT
    assert inspector.min_duration == SHORTS_MIN_DURATION


@pytest.mark.asyncio
async def test_publisher_rejects_out_of_bounds_duration(tmp_path, monkeypatch):
    from core.configuration import AppConfig
    from core.state_manager import StateManager

    cfg = AppConfig()
    cfg.general.dry_run = True
    sm = StateManager(":memory:")
    agent = PublisherAgent(cfg, sm)

    # Create dummy dummy file
    dummy_video = tmp_path / "test_out_of_bounds.mp4"
    dummy_video.write_bytes(b"dummy video content")

    # Mock probe_duration to 190.0s — past the 3-minute Shorts ceiling (62.0 s is a valid Short
    # since YouTube raised the limit in Oct 2024)
    monkeypatch.setattr("agents.publisher.agent.probe_duration", lambda p: 190.0)

    result = await agent.execute(video_path=str(dummy_video))
    assert not result.success
    assert any("outside Shorts limits" in err for err in result.errors)

    # Mock probe_duration to 10.0s (under 15s)
    monkeypatch.setattr("agents.publisher.agent.probe_duration", lambda p: 10.0)

    result_short = await agent.execute(video_path=str(dummy_video))
    assert not result_short.success
    assert any("outside Shorts limits" in err for err in result_short.errors)

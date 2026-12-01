"""The editor review must be able to see, and must say what it saw.

Old behaviour: one contact sheet, one frame every 3 s, each 200 px wide, a bare
integer score and three free-text notes. Fine text, clipped matras, a caption over
a face and a half-second graphic were all physically invisible — so the review
returned "looks repetitive, 4/10" and the pipeline had no idea which scene to fix.

These tests pin the replacement: readable frames, one timestamp per scene (not per
3-second grid cell), scene IDs instead of tile numbers, and an explicit
"unmeasured" state that a gate can refuse.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest
from PIL import Image, ImageDraw

from video.deterministic_inspection import frame_hashes, read_stream, scene_at, scene_map
from video.editor_director import EditorDirector

HAS_FFMPEG = shutil.which("ffmpeg") is not None


@pytest.fixture(scope="module")
def tiny_video(tmp_path_factory):
    """A real 6-second 540x960 MP4 with visibly different frames."""
    if not HAS_FFMPEG:
        pytest.skip("ffmpeg not available")
    d = tmp_path_factory.mktemp("vid")
    frames = []
    for i in range(6):
        img = Image.new("RGB", (540, 960), (20 + i * 30, 15, 40))
        dr = ImageDraw.Draw(img)
        dr.rectangle((40, 360, 500, 470), fill=(229, 9, 20))
        dr.text((70, 400), f"SCENE {i + 1} headline", fill=(255, 255, 255))
        p = d / f"f{i}.jpg"
        img.save(p)
        frames.append(p)
    lst = d / "list.txt"
    lines = "".join(f"file '{f}'\nduration 1.0\n" for f in frames)
    lst.write_text(lines + f"file '{frames[-1]}'\n")
    out = d / "v.mp4"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(lst), "-fps_mode", "vfr", "-pix_fmt", "yuv420p", str(out)],
        check=True, capture_output=True,
    )
    return out


# ------------------------------------------------------------------ stream facts


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not available")
def test_read_stream_works_without_ffprobe(tiny_video, monkeypatch):
    """CI images ship ffmpeg without ffprobe; 'unmeasurable' is not an acceptable answer."""
    import shutil as _sh
    real_which = _sh.which
    monkeypatch.setattr(
        "video.deterministic_inspection.shutil.which",
        lambda n: None if n == "ffprobe" else real_which(n),
    )
    info = read_stream(str(tiny_video))
    assert info.width == 540 and info.height == 960
    assert info.duration > 5.0
    assert info.fps > 0


# ----------------------------------------------------------------- readable sheets


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not available")
def test_frames_are_readable_not_thumbnails(tiny_video, tmp_path):
    ed = EditorDirector()
    sheets = ed.review_frames(str(tiny_video), str(tmp_path), duration=6.0)
    assert sheets, "no contact sheet produced"
    assert ed.SHEET_FRAME_W >= 480, "frames must be wide enough to read Devanagari matras"
    w, h = Image.open(sheets[0]).size
    assert w >= ed.SHEET_FRAME_W * 2  # more than one column


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not available")
def test_sheets_are_split_so_they_stay_readable(tiny_video, tmp_path):
    """Twenty tiny tiles in one image is the failure mode being replaced."""
    ed = EditorDirector()
    stamps = [i * 0.5 for i in range(12)]
    sheets = ed.review_frames(str(tiny_video), str(tmp_path), timestamps=stamps, duration=6.0)
    assert len(sheets) >= 2, "12 frames should not be crammed into one sheet"


# ---------------------------------------------------------------- scene addressing


def test_scene_at_returns_an_id_not_an_index():
    mapping = {
        "scene_000": {"start": 0.0, "end": 2.0},
        "scene_001": {"start": 2.0, "end": 5.0},
        "scene_002": {"start": 5.0, "end": 9.0},
    }
    assert scene_at(0.5, mapping) == "scene_000"
    assert scene_at(3.7, mapping) == "scene_001"
    assert scene_at(8.9, mapping) == "scene_002"


def test_scene_map_keeps_ids_from_the_timeline():
    timeline = {
        "segments": [
            {"scene_id": "scene_007", "visual_start": 0.0, "visual_end": 2.5},
            {"scene_id": "scene_008", "visual_start": 2.5, "visual_end": 6.0},
        ]
    }
    m = scene_map(timeline)
    assert list(m) == ["scene_007", "scene_008"]
    assert m["scene_008"]["end"] == 6.0


def test_scene_timestamps_use_scene_midpoints_not_a_three_second_grid():
    ed = EditorDirector()
    timeline = {
        "segments": [
            {"scene_id": "scene_000", "visual_start": 0.0, "visual_end": 1.0},
            {"scene_id": "scene_001", "visual_start": 1.0, "visual_end": 2.2},
            {"scene_id": "scene_002", "visual_start": 2.2, "visual_end": 7.0},
        ]
    }
    stamps = ed.scene_timestamps(timeline)
    assert 0.5 in stamps  # midpoint of scene_000
    assert 1.6 in stamps  # midpoint of scene_001
    assert 4.6 in stamps  # midpoint of scene_002
    # a 3s grid would have sampled 1.5 and 4.5 and missed the short scene entirely
    assert len(stamps) >= len(timeline["segments"])


# ------------------------------------------------------------ review normalisation


def test_scores_are_clamped_and_timestamps_become_scene_ids():
    ed = EditorDirector()
    mapping = {"scene_000": {"start": 0, "end": 3}, "scene_001": {"start": 3, "end": 8}}
    out = ed._normalise_review(
        {
            "overall_score": 4.0,
            "hook_score": 11.0,          # out of range
            "typography_score": "bad",   # not a number
            "issues": [
                {"t": 1.2, "severity": "critical", "problem": "blurry hook", "fix": "use the map"},
                {"t": 5.0, "severity": "minor", "problem": "caption low", "fix": "raise 40px"},
            ],
            "bad_time_ranges": [{"t": 1.2, "why": "critical: unrelated beach"}],
            "notes": ["n1", "n2"],
            "review_confidence": 2.0,
        },
        mapping,
    )
    assert out["score"] == 4.0
    assert out["hook_score"] == 10.0
    assert out["typography_score"] is None
    assert out["issues"][0]["scene_id"] == "scene_000"
    assert out["issues"][1]["scene_id"] == "scene_001"
    assert out["review_confidence"] == 1.0
    assert any("scene_000" in c for c in out["critical_issues"])


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not available")
def test_review_video_reports_unmeasured_when_no_model(tiny_video, tmp_path, monkeypatch):
    """No key must never look like a pass."""
    ed = EditorDirector()
    ed.key = ""
    out = ed.review_video(str(tiny_video), str(tmp_path), duration=6.0)
    assert out["score"] is None
    assert out["review_available"] is False
    assert "unmeasured" in out.get("reason", "").lower()


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not available")
def test_review_video_uses_a_model_when_present(tiny_video, tmp_path):
    ed = EditorDirector()
    ed.key = "fake-key"
    ed.models = ["fake-model"]
    ed._call_review_model = lambda sheets, prompt: {
        "overall_score": 8.5, "hook_score": 9.0, "visual_variety_score": 8.0,
        "issues": [{"t": 1.0, "severity": "minor", "problem": "p", "fix": "f"}],
        "notes": ["keep the maps"], "review_confidence": 0.8,
    }
    out = ed.review_video(str(tiny_video), str(tmp_path), duration=6.0)
    assert out["score"] == 8.5
    assert out["review_available"] is True
    assert "fake-key" not in str(out)  # never leak the key into the report


# ------------------------------------------------------------------ duplicate frames


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not available")
def test_frame_hashes_are_stable_for_identical_pictures(tiny_video):
    sigs = frame_hashes(str(tiny_video), every=0.5)
    assert len(sigs) >= 4
    # consecutive signatures inside one 1-second scene must repeat
    assert any(a[1] == b[1] for a, b in zip(sigs, sigs[1:]))

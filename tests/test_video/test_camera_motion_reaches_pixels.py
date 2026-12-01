"""The editor's camera decision must reach the pixel.

Regression for the defect measured in docs/EDITOR_V2_AUDIT.md §3: five different
motion presets rendered one byte-identical frame (md5 f07318a94d3eea7f ×5),
because the depth path — the only path a genuine photograph takes — chose the
camera move from the clip's list index (`i % 6`) and ignored the edit decision.

These tests are cheap: they call the pure mapping and, when ffmpeg is present,
render two short clips and compare decoded frames.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess

import pytest
from PIL import Image

from video.renderer import _camera_style, _needs_geometry, SceneClip


def _clip(**kw) -> SceneClip:
    base = dict(background="/tmp/x.jpg", overlay="/tmp/o.png", duration=1.0, depth=True)
    base.update(kw)
    return SceneClip(**base)


# ---------------------------------------------------------------- pure mapping


def test_every_named_camera_move_maps_to_its_own_style():
    """Six vocabulary words must not collapse onto one parallax style."""
    names = ["push_in", "pan_right", "pan_left", "tilt_up", "pull_out", "drift_in"]
    styles = [_camera_style(_clip(camera_motion=n)) for n in names]
    assert len(set(styles)) == 6, f"camera vocabulary collapsed: {dict(zip(names, styles))}"


def test_camera_motion_wins_over_preset_id():
    assert _camera_style(_clip(camera_motion="pan_left", motion_preset_id="push_in")) == 2


def test_preset_id_is_used_when_camera_motion_is_absent():
    assert _camera_style(_clip(motion_preset_id="photo_pan_right_slow")) == 1


def test_missing_decision_is_deterministic_not_random():
    """A re-render must produce the same file so the depth cache stays valid."""
    a = _camera_style(_clip())
    b = _camera_style(_clip())
    assert a == b


def test_fallback_varies_by_asset_so_neighbours_differ():
    styles = {_camera_style(_clip(background=f"/tmp/scene_{i:03d}.jpg")) for i in range(12)}
    assert len(styles) > 1, "fallback gave every photo the same move"


# ----------------------------------------------------------------- geometry gate


def test_geometry_presets_are_recognised():
    for f in ("zoompan=z='1.1'", "scale=1080:-2", "split[va][vb]", "overlay=x=0:y=0"):
        assert _needs_geometry(f) is True


def test_grading_presets_pass_through_on_depth_path():
    for f in ("fade=t=in:st=0:d=0.4", "eq=contrast=1.1", "vignette=PI/5", "gblur=sigma=8"):
        assert _needs_geometry(f) is False


# ------------------------------------------------------------------- real render


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_two_camera_moves_render_different_frames(tmp_path):
    """The end-to-end guard: same photo, different decision, different picture."""
    photo = tmp_path / "photo.jpg"
    Image.new("RGB", (300, 500), (90, 40, 40)).save(photo)
    # a gradient so parallax has something to move
    img = Image.new("RGB", (300, 500))
    px = img.load()
    for y in range(500):
        for x in range(300):
            px[x, y] = (x % 256, y % 256, (x + y) % 256)
    img.save(photo)
    blank = tmp_path / "blank.png"
    Image.new("RGBA", (540, 960), (0, 0, 0, 0)).save(blank)
    voice = tmp_path / "v.wav"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "sine=frequency=200:duration=1.0", "-ac", "2", str(voice)],
        check=True, capture_output=True,
    )

    from video.renderer import VideoRenderer

    def frame_hash(cam: str) -> str:
        r = VideoRenderer(width=540, height=960, fps=30)
        r.depth_motion = True
        r._depth_clips = {}
        clip = SceneClip(background=str(photo), overlay=str(blank), duration=1.0,
                         depth=True, camera_motion=cam)
        out = tmp_path / f"{cam}.mp4"
        r.render([clip], str(voice), str(out), music=False, sfx=False)
        jpg = tmp_path / f"{cam}.jpg"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "0.3", "-i", str(out),
                        "-frames:v", "1", str(jpg)], check=True, capture_output=True)
        return hashlib.md5(jpg.read_bytes()).hexdigest()

    assert frame_hash("push_in") != frame_hash("pan_left"), (
        "two different camera decisions produced the same frame — the decision is dead again"
    )

"""Video layer unit tests (offline)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from video.creative_variation import CreativeVariationEngine
from video.scene_composer import SceneComposer, font
from video.subtitle_generator import SubtitleGenerator, group_words
from video.tts import distribute_words


def test_creative_theme_rotation_by_type():
    engine = CreativeVariationEngine()
    names = {engine.get_next_theme("news").name for _ in range(6)}
    assert len(names) >= 2


def test_word_distribution_and_grouping():
    words = distribute_words("आज की पहली बड़ी खबर भारत सरकार से जुड़ी है।", 4.0)
    assert words and abs(words[-1].end - 4.0) < 0.01
    groups = group_words([vars(w) for w in words])
    assert all(len(g) <= 3 for g in groups)


def test_ass_and_srt(tmp_path: Path):
    words = [vars(w) for w in distribute_words("तकनीकी क्षेत्र में यह एक बड़ा कदम साबित होगा।", 3.0)]
    gen = SubtitleGenerator()
    ass = Path(gen.generate_ass(words, str(tmp_path / "c.ass")))
    text = ass.read_text(encoding="utf-8")
    assert "Mukta ExtraBold" in text and "Dialogue:" in text and "कदम" in text
    srt = Path(gen.generate_srt_from_words(words, str(tmp_path / "s.srt")))
    assert "-->" in srt.read_text(encoding="utf-8")


def test_devanagari_font_loads():
    f = font(80)
    assert "Mukta" in " ".join(f.getname())


def test_scene_composer_layers(tmp_path: Path):
    comp = SceneComposer({"primary_color": "#FF9933"}, channel_name="Test Channel")
    bg = comp.compose_background(
        None, str(tmp_path / "bg.jpg"), seed=1, card_text="इसरो का नया मिशन"
    )
    ov = comp.compose_overlay(
        str(tmp_path / "ov.png"), "बड़ा फैसला", "आज की बड़ी खबरें", 0, 3, "4 नवंबर 2026"
    )
    assert Image.open(bg).size[0] > 1080
    assert Image.open(ov).size == (1080, 1920)


def test_split_by_pauses_snaps_to_silence():
    from video.tts import split_by_pauses

    texts = ["एक दो तीन", "चार पांच छह", "सात आठ नौ"]
    durs = split_by_pauses(texts, 9.0, [(2.8, 3.2), (6.1, 6.5)])
    assert abs(sum(durs) - 9.0) < 0.01
    assert abs(durs[0] - 3.0) < 0.15 and abs(durs[1] - 3.3) < 0.15


def test_frame_and_chip_layers(tmp_path: Path):
    from video.scene_composer import compose_chip, compose_frame, compose_title_card

    comp = SceneComposer({"primary_color": "#E63946"}, channel_name="Test")
    assert Image.open(
        compose_frame(comp, str(tmp_path / "f.png"), "आज की बड़ी खबरें", 3, 28, "03/26")
    ).size == (1080, 1920)
    assert Image.open(compose_chip(comp, str(tmp_path / "c.png"), "इसरो का नया मिशन")).width < 1080
    compose_title_card(comp, str(tmp_path / "t.jpg"), "60 सेकंड में 26 खबरें", "4 नवंबर 2026")


def test_beat_tail_trim_removes_dead_air_and_keeps_lengths_in_sync(tmp_path):
    """Each beat's trailing silence must be cut, and the durations must shrink with it.

    Real edge-tts returns a WordBoundary that carries 0.4-1.1 s of encoder pause per beat. The
    picture is cut to those durations, so a 135 s bulletin ended up with 39 s of silence and one
    3.8 s hole in the middle of the news. Trimming the tail and rewriting the durations keeps
    voice and picture locked together.
    """
    import shutil
    import subprocess

    from video.tts import TTSEngine

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not available")

    # two beats: 1.0 s of speech, then 1.2 s of dead air -- twice
    src = tmp_path / "voiceover.m4a"
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=1.2",
            "-filter_complex",
            "[0:a][1:a]concat=n=2:v=0:a=1[beat];[beat][beat]concat=n=2:v=0:a=1[a]",
            "-map", "[a]", "-c:a", "aac", str(src),
        ],
        check=True,
        capture_output=True,
    )

    path, durs = TTSEngine.trim_beat_tails(str(src), [2.2, 2.2], [])
    assert Path(path).is_file()
    assert sum(durs) < 4.4 - 0.5  # the dead air is gone
    assert all(d > 0.5 for d in durs)  # the speech itself is kept

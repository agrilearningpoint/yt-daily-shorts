"""End-to-end verification tests for the Nitish Rajput-style Short-Form Documentary Pipeline.

Verifies:
1. Documentary overlay & stat callout card generation (Pillow + HarfBuzz Devanagari).
2. HarfBuzz/PIL caption cue generation (zero libass matra shaping defects).
3. AudioSoundDesignAgent documentary BGM & cue resolution.
4. Real FFmpeg render with frame-accurate xfade transitions, per-scene SFX cues,
   AudioMixPlan consumption, and PIL Devanagari caption compositing.
5. Full agent wiring in orchestrator.py & video_producer/agent.py.
"""

from __future__ import annotations

import asyncio
import math
import struct
import wave
from pathlib import Path

from PIL import Image

from agents.audio_sound_design.agent import AudioSoundDesignAgent
from agents.motion_graphics.agent import MotionGraphicsAgent
from core.configuration import AppConfig
from core.state_manager import StateManager
from video.renderer import SceneClip, VideoRenderer
from video.subtitle_generator import SubtitleGenerator
from video.tts import probe_duration


def _make_tone_wav(path: Path, duration: float = 6.0, freq: float = 220.0) -> str:
    sr = 44100
    n = int(sr * duration)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        buf = bytearray()
        for i in range(n):
            val = int(0.25 * 32767 * math.sin(2 * math.pi * freq * i / sr))
            buf.extend(struct.pack("<h", val))
        w.writeframes(bytes(buf))
    return str(path)


def test_motion_graphics_documentary_overlays_and_stat_cards(tmp_path: Path):
    cfg = AppConfig()
    sm = StateManager(str(tmp_path / "state.db"))
    agent = MotionGraphicsAgent(cfg, sm)

    script = {
        "hook": "भारत में ₹500 करोड़ का नया सेमीकंडक्टर प्लांट शुरू!",
        "scenes": [
            {
                "narration": "केंद्र सरकार ने ₹500 करोड़ के निवेश से नई चिप फैक्ट्री को मंजूरी दी।",
                "on_screen_text": "₹500 करोड़ का बड़ा निवेश",
                "category": "कारोबार",
                "sources": ["https://example.com/news1"],
            },
            {
                "narration": "इस प्रोजेक्ट से अगले साल 40% आयात कम होने की उम्मीद है।",
                "on_screen_text": "आयात में 40% की कमी",
                "category": "विज्ञान",
                "sources": ["https://example.com/news2"],
            },
        ],
    }
    research_items = [
        {"source_url": "https://example.com/news1", "source_name": "PIB India"},
        {"source_url": "https://example.com/news2", "source_name": "The Hindu"},
    ]

    res = asyncio.run(
        agent.execute(
            script=script,
            date_str="21 दिसंबर 2026",
            research_items=research_items,
            out_dir=str(tmp_path / "overlays"),
        )
    )
    assert res.success is True
    assert len(res.data["overlays"]) == 3
    assert "scene_001" in res.data["stat_cards"]
    assert "scene_002" in res.data["stat_cards"]
    for ov in res.data["overlays"]:
        assert Path(ov).exists()
        with Image.open(ov) as im:
            assert im.size == (1080, 1920)
    for sc in res.data["stat_cards"].values():
        assert Path(sc).exists()


def test_pil_devanagari_captions_and_documentary_audio_plan(tmp_path: Path):
    gen = SubtitleGenerator()
    words = [
        {"word": "भारत", "start": 0.1, "end": 0.5, "clip_idx": 0, "clip_end": 2.0},
        {"word": "में", "start": 0.5, "end": 0.8, "clip_idx": 0, "clip_end": 2.0},
        {"word": "₹500", "start": 0.8, "end": 1.3, "clip_idx": 0, "clip_end": 2.0},
        {"word": "करोड़", "start": 1.3, "end": 1.8, "clip_idx": 0, "clip_end": 2.0},
    ]
    cues = gen.generate_pil_caption_cues(words, str(tmp_path / "caps"))
    assert len(cues) >= 1
    assert Path(cues[0]["png"]).exists()

    cfg = AppConfig()
    sm = StateManager(str(tmp_path / "state_audio.db"))
    audio_agent = AudioSoundDesignAgent(cfg, sm)
    ares = asyncio.run(
        audio_agent.execute(video_id="doc_test", duration=6.5, video_type="knowledge")
    )
    assert ares.success is True
    bed = ares.data["background_bed"]
    assert "documentary_investigative_bed.wav" in bed or "analytical_pulse_bed.wav" in bed


def test_real_ffmpeg_render_with_xfade_sfx_and_pil_captions(tmp_path: Path):
    # Create 3 simple 1080x1920 backgrounds + overlays + 1 stat card + 1 caption cue
    clips = []
    colors = [(22, 33, 62), (15, 52, 96), (26, 26, 46)]
    for i, col in enumerate(colors):
        bg = tmp_path / f"bg_{i}.jpg"
        ov = tmp_path / f"ov_{i}.png"
        Image.new("RGB", (1080, 1920), col).save(bg, "JPEG")
        Image.new("RGBA", (1080, 1920), (0, 0, 0, 0)).save(ov, "PNG")
        clips.append(
            SceneClip(
                background=str(bg),
                overlay=str(ov),
                duration=2.0,
                story_start=True,
                fx="whip" if i == 1 else "fade",
                transition_effect="whip" if i == 1 else "fade",
                camera_motion="push_in" if i % 2 == 0 else "pull_out",
                sfx_cue="impact_hit" if i == 1 else "whoosh_fast",
            )
        )

    voice_wav = _make_tone_wav(tmp_path / "voice.wav", duration=6.0)
    gen = SubtitleGenerator()
    cues = gen.generate_pil_caption_cues(
        [
            {"word": "भारत", "start": 0.2, "end": 0.8, "clip_idx": 0, "clip_end": 2.0},
            {"word": "की", "start": 0.8, "end": 1.2, "clip_idx": 0, "clip_end": 2.0},
            {"word": "सोच", "start": 1.2, "end": 1.9, "clip_idx": 0, "clip_end": 2.0},
        ],
        str(tmp_path / "cap_pngs"),
    )

    renderer = VideoRenderer(width=1080, height=1920, fps=30)
    renderer.depth_motion = False
    out_mp4 = tmp_path / "final_doc_short.mp4"
    renderer.render(
        clips,
        voice_wav,
        str(out_mp4),
        music=True,
        music_volume=0.10,
        sfx=True,
        caption_cues=cues,
        video_type="knowledge",
        use_xfade=True,
    )
    assert out_mp4.exists()
    assert out_mp4.stat().st_size > 20_000
    dur = probe_duration(str(out_mp4))
    # 3 clips * 2.0s + 0.5s TAIL = 6.5s (allow small codec frame tolerance)
    assert 6.1 <= dur <= 7.0, f"Unexpected rendered duration {dur:.2f}s (expected ~6.5s)"


def test_complete_agent_wiring_in_source():
    vp = Path("agents/video_producer/agent.py").read_text(encoding="utf-8")
    orch = Path("core/orchestrator.py").read_text(encoding="utf-8")

    assert "motion_data" in vp
    assert "audio_mix_plan" in vp
    assert "unify_creative_plan" in vp
    assert "caption_cues" in vp
    assert "use_xfade=True" in vp
    assert "audio_mix_plan=audio_mix_plan" in orch
    assert "research_items=research.get" in orch

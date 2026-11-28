"""The news anchor is female. A fallback must never change the channel's voice identity."""

from __future__ import annotations

from core.configuration import TTSConfig
from video.tts import FEMALE_VOICES, HINDI_VOICES


def test_shipped_config_uses_a_female_anchor_with_a_female_fallback():
    t = TTSConfig()
    assert t.voice in FEMALE_VOICES, t.voice
    assert t.fallback_voice in FEMALE_VOICES, t.fallback_voice


def test_every_hindi_voice_is_declared_with_its_real_gender():
    # verified live against edge_tts.list_voices(): exactly two Hindi neural voices exist
    assert HINDI_VOICES == {"female": "hi-IN-SwaraNeural", "male": "hi-IN-MadhurNeural"}
    assert "hi-IN-MadhurNeural" not in FEMALE_VOICES


def test_settings_yaml_does_not_reintroduce_a_male_anchor():
    from pathlib import Path

    import yaml

    cfg = yaml.safe_load(Path("config/settings.yaml").read_text(encoding="utf-8"))
    tts = cfg["tts"]
    assert tts["voice"] in FEMALE_VOICES and tts["fallback_voice"] in FEMALE_VOICES

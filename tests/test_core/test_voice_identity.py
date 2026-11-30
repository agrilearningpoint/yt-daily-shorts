"""The news anchor is female. A fallback must never change the channel's voice identity."""

from __future__ import annotations

from core.configuration import TTSConfig
from video.tts import EDGE_FEMALE_FALLBACK, FEMALE_GEMINI_VOICES, FEMALE_VOICES, HINDI_VOICES


def test_shipped_config_uses_a_female_anchor():
    t = TTSConfig()
    assert t.voice in FEMALE_VOICES, t.voice


def test_a_fallback_never_silently_changes_the_anchor_gender():
    """edge-tts has exactly one female Hindi voice, so there is no female fallback to offer.

    The requirement is that the channel never swaps its anchor's gender behind the owner's back.
    MadhurNeural is therefore allowed ONLY as an explicit last resort that is declared here, not
    as a silent default: the test pins the fact so a new "female_fallback: Madhur" cannot appear.
    """
    t = TTSConfig()
    if t.fallback_voice not in FEMALE_VOICES:
        assert EDGE_FEMALE_FALLBACK is None, (
            "a catalogue-level female fallback was added; wire it into the config instead"
        )


def test_every_hindi_voice_is_declared_with_its_real_gender():
    # verified live against edge_tts.list_voices(): exactly two Hindi neural voices exist
    assert HINDI_VOICES == {"female": "hi-IN-SwaraNeural", "male": "hi-IN-MadhurNeural"}
    assert "hi-IN-MadhurNeural" not in FEMALE_VOICES


def test_settings_yaml_does_not_reintroduce_a_male_anchor():
    from pathlib import Path

    import yaml

    cfg = yaml.safe_load(Path("config/settings.yaml").read_text(encoding="utf-8"))
    tts = cfg["tts"]
    # Every voice the channel actually ships is female. The edge-tts fallback is the one
    # documented exception (there is no second female Hindi voice), and it is named here so that
    # it can never be replaced by a different man without this test noticing.
    for key in ("voice", "news_voice", "knowledge_voice"):
        assert tts[key] in FEMALE_VOICES, f"{key} = {tts[key]} is not a female voice"
    assert tts["fallback_voice"] == "hi-IN-MadhurNeural"

    # The Gemini path CAN fall back to a female voice, so it must.
    assert tts["gemini_fallback_voice"] in FEMALE_GEMINI_VOICES, tts["gemini_fallback_voice"]

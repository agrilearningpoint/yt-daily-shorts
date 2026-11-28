"""Story → scene → asset ownership by ID (the offset bug that made pictures drift)."""

from __future__ import annotations

from core.visual_ownership import build, scene_id_for, validate
from video.media_collector import MediaAsset


def asset(path, source="news", labels="", match=0.8):
    return MediaAsset(path, source, "", "", "", labels=labels, match=match)


def beats():
    return [
        {"kind": "hook", "text": "निफ्टी 25,300 के पार", "parts": [{"say": "निफ्टी 25,300 के पार"}]},
        {"kind": "item", "text": "सेंसेक्स चढ़ा", "parts": [{"say": "सेंसेक्स चढ़ा"}, {"say": "निवेशक खुश"}]},
        {"kind": "section", "text": "अब देश की बड़ी खबरें", "parts": [], "section": "national"},
        {"kind": "item", "text": "रेल परियोजना", "parts": [{"say": "रेल परियोजना शुरू"}]},
        {"kind": "outro", "text": "लाइक कीजिए", "parts": []},
    ]


def test_hook_is_story_hook_and_the_first_story_is_story_001():
    b = beats()
    ids = [scene_id_for(x, i) for i, x in enumerate([b[0], b[1], b[3], b[4]])]
    assert ids == ["story_hook", "story_001", "story_002", "outro"]


def test_ownership_keeps_story_identity_when_a_section_card_is_inserted():
    b = beats()
    rows = build(
        b,
        {
            (0, 0): asset("hook.jpg"),
            (1, 0): asset("market.jpg"),
            (1, 1): asset("investor.jpg"),
            (3, 0): asset("train.jpg"),
        },
    )
    assert [r.scene_id for r in rows] == ["story_hook", "story_001", "section_national", "story_002", "outro"]
    assert rows[1].story_id == "story_001" and rows[3].story_id == "story_002"
    assert rows[3].asset_path == "train.jpg"  # not shifted to the next scene


def test_each_part_keeps_its_own_picture():
    rows = build(
        beats(),
        {
            (0, 0): asset("hook.jpg"),
            (1, 0): asset("market.jpg"),
            (1, 1): asset("investor.jpg"),
            (3, 0): asset("train.jpg"),
        },
    )
    story1 = rows[1]
    assert [p["asset"] for p in story1.parts] == ["market.jpg", "investor.jpg"]


def test_validate_catches_missing_pictures_and_hook_reuse():
    b = beats()
    rows = build(b, {(0, 0): asset("same.jpg"), (1, 0): asset("same.jpg"), (1, 1): asset("x.jpg")})
    problems = validate(rows)
    assert any("hook reuses a story picture" in p for p in problems)
    assert any("story_002 has no picture" in p for p in problems)


def test_cards_never_claim_a_story_identity():
    rows = build(beats(), {(0, 0): asset("h.jpg"), (1, 0): asset("m.jpg"), (3, 0): asset("t.jpg")})
    assert all(r.story_id == "" for r in rows if r.kind in ("section", "outro", "hook"))

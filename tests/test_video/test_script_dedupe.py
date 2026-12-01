"""A script that repeats itself cannot be rescued by editing.

Dry-run #85 narrated the same GDP figure in separate stories, and its hook said
the whole story before the story did. Both were visible in the text; nothing
checked. These tests pin the two detection rules and, just as importantly, pin
the cases that must NOT be flagged — a detector that cries wolf gets switched off.
"""

from __future__ import annotations

import pytest

from video.script_dedupe import audit_script, figures_in, summarise, unused_figures


def _script(*beats):
    return {"beats": list(beats)}


# ---------------------------------------------------------------- figure extraction


@pytest.mark.parametrize(
    "text,expected",
    [
        ("जीडीपी वृद्धि 7.9 प्रतिशत रही", ["7.9 प्रतिशत"]),
        ("कुल 1,45,000 करोड़ रुपये", ["1,45,000 करोड़"]),
        ("ब्याज दर 6.5% है", ["6.5%"]),
        ("कोई संख्या नहीं", []),
    ],
)
def test_figures_are_extracted_with_their_units(text, expected):
    assert figures_in(text) == expected


def test_devanagari_digits_are_understood():
    assert figures_in("वृद्धि ७.९ प्रतिशत") == ["7.9 प्रतिशत"]


def test_years_are_not_figures():
    """A timeline repeats 2019 legitimately; it must not be treated as a duplicate fact."""
    # 370 is a genuine figure (an article of the constitution), 2019 is a date.
    assert "2019" not in figures_in("2019 में धारा 370 हटाई गई")
    assert figures_in("2019 में धारा 370 हटाई गई") == ["370"]
    assert figures_in("2026 में नया कानून आया") == []


# ------------------------------------------------------------------ repeated facts


def test_same_figure_in_two_stories_is_flagged():
    s = _script(
        {"scene_id": "scene_001", "story_id": "s_gdp", "text": "जीडीपी वृद्धि 7.9 प्रतिशत रही"},
        {"scene_id": "scene_002", "story_id": "s_gdp", "text": "यह तीसरी तिमाही में मजबूत रही"},
        {"scene_id": "scene_003", "story_id": "s_rail", "text": "रेल हादसे में 7.9 प्रतिशत का जिक्र"},
    )
    a = audit_script(s)
    kinds = [f.kind for f in a.findings]
    assert "repeated_figure" in kinds
    flagged = next(f for f in a.findings if f.kind == "repeated_figure")
    assert set(flagged.scene_ids) == {"s_gdp", "scene_003"}


def test_same_figure_within_one_story_is_emphasis_not_duplication():
    s = _script(
        {"scene_id": "scene_001", "story_id": "s_gdp", "text": "जीडीपी 7.9 प्रतिशत"},
        {
            "scene_id": "scene_002", "story_id": "s_gdp",
            "text": "यही 7.9 प्रतिशत बाजार की उम्मीद से ऊपर है",
        },
    )
    a = audit_script(s)
    assert not [f for f in a.findings if f.kind == "repeated_figure"]


def test_unused_figures_helper_reports_multi_use():
    s = _script(
        {"scene_id": "a", "story_id": "s1", "text": "आंकड़ा 7.9 प्रतिशत"},
        {"scene_id": "b", "story_id": "s2", "text": "फिर 7.9 प्रतिशत"},
    )
    assert "7.9 प्रतिशत" in unused_figures(audit_script(s))


# ---------------------------------------------------------------- repeated sentences


def test_a_sentence_repeated_three_times_blocks():
    """A whole line copy-pasted across stories is a defect, not a refrain."""
    text = "रेलवे बोर्ड ने जाँच के आदेश दिए हैं आज"
    a = audit_script(
        _script(
            {"scene_id": "s1", "story_id": "s1", "text": text},
            {"scene_id": "s2", "story_id": "s2", "text": text},
            {"scene_id": "s3", "story_id": "s3", "text": text},
        )
    )
    crit = [f for f in a.findings if f.kind == "repeated_sentence" and f.severity == "critical"]
    assert crit
    assert not a.ok


def test_one_refrain_across_stories_is_a_warning_not_a_failure():
    """Thin writing, yes; a reason to block a whole run, no. (Seen in fixtures.)"""
    a = audit_script(
        _script(
            {"scene_id": "s1", "story_id": "a",
             "text": "सरकार ने डिजिटल इंडिया पर फैसला लिया इससे लाखों को फायदा"},
            {"scene_id": "s2", "story_id": "b",
             "text": "सरकार ने इसरो मिशन पर फैसला लिया इससे लाखों को फायदा"},
        )
    )
    assert a.ok
    assert all(f.severity == "minor" for f in a.findings if f.kind == "repeated_sentence")


def test_short_phrases_are_not_treated_as_duplicate_sentences():
    """'यह जरूरी है' twice is style, not a copy-paste — require four content words."""
    a = audit_script(
        _script(
            {"scene_id": "a", "story_id": "s1", "text": "यह जरूरी है"},
            {"scene_id": "b", "story_id": "s2", "text": "यह जरूरी है"},
        )
    )
    assert not [f for f in a.findings if f.kind == "repeated_sentence"]


# ------------------------------------------------------------------------ the hook


def test_hook_that_retells_the_story_is_critical():
    hook = "जीडीपी ग्रोथ 7.9 प्रतिशत और बड़ी खबरें"
    s = _script(
        {"scene_id": "s0", "story_id": "h", "text": hook},
        {
            "scene_id": "s1", "story_id": "h",
            "text": "भारत की जीडीपी ग्रोथ 7.9 प्रतिशत रही जो अनुमान से अधिक है",
        },
        {"scene_id": "s2", "story_id": "h", "text": "वृद्धि तीसरी तिमाही में मजबूत रही"},
    )
    a = audit_script(s, hook_text=hook)
    assert a.hook_overlap > 0.5
    assert [f for f in a.findings if f.kind == "hook_repeats_story"]


def test_hook_that_teases_is_left_alone():
    hook = "एक फैसला जो करोड़ों की जेब पर असर डालेगा"
    s = _script(
        {"scene_id": "s0", "story_id": "h", "text": hook},
        {"scene_id": "s1", "story_id": "h", "text": "भारत की जीडीपी वृद्धि 7.9 प्रतिशत रही"},
        {"scene_id": "s2", "story_id": "h", "text": "यह तीसरी तिमाही में मजबूत रही"},
    )
    a = audit_script(s, hook_text=hook)
    assert not [f for f in a.findings if f.kind == "hook_repeats_story"]
    assert a.ok


def test_hook_does_not_overlap_itself():
    """Regression: comparing the hook to a story that *contains* it always gave 100%."""
    hook = "रेल हादसे में चार की मौत"
    s = _script({"scene_id": "s0", "story_id": "r", "text": hook})
    a = audit_script(s, hook_text=hook)
    assert a.hook_overlap == 0.0


# -------------------------------------------------------------------- clean scripts


def test_a_well_structured_bulletin_is_clean():
    s = _script(
        {"scene_id": "s0", "story_id": "hook", "text": "तीन खबरें जो आज समझनी जरूरी हैं"},
        {"scene_id": "s1", "story_id": "gdp", "text": "जीडीपी वृद्धि 7.9 प्रतिशत रही"},
        {"scene_id": "s2", "story_id": "gdp", "text": "यह तीसरी तिमाही में मजबूत रही"},
        {"scene_id": "s3", "story_id": "rail", "text": "रेल हादसे में चार लोगों की मौत हुई"},
        {"scene_id": "s4", "story_id": "rail", "text": "रेलवे बोर्ड ने जाँच के आदेश दिए"},
    )
    a = audit_script(s, hook_text="तीन खबरें जो आज समझनी जरूरी हैं")
    assert a.ok, summarise(a)
    assert not a.findings


def test_empty_script_does_not_crash():
    a = audit_script({})
    assert a.scene_count == 0 and a.ok


def test_summary_is_human_readable():
    a = audit_script(
        _script(
            {"scene_id": "a", "story_id": "s1", "text": "आंकड़ा 7.9 प्रतिशत रहा आज"},
            {"scene_id": "b", "story_id": "s2", "text": "फिर वही 7.9 प्रतिशत आया"},
        )
    )
    assert "script audit:" in summarise(a)

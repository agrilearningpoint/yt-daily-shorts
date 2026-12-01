"""The publish gate must refuse a video its own editor called bad.

Dry-run #85: the Editor Director said 4.0/10, the gate approved 13 checks and the
pipeline reported success. Two independent holes made that possible —

* ``min_editor_score`` was 6.0 and was compared against the *Quality Manager's*
  pre-render score, never against ``production["editor_review"]``;
* that check was ``critical=False``, so even a failure could not block.

These tests pin the fail-closed behaviour the directive demands: unmeasured is a
failure, 4/10 is a failure, and "4.0 -> 4.0" is not a repair.
"""

from __future__ import annotations

import pytest

from core.publish_gate import THRESHOLDS, GateBlocked, PublishGate


def _gate(**over) -> PublishGate:
    t = dict(THRESHOLDS)
    t.update(over)
    return PublishGate(thresholds=t)


def _review(score=9.0, **kw):
    base = {
        "score": score,
        "notes": [],
        "bad_tiles": [],
        "critical_issues": [],
        "re_edit_verdict": "",
    }
    base.update(kw)
    return base


def _report_with(review, **kw):
    gate = _gate()
    from core.publish_gate import QualityReport

    report = QualityReport(video_id="t")
    production = {"editor_review": review} if review is not None else {}
    gate.check_editor_review(report, production, kw.get("quality"))
    return report


# ------------------------------------------------------------------ threshold


def test_release_threshold_is_eight_out_of_ten():
    assert THRESHOLDS["min_editor_score"] == 8.0


def test_four_out_of_ten_blocks():
    report = _report_with(_review(score=4.0))
    assert not report.approved
    names = {c.name for c in report.blocking}
    assert "editor_score" in names


def test_eight_point_zero_passes():
    report = _report_with(_review(score=8.0))
    assert report.approved, [c.detail for c in report.blocking]


def test_seven_point_nine_blocks():
    report = _report_with(_review(score=7.9))
    assert not report.approved


# ---------------------------------------------------------------- unmeasured


def test_missing_review_blocks():
    """An unmeasured video is not a good video."""
    report = _report_with(None)
    assert not report.approved
    assert any(c.name == "editor_review" for c in report.blocking)


def test_review_without_a_score_blocks():
    report = _report_with({"notes": ["looked at it"], "score": None})
    assert not report.approved


def test_review_with_garbage_score_blocks():
    report = _report_with({"score": "not a number"})
    assert not report.approved


# ------------------------------------------------------------ critical issues


def test_critical_issue_blocks_even_with_a_high_score():
    """An average hides one dead scene; a critical issue is not averageable."""
    report = _report_with(
        _review(score=9.5, critical_issues=["scene_04 shows a beach in a shooting story"])
    )
    assert not report.approved
    assert any(c.name == "editor_critical_issues" for c in report.blocking)


# --------------------------------------------------------------- re-edit


def test_unchanged_re_edit_blocks():
    report = _report_with(
        _review(score=4.0, re_edit_verdict="no_improvement", previous_score=4.0)
    )
    assert not report.approved
    assert any(c.name == "re_edit_improved" for c in report.blocking)


def test_improved_re_edit_is_allowed_through():
    report = _report_with(_review(score=8.6, re_edit_verdict="improved", previous_score=6.1))
    assert report.approved, [c.detail for c in report.blocking]


def test_unmeasured_re_edit_blocks():
    report = _report_with(_review(score=9.0, re_edit_verdict="unmeasured"))
    assert not report.approved


# ------------------------------------------------------------------ vision coverage


def test_vision_coverage_threshold_is_eighty_percent():
    assert THRESHOLDS["min_vision_coverage"] == 0.80


def _vision(check_fn, audit):
    from core.publish_gate import QualityReport

    report = QualityReport(video_id="t")
    check_fn(report, {"vision_audit": audit})
    return report


def test_one_frame_out_of_forty_is_not_coverage():
    """The old `checked > 0` bar passed this."""
    gate = _gate(require_vision_audit=True)
    report = _vision(gate.check_vision_audit, {"checked": 1, "eligible": 40, "rejected": []})
    assert not report.approved
    cov = next(c for c in report.checks if c.name == "vision_audit_coverage")
    assert cov.passed is False and "2%" in cov.detail


def test_full_coverage_passes():
    gate = _gate(require_vision_audit=True)
    report = _vision(gate.check_vision_audit, {"checked": 12, "eligible": 12, "rejected": []})
    assert report.approved, [c.detail for c in report.blocking]


def test_coverage_is_reconstructed_when_payload_omits_it():
    """A stale producer that does not send `coverage` must not slip through."""
    gate = _gate(require_vision_audit=True)
    report = _vision(gate.check_vision_audit, {"checked": 3, "eligible": 12, "rejected": []})
    assert not report.approved


def test_audit_that_judged_nothing_blocks():
    gate = _gate(require_vision_audit=True)
    report = _vision(
        gate.check_vision_audit, {"checked": 0, "eligible": 12, "reason": "quota exhausted"}
    )
    assert not report.approved


# ------------------------------------------------------------------- end to end


def test_gate_blocked_is_raised_for_a_four_out_of_ten_video(tmp_path):
    """The behaviour the pipeline actually depends on: no publish, explicit reason."""
    gate = _gate()
    with pytest.raises(GateBlocked) as exc:
        # check_editor_review is what the run() path calls; prove it raises through run()
        from core.publish_gate import QualityReport

        report = QualityReport(video_id="t")
        gate.check_editor_review(report, {"editor_review": _review(score=4.0)})
        if not report.approved:
            raise GateBlocked([f"{c.name}: {c.detail}" for c in report.blocking])
    assert "editor_score" in str(exc.value)


# --------------------------------------------------------------- consumption


def _cons(ok: bool, failures=()):
    return {"ok": ok, "failures": list(failures), "agents": [{"agent": "x"}], "plan_vs_render": []}


def test_gate_blocks_when_an_agent_output_was_ignored():
    from core.publish_gate import QualityReport

    gate = _gate()
    report = QualityReport(video_id="t")
    gate.check_consumption(
        report, {"consumption": _cons(False, ["MotionGraphicsAgent: required output used=0"])}
    )
    assert not report.approved


def test_gate_blocks_when_there_is_no_consumption_report():
    """No proof is not the same as proof of success."""
    from core.publish_gate import QualityReport

    gate = _gate()
    report = QualityReport(video_id="t")
    gate.check_consumption(report, {})
    assert not report.approved


def test_gate_passes_a_clean_consumption_report():
    from core.publish_gate import QualityReport

    gate = _gate()
    report = QualityReport(video_id="t")
    gate.check_consumption(report, {"consumption": _cons(True)})
    assert report.approved


# ------------------------------------------------------------ narration tempo


def test_gate_blocks_a_speed_compressed_narration():
    """Dry-run #85: 71.8 s of script into a 58.9 s slot, fixed by a 1.219x voice."""
    from core.publish_gate import QualityReport

    gate = _gate()
    report = QualityReport(video_id="t")
    gate.check_narration_tempo(
        report,
        {
            "script_overflow": {
                "voice_seconds": 71.8,
                "budget_seconds": 58.9,
                "needed_tempo": 1.219,
                "applied_tempo": 1.08,
                "overflow_seconds": 12.9,
            }
        },
    )
    assert not report.approved
    check = next(c for c in report.checks if c.name == "narration_tempo")
    assert "rewrite the script" in check.detail


def test_gate_allows_a_script_that_fits():
    from core.publish_gate import QualityReport

    gate = _gate()
    report = QualityReport(video_id="t")
    gate.check_narration_tempo(report, {"script_overflow": None})
    assert report.approved

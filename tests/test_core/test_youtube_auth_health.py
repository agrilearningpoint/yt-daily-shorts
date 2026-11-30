"""A dead YouTube token must be diagnosed where it happens, not at publish time.

On 2026-11-30 a token minted 17 days earlier was already dead. The pipeline rendered a complete
2-minute video and only then discovered it could not upload — because nothing ever checked the
refresh token before work started, and the error message read 'OAuth refresh failed', which looks
like a network glitch. These tests pin the diagnosis and the advice.
"""

from __future__ import annotations

from youtube.oauth import YouTubeOAuthManager


def test_dead_token_names_the_seven_day_testing_rule():
    msg = YouTubeOAuthManager._explain_dead_token(
        "invalid_grant: Token has been expired or revoked."
    )
    assert "7 days" in msg
    assert "Testing" in msg
    assert "PUBLISH APP" in msg  # the one action that makes the next token permanent
    assert "one_click_auth" in msg  # and where to mint the new one
    assert "invalid_grant" in msg  # keep google's original words for the record


def test_other_failures_are_not_misreported_as_dead_tokens():
    msg = YouTubeOAuthManager._explain_dead_token("Connection reset by peer")
    assert "7 days" not in msg
    assert msg.startswith("OAuth refresh failed")


def test_missing_token_is_reported_before_any_upload():
    m = YouTubeOAuthManager("", "")
    assert m.get_credentials() is None
    assert "missing" in m.last_error.lower()

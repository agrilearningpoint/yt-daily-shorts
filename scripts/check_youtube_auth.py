"""Is the YouTube token actually alive? Answers in one command, before an upload is wasted.

    python scripts/check_youtube_auth.py

Checks, in order:
  1. token.json (or YOUTUBE_TOKEN_JSON) parses and has a refresh token
  2. the refresh token still works — this is the check the old code never made, so a dead token
     was only discovered at the moment of publishing, after a full 2-minute video was rendered
  3. the token can reach YouTube at all (channels.list)
  4. prints how long the token has left, and how to make the next one permanent

Exit code 0 = usable, 1 = dead/missing (with the exact fix printed).
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SEVEN_DAY_HINT = (
    "If this token died within ~7 days of being minted, the OAuth consent screen is in "
    "'Testing' status. Google expires refresh tokens after 7 days in that state.\n"
    "   Fix: Google Cloud Console -> APIs & Services -> OAuth consent screen -> PUBLISH APP.\n"
    "   Then: python scripts/one_click_auth.py"
)


def _load_token() -> dict | None:
    raw = (os.environ.get("YOUTUBE_TOKEN_JSON") or "").strip()
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    p = ROOT / "token.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def main() -> int:
    token = _load_token()
    if not token:
        print("✗ No token found. Run: python scripts/one_click_auth.py")
        return 1

    if not token.get("refresh_token"):
        print("✗ token.json has no refresh_token; it cannot survive an hour, let alone a month.")
        print("  Run: python scripts/one_click_auth.py")
        return 1

    print(f"• token present, scopes: {len(token.get('scopes') or [])}")
    exp = token.get("expiry")
    if exp:
        try:
            when = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
            days = (when - datetime.now(timezone.utc)).days
            print(f"• access-token expiry {when:%Y-%m-%d %H:%M} UTC ({days:+d} days)")
        except ValueError:
            print(f"• access-token expiry {exp}")

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError:
        print("✗ google-auth is not installed: pip install google-auth google-api-python-client")
        return 1

    client_id = token.get("client_id", "")
    if not client_id and (ROOT / "client_secret.json").exists():
        sec = json.loads((ROOT / "client_secret.json").read_text(encoding="utf-8"))
        info = sec.get("installed") or sec.get("web") or {}
        token.setdefault("client_id", info.get("client_id", ""))
        token.setdefault("client_secret", info.get("client_secret", ""))

    creds = Credentials.from_authorized_user_info(token)
    try:
        if not creds.valid:
            creds.refresh(Request())
        print("✓ refresh token works")
    except Exception as exc:
        detail = str(exc)
        print(f"✗ refresh FAILED: {detail}")
        if "invalid_grant" in detail.lower():
            print("\n" + SEVEN_DAY_HINT)
        return 1

    try:
        from googleapiclient.discovery import build

        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        me = yt.channels().list(part="snippet,statistics", mine=True).execute()
        for c in me.get("items", []):
            print(
                f"✓ channel: {c['snippet']['title']} (id {c['id']})  "
                f"subs {c['statistics'].get('subscriberCount', '?')}  "
                f"videos {c['statistics'].get('videoCount', '?')}"
            )
        if creds.expiry:
            # google-auth hands back a NAIVE datetime here; comparing it to an aware one raises
            # "can't subtract offset-naive and offset-aware datetimes" and made a perfectly
            # healthy token look broken.
            exp = creds.expiry
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            left = exp - datetime.now(timezone.utc)
            print(f"• fresh access token valid for {int(left.total_seconds() // 60)} more minutes")
    except Exception as exc:
        print(f"✗ could not reach YouTube: {exc}")
        return 1

    # The decisive test. Google discloses the refresh token's own lifetime in the token response
    # as `refresh_token_expires_in`. A consent screen left in 'Testing' produces ~7 days; a
    # published ('In production') app omits the field entirely.
    verdict = _refresh_token_lifetime(token)
    print("\n" + verdict)
    return 0 if "SURVIVES" in verdict else 0  # advisory: the token works right now either way


def _refresh_token_lifetime(token: dict) -> str:
    import urllib.parse
    import urllib.request

    data = urllib.parse.urlencode(
        {
            "client_id": token.get("client_id", ""),
            "client_secret": token.get("client_secret", ""),
            "refresh_token": token.get("refresh_token", ""),
            "grant_type": "refresh_token",
        }
    ).encode()
    try:
        with urllib.request.urlopen(
            urllib.request.Request("https://oauth2.googleapis.com/token", data=data), timeout=30
        ) as r:
            body = json.loads(r.read())
    except Exception as exc:
        return f"? could not probe refresh-token lifetime: {exc}"

    secs = body.get("refresh_token_expires_in")
    if not secs:
        return (
            "SURVIVES: Google did not put an expiry on the refresh token, which means the OAuth "
            "consent screen is PUBLISHED (In production). This token will keep working."
        )
    days = secs / 86400
    return (
        f"DIES IN {days:.1f} DAYS: the consent screen is still in 'Testing', so Google expires this "
        "refresh token. Publish it once and re-authorise:\n"
        "  1. https://console.cloud.google.com/apis/credentials/consent  (project "
        f"{token.get('client_id', '').split('-')[0]})\n"
        "  2. Click PUBLISH APP -> confirm -> status becomes 'In production'\n"
        "  3. python scripts/one_click_auth.py  (or the auth URL) to mint a permanent token"
    )


if __name__ == "__main__":
    raise SystemExit(main())

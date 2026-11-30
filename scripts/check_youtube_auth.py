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
            left = (creds.expiry - datetime.now(timezone.utc))
            print(f"• fresh access token valid for {int(left.total_seconds() // 60)} more minutes")
    except Exception as exc:
        print(f"✗ could not reach YouTube: {exc}")
        return 1

    print("\nToken is usable. To keep it that way, make sure the consent screen is 'In production'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

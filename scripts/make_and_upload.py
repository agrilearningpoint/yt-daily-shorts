"""Build one real news bulletin, then upload it UNLISTED with full SEO.

    python scripts/make_and_upload.py            # build + upload
    python scripts/make_and_upload.py --build    # build only, print the run id

Flags that only exist for constrained CI boxes (2 GB RAM) are set from env, so production
behaviour is unchanged: YT_HEAVY=0 turns off the depth-motion model.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from core.configuration import load_config  # noqa: E402
from core.history import HistoryStore  # noqa: E402
from core.orchestrator import DailyOrchestrator, VideoTask  # noqa: E402
from core.state_manager import StateManager  # noqa: E402


async def build() -> str:
    cfg = load_config()
    cfg.set_dry_run(True)  # build the real file; nothing leaves the machine here
    if os.getenv("YT_HEAVY", "1") == "0":
        cfg.video.depth_motion = False
        cfg.video.background_music = False
    state = StateManager(cfg.database.sqlite_path)
    orch = DailyOrchestrator(cfg, state, HistoryStore("data/history.json"))
    vs = await orch.run_pipeline(VideoTask("news", "Test Roundup", "05:30", 1, "monday"))
    print(f"RESULT: video_id={vs.video_id} state={vs.state} err={vs.error_message}")
    if str(vs.state).endswith("FAILED"):
        raise SystemExit(1)
    return vs.video_id


def upload(video_id: str) -> dict:
    from youtube.oauth import YouTubeOAuthManager
    from youtube.uploader import YouTubeUploader, publish_key

    con = sqlite3.connect("data/yt_shorts.db")

    def payload(stage: str) -> dict:
        row = con.execute(
            "select data_json from checkpoints where video_id=? and stage=?", (video_id, stage)
        ).fetchone()
        if not row:
            raise SystemExit(f"missing checkpoint: {stage}")
        return json.loads(row[0])

    seo = payload("seo_optimization")
    prod = payload("video_production")
    video = Path(prod["video_path"])
    if not video.exists():
        raise SystemExit(f"rendered file is gone: {video}")
    thumb = Path(f"output/{video_id}/thumbnail.jpg")
    srt = next(iter(Path(f"output/{video_id}").glob("*.srt")), None)

    oauth = YouTubeOAuthManager(
        client_secret_json=Path("client_secret.json").read_text(encoding="utf-8"),
        token_json=Path("token.json").read_text(encoding="utf-8"),
    )
    up = YouTubeUploader(oauth, dry_run=False, strict=True)
    return up.upload_video(
        video_path=str(video),
        title=seo["title"][:100],
        description=seo["description"],
        tags=seo.get("tags") or [],
        category_id=str(seo.get("category_id") or "25"),
        privacy_status="unlisted",
        language="hi",
        thumbnail_path=str(thumb) if thumb.exists() else None,
        publishing_key=publish_key("news"),
        force=True,
        captions_path=str(srt) if srt else None,
        playlist_title="",
        comment=seo["title"],
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true", help="only build, do not upload")
    ap.add_argument("--video-id", default="", help="upload an existing run instead of building")
    a = ap.parse_args()

    vid = a.video_id or asyncio.run(build())
    print(f"VIDEO_ID: {vid}")
    if a.build:
        return 0
    res = upload(vid)
    print("\n=== UPLOAD RESULT ===")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res and res.get("id") else 1


if __name__ == "__main__":
    raise SystemExit(main())

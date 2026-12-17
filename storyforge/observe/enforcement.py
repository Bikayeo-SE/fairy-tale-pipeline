"""G3 — poll enforcement signals after publishing (docs/03-COMPLIANCE.md part B, G3).

New videos in their first 7 days. Each poll is written to the `enforcement` table; a signal worth
alerting on opens a `critical` finding (one open finding per video). Signal table:

  status.rejectionReason      → policy / rights     → ALERT
  status.uploadStatus         rejected, deleted      → ALERT
  status.failureReason        codec, conversion…     → TECHNICAL, no alert
  contentRating.ytRating      ytAgeRestricted        → ALERT (a children's channel with an age restriction = broken)
  regionRestriction.blocked   present / grows       → ALERT
  status.privacyStatus        public → private       → ALERT (a sign of enforcement action)
  TikTok status/fetch         spam_risk_*, FAILED    → ALERT; PUBLISH_COMPLETE ≠ passed moderation

    python -m storyforge.observe.enforcement [--days 7]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from storyforge.comply.models import ProviderError
from storyforge.core import db as dbmod
from storyforge.core.config import ConfigError, load_publish
from storyforge.publish import tiktok, youtube

log = logging.getLogger(__name__)

RULE_KEY = "enforcement"


@dataclass
class Signal:
    upload_status: str | None = None
    rejection_reason: str | None = None
    yt_rating: str | None = None
    blocked_regions: list[str] | None = None
    privacy_status: str | None = None
    tiktok_status: str | None = None
    alert: str | None = None  # None = fine


def classify_youtube(item: dict, previously_public: bool) -> Signal:
    st, cd = item.get("status", {}), item.get("contentDetails", {})
    sig = Signal(
        upload_status=st.get("uploadStatus"),
        rejection_reason=st.get("rejectionReason"),
        yt_rating=cd.get("contentRating", {}).get("ytRating"),
        blocked_regions=list(cd.get("regionRestriction", {}).get("blocked") or []),
        privacy_status=st.get("privacyStatus"),
    )
    if sig.rejection_reason:
        sig.alert = f"rejectionReason={sig.rejection_reason}"
    elif sig.upload_status in ("rejected", "deleted"):
        sig.alert = f"uploadStatus={sig.upload_status}"
    elif sig.yt_rating == "ytAgeRestricted":
        sig.alert = "ytAgeRestricted — an age-restricted children's channel is completely broken"
    elif sig.blocked_regions:
        sig.alert = f"blocked by region: {sig.blocked_regions}"
    elif previously_public and sig.privacy_status == "private":
        sig.alert = "privacyStatus flipped back to private by itself — a sign of enforcement action"
    # failureReason: technical, NO alert — only recorded in raw
    return sig


def classify_tiktok(status: dict) -> Signal:
    s = str(status.get("status", ""))
    sig = Signal(tiktok_status=s)
    if s.startswith("spam_risk") or s == "FAILED":
        sig.alert = f"tiktok {s}: {status.get('fail_reason', '')}"
    return sig


def classify_tiktok_listing(video_id: str, videos: list[dict]) -> Signal:
    """G3 for a manually posted TikTok video: only video.query is available. Missing from the list → alert."""
    if any(str(v.get("id")) == str(video_id) for v in videos):
        return Signal(tiktok_status="listed")
    return Signal(tiktok_status="missing", alert="tiktok video is no longer in the account listing (removed or hidden?)")


def _open_finding(conn, pub_id: str, text: str, detail: dict) -> bool:
    exists = conn.fetchone(
        "SELECT id FROM findings WHERE rule_key = %s AND publication_id = %s AND resolved_at IS NULL", (RULE_KEY, pub_id)
    )
    if exists:
        return False
    conn.execute(
        "INSERT INTO findings (date, rule_key, publication_id, severity, action_text, detail) VALUES (CURRENT_DATE, %s, %s, 'critical', %s, %s::jsonb)",
        (RULE_KEY, pub_id, text, json.dumps(detail, ensure_ascii=False)),
    )
    return True


def run(yt_clients: dict[str, youtube.YouTubeClient], tt_clients: dict[str, tiktok.TikTokClient], days: int = 7) -> dict:
    """Return {'checked': n, 'alerts': n, 'errors': n}. Clients are keyed by lang; a lang with no client is skipped."""
    since = datetime.now(UTC) - timedelta(days=days)
    out = {"checked": 0, "alerts": 0, "errors": 0}
    with dbmod.connect() as conn:
        rows = conn.fetchall(
            """SELECT id::text, platform, platform_video_id, lang, status, extra
               FROM publications WHERE published_at >= %s AND status NOT IN ('failed', 'rejected')""",
            (since,),
        )
        for pub_id, platform, vid, lang, status, extra in rows:
            client = (yt_clients if platform == "youtube" else tt_clients).get(lang)
            if client is None:
                continue
            try:
                if platform == "youtube":
                    item = client.get_status(vid)
                    sig = classify_youtube(item, previously_public=(status == "public"))
                    raw = item
                elif (extra or {}).get("manual"):
                    # manual post: there is no publish_id for status/fetch → check with video.query;
                    # a video no longer in the account listing = removed/hidden
                    raw = {"videos": client.query_videos([vid])}
                    sig = classify_tiktok_listing(vid, raw["videos"])
                else:
                    raw = client.fetch_status(vid)
                    sig = classify_tiktok(raw)
            except ProviderError as e:
                out["errors"] += 1
                log.error("G3 %s %s: %s", platform, vid, e)
                continue
            conn.execute(
                """INSERT INTO enforcement (publication_id, upload_status, rejection_reason, yt_rating, blocked_regions,
                                            tiktok_status, privacy_status, raw)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                (pub_id, sig.upload_status, sig.rejection_reason, sig.yt_rating, sig.blocked_regions or [],
                 sig.tiktok_status, sig.privacy_status, json.dumps(raw, ensure_ascii=False)),
            )
            out["checked"] += 1
            if sig.alert:
                text = f"{platform} {vid}: {sig.alert}. Open Studio/TikTok for details; consider taking the video down and re-reviewing the script."
                if _open_finding(conn, pub_id, text, {"platform": platform, "video_id": vid, "alert": sig.alert}):
                    out["alerts"] += 1
                    log.error("G3 ALERT %s", text)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = load_publish()
    dbmod.sync_from_jsonl()
    yt = {}
    for lang in cfg.youtube.channels:
        try:
            yt[lang] = youtube.build_client(cfg.youtube, lang)
        except ConfigError as e:
            log.warning("YouTube %s: %s — skipped", lang, e)
    tt = {}
    for lang in cfg.tiktok.accounts:
        try:
            tt[lang] = tiktok.build_client(cfg.tiktok, lang)
        except (ConfigError, ProviderError) as e:
            log.warning("TikTok %s: %s — skipped", lang, e)
    print(json.dumps(run(yt, tt, args.days)))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

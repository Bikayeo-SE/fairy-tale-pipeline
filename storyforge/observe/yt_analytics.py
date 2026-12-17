"""YouTube Analytics API — per-video retention curve → the `retention` table (03:00).

`reports.query(dimensions=elapsedVideoTimeRatio, metrics=audienceWatchRatio)` returns ~100 points
0.00…1.00. Only videos public for ≥ 2 and ≤ 30 days (the newest replaces the old one).

    python -m storyforge.observe.yt_analytics
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime, timedelta
from typing import Protocol

from storyforge.comply.models import ProviderError
from storyforge.core import db as dbmod
from storyforge.core.config import ConfigError, load_publish, load_settings

log = logging.getLogger(__name__)


class AnalyticsClient(Protocol):
    def retention(self, video_id: str, start: str, end: str) -> list[tuple[float, float]]: ...


class GoogleAnalytics:
    def __init__(self, refresh_token: str):
        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as e:
            raise ConfigError("google-api-python-client is missing") from e
        s = load_settings()
        s.require("yt_client_id", "yt_client_secret")
        creds = Credentials(None, refresh_token=refresh_token, token_uri="https://oauth2.googleapis.com/token",
                            client_id=s.yt_client_id, client_secret=s.yt_client_secret,
                            scopes=["https://www.googleapis.com/auth/yt-analytics.readonly"])
        self._api = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)

    def retention(self, video_id: str, start: str, end: str) -> list[tuple[float, float]]:
        try:
            resp = self._api.reports().query(
                ids="channel==MINE", startDate=start, endDate=end, metrics="audienceWatchRatio",
                dimensions="elapsedVideoTimeRatio", filters=f"video=={video_id}",
            ).execute()
        except Exception as e:
            raise ProviderError(f"analytics query {video_id}: {e}") from e
        return [(float(r[0]), float(r[1])) for r in resp.get("rows", [])]


def build_client(lang: str) -> GoogleAnalytics:
    ch = load_publish().youtube.channels[lang]
    s = load_settings()
    s.require(ch.refresh_token_env.lower())
    return GoogleAnalytics(getattr(s, ch.refresh_token_env.lower()))


def run(clients: dict[str, AnalyticsClient], min_age_days: int = 2, max_age_days: int = 30) -> dict:
    now = datetime.now(UTC)
    out = {"videos": 0, "points": 0, "errors": 0}
    with dbmod.connect() as conn:
        rows = conn.fetchall(
            """SELECT id::text, lang, platform_video_id, published_at FROM publications
               WHERE platform = 'youtube' AND status = 'public'
                 AND published_at BETWEEN %s AND %s""",
            (now - timedelta(days=max_age_days), now - timedelta(days=min_age_days)),
        )
        for pid, lang, vid, pub_at in rows:
            client = clients.get(lang)
            if client is None:
                continue
            try:
                pts = client.retention(vid, pub_at.date().isoformat(), now.date().isoformat())
            except ProviderError as e:
                out["errors"] += 1
                log.error("%s: %s", vid, e)
                continue
            if not pts:
                continue
            conn.execute("DELETE FROM retention WHERE publication_id = %s", (pid,))
            for ratio, watch in pts:
                conn.execute("INSERT INTO retention (publication_id, ratio_bucket, watch_ratio) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                             (pid, round(ratio, 2), watch))
            out["videos"] += 1
            out["points"] += len(pts)
    return out


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    dbmod.sync_from_jsonl()
    clients = {}
    for lang in load_publish().youtube.channels:
        try:
            clients[lang] = build_client(lang)
        except ConfigError as e:
            log.warning("%s: %s — skipped", lang, e)
    print(json.dumps(run(clients)))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

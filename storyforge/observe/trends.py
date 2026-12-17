"""Trend scan → `trend_raw` (04:00). Builds our own data store; no API exposes
"trends" directly, so we record multi-region mostPopular and autocomplete suggestions every day and
compute the growth ourselves in `advise/score.py`.

Sources:
- YouTube `videos.list?chart=mostPopular` per region × category (OAuth of the vi channel, 1 unit per call).
- YouTube autocomplete (`suggestqueries.google.com`, unofficial, no key needed) —
  niche phrases around the seeds in trends.yaml. On failure it logs the error and does not stop the job.
- TikTok Creative Center: no API — a manual 20-minute review per week (docs/02-PLAN.md).

    python -m storyforge.observe.trends
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Protocol

import httpx

from storyforge.comply.models import ProviderError
from storyforge.core import db as dbmod
from storyforge.core.config import (
    ConfigError,
    TrendsConfig,
    load_publish,
    load_settings,
    load_trends,
)
from storyforge.core.retry import api_retry

log = logging.getLogger(__name__)


class TrendClient(Protocol):
    def most_popular(self, region: str, category_id: str, max_results: int) -> list[dict]: ...
    def autocomplete(self, query: str, hl: str, gl: str) -> list[str]: ...


# ---------------------------------------------------------------- real client


class GoogleTrends:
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
                            scopes=["https://www.googleapis.com/auth/youtube.force-ssl"])
        self._yt = build("youtube", "v3", credentials=creds, cache_discovery=False)

    def most_popular(self, region: str, category_id: str, max_results: int) -> list[dict]:
        try:
            resp = self._yt.videos().list(
                part="snippet,statistics", chart="mostPopular", regionCode=region,
                videoCategoryId=category_id, maxResults=max_results,
            ).execute()
        except Exception as e:
            raise ProviderError(f"mostPopular {region}/{category_id}: {e}") from e
        out = []
        for it in resp.get("items", []):
            sn, st = it.get("snippet", {}), it.get("statistics", {})
            out.append({
                "video_id": it.get("id"), "title": sn.get("title", ""), "channel": sn.get("channelTitle", ""),
                "published_at": sn.get("publishedAt"), "views": int(st.get("viewCount", 0) or 0),
                "tags": sn.get("tags", [])[:20],
            })
        return out

    def autocomplete(self, query: str, hl: str, gl: str) -> list[str]:
        @api_retry(exceptions=(httpx.HTTPError,), attempts=3, max_wait_s=10)
        def _go():
            r = httpx.get("https://suggestqueries.google.com/complete/search",
                          params={"client": "firefox", "ds": "yt", "hl": hl, "gl": gl, "q": query}, timeout=15)
            r.raise_for_status()
            return r.json()

        try:
            data = _go()
        except (httpx.HTTPError, ValueError) as e:
            raise ProviderError(f"autocomplete {query!r}: {e}") from e
        return [str(x) for x in (data[1] if len(data) > 1 else [])]


def build_client(lang: str = "vi") -> GoogleTrends:
    ch = load_publish().youtube.channels[lang]
    s = load_settings()
    s.require(ch.refresh_token_env.lower())
    return GoogleTrends(getattr(s, ch.refresh_token_env.lower()))


# ---------------------------------------------------------------- scan


def run(client: TrendClient, cfg: TrendsConfig | None = None) -> dict:
    cfg = cfg or load_trends()
    out = {"most_popular": 0, "autocomplete": 0, "errors": 0}
    now = datetime.now(UTC)
    with dbmod.connect() as conn:
        for region in cfg.youtube.regions:
            for cat in cfg.youtube.category_ids:
                try:
                    items = client.most_popular(region, cat, cfg.youtube.max_results)
                except ProviderError as e:
                    out["errors"] += 1
                    log.error("%s", e)
                    continue
                conn.execute(
                    "INSERT INTO trend_raw (source, region, category, captured_at, payload) VALUES (%s,%s,%s,%s,%s::jsonb)",
                    ("yt_most_popular", region, cat, now, json.dumps({"items": items}, ensure_ascii=False)),
                )
                out["most_popular"] += len(items)
        for lang, ac in cfg.autocomplete.items():
            for seed in ac.seeds:
                try:
                    sugg = client.autocomplete(seed, ac.hl, ac.gl)
                except ProviderError as e:
                    out["errors"] += 1
                    log.error("%s", e)
                    continue
                conn.execute(
                    "INSERT INTO trend_raw (source, region, category, captured_at, payload) VALUES (%s,%s,%s,%s,%s::jsonb)",
                    ("yt_autocomplete", ac.gl, lang, now, json.dumps({"seed": seed, "suggestions": sugg}, ensure_ascii=False)),
                )
                out["autocomplete"] += len(sugg)
    return out


# ---------------------------------------------------------------- FakeTrends


class FakeTrends:
    def __init__(self, titles: list[str] | None = None, suggestions: list[str] | None = None):
        self.titles = titles or ["Tấm Cám kể chuyện", "Peppa Pig", "Cô bé quàng khăn đỏ"]
        self.suggestions = suggestions or ["truyện cổ tích tấm cám", "truyện cổ tích thạch sanh"]
        self.calls: list[tuple] = []

    def most_popular(self, region, category_id, max_results):
        self.calls.append(("mp", region, category_id))
        return [{"video_id": f"{region}{category_id}{i}", "title": t, "channel": "c", "published_at": None, "views": 1000 * (i + 1), "tags": []}
                for i, t in enumerate(self.titles)]

    def autocomplete(self, query, hl, gl):
        self.calls.append(("ac", query))
        return list(self.suggestions)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    print(json.dumps(run(build_client()), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ConfigError, ProviderError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

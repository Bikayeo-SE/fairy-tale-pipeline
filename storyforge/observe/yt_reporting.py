"""YouTube Reporting API — create jobs (week 1!) and load the nightly CSVs into `metrics_daily`.

The Reporting API only backfills 30 days COUNTED FROM THE MOMENT THE JOB IS CREATED. That is why `create-jobs` is the
first task of the project, before any other code; every day of delay is a day of history lost for good.

    python -m storyforge.observe.yt_reporting create-jobs --lang vi
    python -m storyforge.observe.yt_reporting fetch            # 02:00 every night, retry 3 times

Four report types (docs/02-PLAN.md): channel_basic_a3, channel_reach_basic_a1 (the ONLY place
with impressions/CTR), channel_traffic_source_a3, channel_demographics_a1.
Only the first two feed metrics_daily; the last two keep the raw CSV for later analysis.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from storyforge.comply.models import ProviderError
from storyforge.core import db as dbmod
from storyforge.core.config import ROOT, ConfigError, load_publish, load_settings
from storyforge.core.retry import api_retry

log = logging.getLogger(__name__)

REPORT_TYPES = ["channel_basic_a3", "channel_reach_basic_a1", "channel_traffic_source_a3", "channel_demographics_a1"]
STATE_DIR = ROOT / "out" / "reporting"


class ReportingClient(Protocol):
    def list_jobs(self) -> list[dict]: ...
    def create_job(self, report_type_id: str, name: str) -> dict: ...
    def list_reports(self, job_id: str, created_after: str | None) -> list[dict]: ...
    def download(self, url: str) -> str: ...


# ---------------------------------------------------------------- real client


class GoogleReporting:
    def __init__(self, refresh_token: str):
        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as e:
            raise ConfigError("google-api-python-client is missing") from e
        s = load_settings()
        s.require("yt_client_id", "yt_client_secret")
        self._creds = Credentials(
            None, refresh_token=refresh_token, token_uri="https://oauth2.googleapis.com/token",
            client_id=s.yt_client_id, client_secret=s.yt_client_secret,
            scopes=["https://www.googleapis.com/auth/yt-analytics.readonly"],
        )
        self._api = build("youtubereporting", "v1", credentials=self._creds, cache_discovery=False)

    def list_jobs(self) -> list[dict]:
        try:
            return self._api.jobs().list().execute().get("jobs", [])
        except Exception as e:
            raise ProviderError(f"reporting jobs.list: {e}") from e

    def create_job(self, report_type_id: str, name: str) -> dict:
        try:
            return self._api.jobs().create(body={"reportTypeId": report_type_id, "name": name}).execute()
        except Exception as e:
            raise ProviderError(f"reporting jobs.create {report_type_id}: {e}") from e

    def list_reports(self, job_id: str, created_after: str | None) -> list[dict]:
        try:
            kw = {"jobId": job_id}
            if created_after:
                kw["createdAfter"] = created_after
            return self._api.jobs().reports().list(**kw).execute().get("reports", [])
        except Exception as e:
            raise ProviderError(f"reporting reports.list: {e}") from e

    def download(self, url: str) -> str:
        import google.auth.transport.requests
        import httpx

        self._creds.refresh(google.auth.transport.requests.Request())

        @api_retry(exceptions=(httpx.HTTPError,), attempts=3, max_wait_s=20)
        def _go():
            r = httpx.get(url, headers={"Authorization": f"Bearer {self._creds.token}"}, timeout=120, follow_redirects=True)
            r.raise_for_status()
            return r.text

        try:
            return _go()
        except httpx.HTTPError as e:
            raise ProviderError(f"reporting download: {e}") from e


def build_client(lang: str) -> GoogleReporting:
    cfg = load_publish()
    ch = cfg.youtube.channels[lang]
    s = load_settings()
    s.require(ch.refresh_token_env.lower())
    return GoogleReporting(getattr(s, ch.refresh_token_env.lower()))


# ---------------------------------------------------------------- create jobs


def create_jobs(client: ReportingClient, lang: str) -> list[str]:
    existing = {j.get("reportTypeId") for j in client.list_jobs()}
    created = []
    for rt in REPORT_TYPES:
        if rt in existing:
            log.info("%s: job %s already exists", lang, rt)
            continue
        client.create_job(rt, f"storyforge-{lang}-{rt}")
        created.append(rt)
        log.info("%s: CREATED job %s — the 30-day backfill starts today", lang, rt)
    return created


# ---------------------------------------------------------------- load CSV


# column name in the Reporting API CSV → metrics_daily column
COLUMN_MAP = {
    "views": "views",
    "watch_time_minutes": "watch_minutes",
    "average_view_duration_percentage": "avg_view_pct",
    "impressions": "impressions",
    "impressions_click_through_rate": "ctr",
    "likes": "likes",
    "comments": "comments",
    "shares": "shares",
    "subscribers_gained": "subs_gained",
}
SUM_COLS = {"views", "watch_minutes", "impressions", "likes", "comments", "shares", "subs_gained"}
AVG_COLS = {"avg_view_pct", "ctr"}


@dataclass
class DailyRow:
    video_id: str
    date: str
    values: dict[str, float]


def parse_report(csv_text: str) -> list[DailyRow]:
    """Merge to (video_id, date): count columns are summed, ratio columns use a views-weighted average."""
    reader = csv.DictReader(io.StringIO(csv_text))
    acc: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    weight: dict[tuple[str, str], float] = defaultdict(float)
    for row in reader:
        vid, date = row.get("video_id"), row.get("date")
        if not vid or not date:
            continue
        key = (vid, date)
        views = float(row.get("views") or 0)
        for src, dst in COLUMN_MAP.items():
            if src not in row or row[src] in ("", None):
                continue
            v = float(row[src])
            if dst in SUM_COLS:
                acc[key][dst] += v
            else:
                acc[key][dst] += v * max(views, 1.0)
        weight[key] += max(views, 1.0)
    out = []
    for key, vals in acc.items():
        vals = dict(vals)
        for c in AVG_COLS:
            if c in vals and weight[key]:
                vals[c] = vals[c] / weight[key]
        out.append(DailyRow(key[0], key[1], vals))
    return out


def _load_state() -> dict:
    p = STATE_DIR / "state.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_state(st: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / "state.json").write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def upsert_metrics(conn, rows: list[DailyRow], source: str) -> int:
    vid_to_pub = {
        vid: pid for pid, vid in conn.fetchall("SELECT id::text, platform_video_id FROM publications WHERE platform = 'youtube'")
    }
    n = 0
    for r in rows:
        pid = vid_to_pub.get(r.video_id)
        if pid is None:
            continue  # the video was not published by the pipeline (or publications is not synced yet)
        cols = list(r.values)
        sets = ", ".join(f"{c} = COALESCE(EXCLUDED.{c}, metrics_daily.{c})" for c in cols)
        conn.execute(
            f"""INSERT INTO metrics_daily (publication_id, date, {', '.join(cols)}, source_report)
                VALUES (%s, %s, {', '.join(['%s'] * len(cols))}, %s)
                ON CONFLICT (publication_id, date) DO UPDATE SET {sets}, source_report = EXCLUDED.source_report""",
            (pid, r.date, *[r.values[c] for c in cols], source),
        )
        n += 1
    return n


def fetch(client: ReportingClient, lang: str) -> dict:
    """Download the new reports of every job, write the raw CSV, load the 2 main reports into metrics_daily."""
    st = _load_state()
    key = f"{lang}"
    st.setdefault(key, {})
    out = {"reports": 0, "rows": 0}
    with dbmod.connect() as conn:
        for job in client.list_jobs():
            jid, rt = job["id"], job.get("reportTypeId", "?")
            last = st[key].get(jid)
            reports = client.list_reports(jid, last)
            for rep in sorted(reports, key=lambda r: r.get("createTime", "")):
                text = client.download(rep["downloadUrl"])
                raw_dir = STATE_DIR / lang / rt
                raw_dir.mkdir(parents=True, exist_ok=True)
                (raw_dir / f"{rep['id']}.csv").write_text(text, encoding="utf-8")
                out["reports"] += 1
                if rt in ("channel_basic_a3", "channel_reach_basic_a1"):
                    out["rows"] += upsert_metrics(conn, parse_report(text), f"{rt}:{rep['id']}")
                st[key][jid] = rep.get("createTime", datetime.now(UTC).isoformat())
                _save_state(st)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["create-jobs", "fetch"])
    ap.add_argument("--lang", default=None, help="default: every channel in publish.yaml")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    langs = [args.lang] if args.lang else list(load_publish().youtube.channels)
    if args.cmd == "fetch":
        dbmod.sync_from_jsonl()
    for lang in langs:
        client = build_client(lang)
        if args.cmd == "create-jobs":
            print(lang, "created:", create_jobs(client, lang))
        else:
            print(lang, json.dumps(fetch(client, lang)))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ConfigError, ProviderError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)


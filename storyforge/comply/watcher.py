"""Platform policy watcher — detects changes and OPENS A PENDING-REVIEW ITEM. Nothing more.

Rule 6 (CLAUDE.md, D-008): the watcher never edits `config/rules/`. This file imports
nothing that could write to the config; `on_change` in policy_sources.yaml accepts only
`open_review`, enforced from load time.

Three kinds of source (docs/03-COMPLIANCE.md part A):
- RSS: remember the id/link of the newest entry; a newer entry -> open an alert.
- HTML: download, strip nav/footer/script, normalise whitespace, SHA-256 hash; different
  from last time -> alert with a diff summary. YouTube policy pages carry no update date, so this is
  the only way.
- Headless: the TikTok Community Guidelines are an SPA, and a plain fetch returns the 03/2023 version. Use
  Playwright if installed; if it is not, warn and skip that source (do not pretend it was checked).

State goes in out/policy/state.json and alerts in out/policy/alerts.jsonl — the same columns as the two tables
policy_sources / policy_alerts in docs/01-SPEC.md. The first run only records a baseline.

    python -m storyforge.comply.watcher [--baseline] [--only name]
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import logging
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar, Literal

import httpx

from storyforge.core.config import (
    ROOT,
    ConfigError,
    PolicySource,
    PolicySourcesConfig,
    load_policy_sources,
)
from storyforge.core.retry import api_retry

log = logging.getLogger(__name__)

STATE_DIR = ROOT / "out" / "policy"
Fetcher = Callable[[str], str]


class WatcherError(RuntimeError):
    """A review command with bad arguments: the id is missing / not unique, or the name or decision is empty."""

UA = "storyforge-policy-watcher/1 (+https://github.com/; monitors public policy pages)"


# ---------------------------------------------------------------- fetch


def http_fetch(url: str, timeout: float = 30.0) -> str:
    @api_retry(exceptions=(httpx.HTTPError,), attempts=3, max_wait_s=15)
    def _go() -> str:
        r = httpx.get(url, timeout=timeout, follow_redirects=True, headers={"User-Agent": UA})
        r.raise_for_status()
        return r.text

    return _go()


def headless_fetch(url: str, timeout: float = 60.0) -> str | None:
    """Return None if Playwright is not installed — the caller logs a warning and skips the source."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(user_agent=UA)
            page.goto(url, wait_until="networkidle", timeout=timeout * 1000)
            return page.content()
        finally:
            browser.close()


# ---------------------------------------------------------------- HTML -> text


class _TextExtractor(HTMLParser):
    SKIP: ClassVar[set[str]] = {"script", "style", "noscript", "nav", "footer", "header", "svg", "template"}

    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


# Lines that are only dynamic page tokens — not policy — dropped before hashing:
# session ids/JS flags; dates standing alone (the newsroom changes one per post); counters/punctuation standing alone.
# Measured on 18 real sources 2026-09-21: the TikTok newsroom raised an alarm only because "September 15, 2026" -> "18".
# A line with accompanying text ("Last updated: ...") is still kept — that is a real signal on a policy page.
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_NOISE_LINE = re.compile(
    r"^(?:-?\d{10,}|true|false|null|undefined"
    rf"|{_MONTH}\.? \d{{1,2}},? \d{{4}}"  # September 15, 2026
    rf"|\d{{1,2}} {_MONTH}\.? \d{{4}}"  # 15 Sep 2026
    r"|\d{4}-\d{2}-\d{2}"  # 2026-09-18
    r"|\d{1,2} tháng \d{1,2},? \d{4}"  # 18 tháng 9, 2026 (a Vietnamese date: 18 September 2026)
    r"|[\d.,\s]+)$",  # "116 123", ".", ","
    re.IGNORECASE,
)


# Only short lines are considered (title, category, teaser). Measured 2026-09-21: a newsroom article body runs ~5000
# characters, and the Hispanic Heritage Month post still contains "family"/"childhood" -> for a real policy post the title says so.
_KEYWORD_MAX_LINE = 200


def _matches_keywords(text: str, keywords: list[str] | None) -> bool:
    """Whole-word match (child != childhood), case-insensitive, on lines of <= 200 characters."""
    if not keywords:
        return True
    # allow plurals (guideline -> guidelines, strike -> strikes); disallow compounds (childhood)
    pat = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(k.lower()) for k in keywords) + r")(?:e?s)?(?!\w)")
    return any(pat.search(ln.lower()) for ln in text.splitlines() if len(ln) <= _KEYWORD_MAX_LINE)


def _refilter(text: str) -> str:
    """Reapply _NOISE_LINE to text that was already filtered (an old snapshot) — idempotent."""
    return "\n".join(ln for ln in text.splitlines() if ln and not _NOISE_LINE.match(ln)).strip()


def html_to_text(html: str) -> str:
    p = _TextExtractor()
    p.feed(html)
    return _refilter("\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in p.parts))


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def diff_summary(old: str, new: str, max_lines: int = 40) -> str:
    d = list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=1))
    body = [ln for ln in d[2:] if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))]
    head = body[:max_lines]
    more = f"\n… and {len(body) - max_lines} more lines" if len(body) > max_lines else ""
    return "\n".join(head) + more


# ---------------------------------------------------------------- RSS


@dataclass(frozen=True)
class FeedEntry:
    id: str
    title: str
    link: str
    published: str


def parse_feed(xml_text: str) -> list[FeedEntry]:
    """Atom or RSS 2.0, no feedparser needed. Order as in the feed (newest first)."""
    root = ET.fromstring(xml_text)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out: list[FeedEntry] = []
    for e in root.findall(".//a:entry", ns):
        link_el = e.find("a:link", ns)
        link = link_el.get("href", "") if link_el is not None else ""
        out.append(FeedEntry(
            id=(e.findtext("a:id", default="", namespaces=ns) or link),
            title=e.findtext("a:title", default="", namespaces=ns) or "",
            link=link,
            published=e.findtext("a:updated", default="", namespaces=ns)
            or e.findtext("a:published", default="", namespaces=ns) or "",
        ))
    for it in root.findall(".//item"):
        link = it.findtext("link", default="") or ""
        out.append(FeedEntry(
            id=it.findtext("guid", default="") or link,
            title=it.findtext("title", default="") or "",
            link=link,
            published=it.findtext("pubDate", default="") or "",
        ))
    return out


# ---------------------------------------------------------------- state + alerts


class WatcherStore:
    def __init__(self, base: Path = STATE_DIR):
        self.dir = base
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / "state.json"
        self.alerts_path = self.dir / "alerts.jsonl"
        self.snap_dir = self.dir / "snapshots"
        self.snap_dir.mkdir(exist_ok=True)
        self.state: dict = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {}

    def save(self) -> None:
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    def snapshot(self, name: str) -> Path:
        return self.snap_dir / f"{name}.txt"

    def open_alert(self, source: str, kind: str, summary: str, url: str) -> dict:
        rec = {
            "id": str(uuid.uuid4()),
            "source_id": source,
            "kind": kind,
            "url": url,
            "detected_at": datetime.now(UTC).isoformat(),
            "diff_summary": summary,
            "reviewed_by": None,
            "reviewed_at": None,
            "decision": None,  # filled in by a human: "no_change" | "ruleset_v<N>" | ...
        }
        with self.alerts_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log.warning("ALERT %s (%s): %s", source, kind, summary.splitlines()[0] if summary else "")
        return rec

    def alerts(self) -> list[dict]:
        if not self.alerts_path.exists():
            return []
        return [json.loads(ln) for ln in self.alerts_path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def pending(self) -> list[dict]:
        return [r for r in self.alerts() if r.get("decision") is None]

    def review(self, alert_id: str, *, by: str, decision: str) -> dict:
        """A human records a decision on an alert (rule 6: the machine only records, it does not edit config/rules/).
        `alert_id` also accepts a unique prefix. The whole file is rewritten to keep the order and the other lines."""
        if not by.strip() or not decision.strip():
            raise WatcherError("--by and --decision must not be empty")
        recs = self.alerts()
        hits = [r for r in recs if r["id"] == alert_id] or [r for r in recs if r["id"].startswith(alert_id)]
        if not hits:
            raise WatcherError(f"alert {alert_id!r} not found in {self.alerts_path}")
        if len(hits) > 1:
            raise WatcherError(f"{alert_id!r} matches {len(hits)} alerts — use a longer id")
        rec = hits[0]
        if rec.get("decision") is not None:
            log.warning("alert %s already has decision %r by %s — overwriting", rec["id"], rec["decision"], rec["reviewed_by"])
        rec.update(reviewed_by=by.strip(), reviewed_at=datetime.now(UTC).isoformat(), decision=decision.strip())
        tmp = self.alerts_path.with_suffix(".jsonl.tmp")
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
        tmp.replace(self.alerts_path)
        return rec


# ---------------------------------------------------------------- check each source


Kind = Literal["rss", "html", "headless"]


def check_rss(src: PolicySource, xml_text: str, store: WatcherStore, baseline: bool) -> int:
    name, url = src.name, src.url
    entries = parse_feed(xml_text)
    if not entries:
        raise ConfigError(f"{name}: the feed has no entries — did the URL change?")
    st = store.state.setdefault(name, {"kind": "rss"})
    seen = set(st.get("seen_ids", []))
    new = [e for e in entries if e.id not in seen]
    st["seen_ids"] = [e.id for e in entries][:200]
    st["last_seen_at"] = datetime.now(UTC).isoformat()
    st["url"] = url
    if baseline or not seen:
        return 0
    n = 0
    for e in new:
        if not _matches_keywords(e.title, src.keywords):
            log.info("%s: skipping an entry that does not match keywords: %s", name, e.title)
            continue
        store.open_alert(name, "rss", f"{e.title}\n{e.link}\n{e.published}", e.link)
        n += 1
    return n


def check_html(src: PolicySource, html: str, store: WatcherStore, baseline: bool, kind: Kind = "html") -> int:
    name, url = src.name, src.url
    text = html_to_text(html)
    if len(text) < 200:
        raise ConfigError(f"{name}: the page has only {len(text)} characters after filtering — an empty SPA or blocked?")
    h = content_hash(text)
    st = store.state.setdefault(name, {"kind": kind})
    old_hash = st.get("last_hash")
    snap = store.snapshot(name)
    st.update({"url": url, "last_hash": h, "last_seen_at": datetime.now(UTC).isoformat(),
               "needs_headless": kind == "headless"})
    if baseline or old_hash is None:
        snap.write_text(text, encoding="utf-8")
        return 0
    if h == old_hash:
        return 0
    # Re-filter the old snapshot with the CURRENT noise rules: changing _NOISE_LINE must not turn 14 pages
    # into 14 "-." alerts (this happened on 2026-09-21). Only compare the content that remains after filtering.
    old_text = _refilter(snap.read_text(encoding="utf-8")) if snap.exists() else ""
    snap.write_text(text, encoding="utf-8")
    if old_text == text:
        log.info("%s: differs only in noise lines (new filter rules) — not opening an alert", name)
        return 0
    summary = diff_summary(old_text, text)
    if not _matches_keywords(summary, src.keywords):
        log.info("%s: the page changed but no line matches keywords — not opening an alert", name)
        return 0
    store.open_alert(name, kind, summary, url)
    return 1


# ---------------------------------------------------------------- run


def run(
    cfg: PolicySourcesConfig,
    store: WatcherStore,
    *,
    baseline: bool = False,
    only: str | None = None,
    fetch: Fetcher = http_fetch,
    fetch_headless: Callable[[str], str | None] = headless_fetch,
) -> dict:
    """Return {'alerts': n, 'checked': n, 'skipped': [...], 'errors': {...}}."""
    alerts = checked = 0
    skipped: list[str] = []
    errors: dict[str, str] = {}

    def want(name: str) -> bool:
        return only is None or only == name

    for src in cfg.rss:
        if not want(src.name):
            continue
        try:
            alerts += check_rss(src, fetch(src.url), store, baseline)
            checked += 1
        except Exception as e:  # noqa: BLE001 — one broken source must not take down the whole run
            errors[src.name] = str(e)[:300]
            log.error("%s: %s", src.name, e)

    pages = list(cfg.html_diff) + [
        PolicySource(name=f"yt_policy_{pid}", url=f"{cfg.policy_pages.base}{pid}", priority="high")
        for pid in cfg.policy_pages.ids
    ]
    for src in pages:
        if not want(src.name):
            continue
        try:
            alerts += check_html(src, fetch(src.url), store, baseline)
            checked += 1
        except Exception as e:  # noqa: BLE001
            errors[src.name] = str(e)[:300]
            log.error("%s: %s", src.name, e)

    for src in cfg.headless_diff:
        if not want(src.name):
            continue
        try:
            html = fetch_headless(src.url)
        except Exception as e:  # noqa: BLE001
            errors[src.name] = str(e)[:300]
            log.error("%s: %s", src.name, e)
            continue
        if html is None:
            skipped.append(src.name)
            log.warning("%s: needs Playwright (pip install playwright && playwright install chromium) — SKIPPED, not checked", src.name)
            continue
        try:
            alerts += check_html(src, html, store, baseline, kind="headless")
            checked += 1
        except Exception as e:  # noqa: BLE001
            errors[src.name] = str(e)[:300]
            log.error("%s: %s", src.name, e)

    store.state["_last_run"] = {
        "at": datetime.now(UTC).isoformat(), "baseline": baseline, "checked": checked,
        "alerts": alerts, "skipped": skipped, "errors": errors,
    }
    store.save()
    return {"alerts": alerts, "checked": checked, "skipped": skipped, "errors": errors}


def _main_review(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="watcher review", description="Record a human decision on an alert")
    ap.add_argument("alert_id", help="id (or a unique prefix) in out/policy/alerts.jsonl")
    ap.add_argument("--by", required=True, help="name of the reviewer")
    ap.add_argument("--decision", required=True, help='no_change | ruleset_v<N> | ... (free-form, short)')
    args = ap.parse_args(argv)
    try:
        rec = WatcherStore(STATE_DIR).review(args.alert_id, by=args.by, decision=args.decision)
    except WatcherError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    print("-> run `python -m storyforge.core.db import-jsonl` (or wait for the morning report) to update policy_alerts.")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if argv[:1] == ["review"]:
        return _main_review(argv[1:])
    ap = argparse.ArgumentParser(
        description="Watch platform policies: detect changes and open pending-review items. "
                    "`review <alert_id> --by <name> --decision <decision>` closes an alert.",
    )
    ap.add_argument("--baseline", action="store_true", help="only record the current state, do not open alerts")
    ap.add_argument("--only", default=None, help="check only one source, by name")
    args = ap.parse_args(argv)
    cfg = load_policy_sources()
    res = run(cfg, WatcherStore(STATE_DIR), baseline=args.baseline, only=args.only)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if res["alerts"]:
        print(f"-> {res['alerts']} items awaiting review in {STATE_DIR / 'alerts.jsonl'}. A human reads, decides, and only then edits config/rules/.")
    return 1 if res["errors"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

"""Watcher: a new RSS entry -> an alert; a changed HTML page -> an alert with a diff; the first run only records a baseline; config/ is never touched."""

import json
from pathlib import Path

import pytest

from storyforge.comply import watcher
from storyforge.core.config import (
    CONFIG_DIR,
    ConfigError,
    PolicySource,
    load_policy_sources,
)

ROOT = Path(__file__).resolve().parents[1]

ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>e2</id><title>Second</title><link href="https://x/2"/><updated>2026-09-02</updated></entry>
<entry><id>e1</id><title>First</title><link href="https://x/1"/><updated>2026-09-01</updated></entry>
</feed>"""
RSS2 = """<rss><channel><item><guid>g1</guid><title>Hello</title><link>https://y/1</link></item></channel></rss>"""


def page(body: str) -> str:
    filler = "<p>" + ("policy content " * 30) + "</p>"
    return f"<html><head><style>x{{}}</style></head><body><nav>menu menu</nav>{filler}<p>{body}</p><footer>footer text</footer></body></html>"


def test_parse_feed_atom_and_rss():
    a = watcher.parse_feed(ATOM)
    assert [e.id for e in a] == ["e2", "e1"] and a[0].link == "https://x/2"
    r = watcher.parse_feed(RSS2)
    assert r[0].id == "g1" and r[0].title == "Hello"


def test_html_to_text_strips_nav_footer_style():
    t = watcher.html_to_text(page("clause A"))
    assert "menu" not in t and "footer text" not in t and "x{}" not in t and "clause A" in t


def _cfg_small():
    cfg = load_policy_sources()
    return cfg.model_copy(update={
        "rss": [cfg.rss[0]], "html_diff": [cfg.html_diff[0]],
        "policy_pages": cfg.policy_pages.model_copy(update={"ids": {2801999: "child safety"}}),
        "headless_diff": cfg.headless_diff[:1],
    })


def test_first_run_is_baseline_then_changes_open_alerts(tmp_path):
    cfg = _cfg_small()
    store = watcher.WatcherStore(tmp_path)
    content = {"feed": ATOM, "html": page("clause A")}

    def fetch(url):
        return content["feed"] if url.endswith(".xml") else content["html"]

    r1 = watcher.run(cfg, store, fetch=fetch, fetch_headless=lambda u: None)
    assert r1["alerts"] == 0 and r1["checked"] == 3 and r1["skipped"] == [cfg.headless_diff[0].name]
    assert not store.alerts_path.exists()

    # unchanged -> no alert
    r2 = watcher.run(cfg, store, fetch=fetch, fetch_headless=lambda u: None)
    assert r2["alerts"] == 0

    # RSS has a new entry + the HTML page changes -> 2 alerts, and the diff names the changed line
    content["feed"] = ATOM.replace("<entry><id>e2", '<entry><id>e3</id><title>Third</title><link href="https://x/3"/><updated>2026-09-03</updated></entry><entry><id>e2')
    content["html"] = page("clause B")
    r3 = watcher.run(cfg, store, fetch=fetch, fetch_headless=lambda u: None)
    assert r3["alerts"] == 3  # 1 rss + 2 html pages (html_diff[0] and yt_policy_2801999 use the same fake fetch)
    lines = [ln for ln in store.alerts_path.read_text(encoding="utf-8").splitlines() if ln]
    assert len(lines) == 3
    recs = [json.loads(ln) for ln in lines]
    rss = next(r for r in recs if r["kind"] == "rss")
    assert "Third" in rss["diff_summary"] and rss["decision"] is None and rss["reviewed_by"] is None
    html = next(r for r in recs if r["kind"] == "html")
    assert "-clause A" in html["diff_summary"] and "+clause B" in html["diff_summary"]


def test_headless_used_when_available(tmp_path):
    cfg = _cfg_small()
    store = watcher.WatcherStore(tmp_path)
    watcher.run(cfg, store, fetch=lambda u: ATOM if u.endswith(".xml") else page("x"),
                fetch_headless=lambda u: page("tiktok v1"))
    r = watcher.run(cfg, store, fetch=lambda u: ATOM if u.endswith(".xml") else page("x"),
                    fetch_headless=lambda u: page("tiktok v2"))
    assert r["alerts"] == 1 and r["skipped"] == []
    assert store.state[cfg.headless_diff[0].name]["needs_headless"] is True


def test_one_broken_source_does_not_stop_the_run(tmp_path):
    cfg = _cfg_small()
    store = watcher.WatcherStore(tmp_path)

    def fetch(url):
        if url.endswith(".xml"):
            raise RuntimeError("fake network failure")
        return page("ok")

    r = watcher.run(cfg, store, fetch=fetch, fetch_headless=lambda u: None)
    assert cfg.rss[0].name in r["errors"] and r["checked"] == 2


def test_empty_page_is_an_error_not_a_change(tmp_path):
    store = watcher.WatcherStore(tmp_path)
    with pytest.raises(ConfigError, match="SPA"):
        watcher.check_html(PolicySource(name="x", url="https://x"), "<html><body></body></html>", store, baseline=False)


def test_on_change_must_be_open_review(tmp_path):
    bad = tmp_path / "ps.yaml"
    bad.write_text((CONFIG_DIR / "policy_sources.yaml").read_text(encoding="utf-8").replace("open_review", "auto_apply"), encoding="utf-8")
    with pytest.raises(ConfigError, match="on_change"):
        load_policy_sources(bad)


def test_watcher_never_touches_config_rules(tmp_path):
    before = {p: p.stat().st_mtime_ns for p in (CONFIG_DIR / "rules").glob("*")}
    watcher.run(_cfg_small(), watcher.WatcherStore(tmp_path),
                fetch=lambda u: ATOM if u.endswith(".xml") else page("x"), fetch_headless=lambda u: None)
    assert {p: p.stat().st_mtime_ns for p in (CONFIG_DIR / "rules").glob("*")} == before


# ---------------------------------------------------------------- review


def _store_with_alerts(tmp_path, n=2):
    store = watcher.WatcherStore(tmp_path)
    return store, [store.open_alert(f"src{i}", "html", f"diff {i}", f"https://x/{i}") for i in range(n)]


def test_review_writes_decision_into_alerts_jsonl(tmp_path):
    store, (a, b) = _store_with_alerts(tmp_path)
    rec = store.review(a["id"], by="Alice", decision="no_change")
    assert rec["reviewed_by"] == "Alice" and rec["decision"] == "no_change" and rec["reviewed_at"]
    recs = store.alerts()
    assert [r["id"] for r in recs] == [a["id"], b["id"]]  # order kept, no line lost
    assert recs[0]["decision"] == "no_change" and recs[1]["decision"] is None
    assert store.pending() == [recs[1]]


def test_review_accepts_unique_id_prefix_and_rejects_unknown(tmp_path):
    store, (a, b) = _store_with_alerts(tmp_path)
    store.review(a["id"][:8], by="x", decision="ruleset_v2")
    assert store.alerts()[0]["decision"] == "ruleset_v2"
    with pytest.raises(watcher.WatcherError, match="not found"):
        store.review("zzzz", by="x", decision="no_change")
    with pytest.raises(watcher.WatcherError, match="empty"):
        store.review(b["id"], by="", decision="no_change")


def test_review_cli(tmp_path, monkeypatch):
    _, (a, _) = _store_with_alerts(tmp_path)
    monkeypatch.setattr(watcher, "STATE_DIR", tmp_path)
    assert watcher.main(["review", a["id"], "--by", "Alice", "--decision", "no_change"]) == 0
    assert watcher.WatcherStore(tmp_path).pending()[0]["id"] != a["id"]
    assert watcher.main(["review", "nope", "--by", "Alice", "--decision", "no_change"]) == 2


# ---------------------------------------------------------------- noise (B8, measured on 18 real sources 2026-09-21)


def test_noise_lines_dropped_before_hash():
    """Lines that are only a date, a counter or a full stop — they change with every new post and are not policy."""
    lines = ["Community", "September 15, 2026", "2026-09-18", "18 tháng 9, 2026", "116 123", ".", ",",
             "Last updated: September 15, 2026", "Real clause"]
    t = watcher.html_to_text("<html><body>" + "".join(f"<p>{ln}</p>" for ln in lines) + "</body></html>")
    # a line with accompanying text ("Last updated: ...") = a real signal, keep it
    assert t.splitlines() == ["Community", "Last updated: September 15, 2026", "Real clause"]


def test_rss_keywords_filter_only_policy_entries(tmp_path):
    src = _cfg_small().rss[0].model_copy(update={"keywords": ["policy", "kids", "guideline"]})
    store = watcher.WatcherStore(tmp_path)
    watcher.check_rss(src, ATOM, store, baseline=True)
    feed = ATOM.replace("<entry><id>e2", '<entry><id>e4</id><title>Foundry Class of 2026</title><link href="https://x/4"/><updated>2026-09-04</updated></entry>'
                        '<entry><id>e3</id><title>New KIDS policy update</title><link href="https://x/3"/><updated>2026-09-03</updated></entry><entry><id>e2')
    assert watcher.check_rss(src, feed, store, baseline=False) == 1
    recs = store.alerts()
    assert len(recs) == 1 and "KIDS" in recs[0]["diff_summary"]
    assert set(store.state[src.name]["seen_ids"]) >= {"e3", "e4"}  # a filtered entry is still marked as seen
    assert watcher.check_rss(src, feed, store, baseline=False) == 0


def test_html_keywords_filter_only_policy_changes(tmp_path):
    src = _cfg_small().html_diff[0].model_copy(update={"keywords": ["policy", "minors"]})
    store = watcher.WatcherStore(tmp_path)
    watcher.check_html(src, page("Hispanic Heritage Month"), store, baseline=True)
    # an unrelated new post -> no alert, but the snapshot/hash still advance
    assert watcher.check_html(src, page("Creator spotlight week"), store, baseline=False) == 0
    assert store.alerts() == [] and "spotlight" in store.snapshot(src.name).read_text(encoding="utf-8")
    assert watcher.check_html(src, page("Updated policy for minors"), store, baseline=False) == 1
    assert "+Updated policy for minors" in store.alerts()[0]["diff_summary"]


def test_sources_without_keywords_alert_on_any_change(tmp_path):
    src = _cfg_small().html_diff[0]
    assert src.keywords is None
    store = watcher.WatcherStore(tmp_path)
    watcher.check_html(src, page("A"), store, baseline=True)
    assert watcher.check_html(src, page("B"), store, baseline=False) == 1


def test_keywords_whole_word_and_short_lines_only():
    kw = ["child", "family", "policy"]
    assert not watcher._matches_keywords("Happy childhood memories", kw)  # childhood ≠ child
    assert watcher._matches_keywords("New child safety policy", kw)
    long_body = "x " * 150 + "families and family stories"  # > 200 characters = an article body
    assert not watcher._matches_keywords(long_body, kw)
    assert watcher._matches_keywords("Community\n" + long_body + "\nUpdated family policy", kw)
    assert watcher._matches_keywords("Strengthening our Community Guidelines", ["guideline"])  # plural
    assert watcher._matches_keywords("Two strikes and you're out", ["strike"])


def test_new_noise_rule_does_not_alert_on_old_snapshot(tmp_path):
    """An old snapshot still has noise lines (filtered by the old rule) -> a different hash but unchanged real content -> no alert."""
    src = _cfg_small().html_diff[0]
    store = watcher.WatcherStore(tmp_path)
    watcher.check_html(src, page("clause A"), store, baseline=True)
    old = store.snapshot(src.name).read_text(encoding="utf-8")
    store.snapshot(src.name).write_text(old + "\nSeptember 15, 2026\n.\n59", encoding="utf-8")
    store.state[src.name]["last_hash"] = "hash-of-old-ruleset"
    assert watcher.check_html(src, page("clause A"), store, baseline=False) == 0
    assert store.alerts() == []
    assert watcher.check_html(src, page("clause B"), store, baseline=False) == 1  # a real change is still caught

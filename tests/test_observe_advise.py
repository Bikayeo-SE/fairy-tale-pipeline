"""DB + G3 + reporting + rules + report. The DB part is skipped if Postgres is not running (docker compose up -d db)."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from storyforge.advise import report, rules
from storyforge.comply.ruleset import load_ruleset
from storyforge.core import db as dbmod
from storyforge.observe import enforcement, yt_reporting
from storyforge.publish import youtube

ROOT = Path(__file__).resolve().parents[1]
RS = load_ruleset()
NOW = datetime.now(UTC)

needs_db = pytest.mark.skipif(not dbmod.available(), reason="needs Postgres (docker compose up -d db)")


# ---------------------------------------------------------------- pure


def _ps(i, **kw):
    base = {"id": str(uuid.uuid4()), "story_id": f"s{i}", "lang": "vi", "spot_color": "#2E5FA3",
            "published_at": NOW - timedelta(days=i), "views": 1000, "impressions": 5000, "ctr": 0.05,
            "avg_view_pct": 50, "duration_s": 100}
    base.update(kw)
    return rules.PubStats(**base)


def test_rule_low_ctr_and_retention_and_breakout():
    pubs = [_ps(i) for i in range(5)] + [_ps(9, ctr=0.01, avg_view_pct=20, views=4000)]
    assert [f.rule_key for f in rules.rule_low_ctr(pubs)] == ["low_ctr"]
    assert [f.rule_key for f in rules.rule_low_retention(pubs)] == ["low_retention"]
    assert [f.publication_id for f in rules.rule_breakout(pubs)] == [pubs[-1].id]
    assert rules.rule_low_ctr([_ps(0, impressions=10)]) == []  # too few impressions → no conclusion


def test_rule_spot_color_streak_and_duration():
    same = [_ps(i) for i in range(RS.variation_checks.same_spot_color_max_streak)]
    assert rules.rule_spot_color_streak(same, RS)[0].severity == "high"
    mixed = [_ps(0, spot_color="#A6462E")] + same
    assert rules.rule_spot_color_streak(mixed, RS) == []
    assert rules.rule_duration_uniformity([_ps(i, duration_s=100 + i) for i in range(6)], RS)[0].rule_key == "duration_uniform"
    assert rules.rule_duration_uniformity([_ps(i, duration_s=60 + 15 * i) for i in range(6)], RS) == []


def test_rule_stale():
    assert rules.rule_stale_channel(None, NOW)[0].rule_key == "stale"
    assert rules.rule_stale_channel(NOW - timedelta(days=5), NOW)
    assert rules.rule_stale_channel(NOW - timedelta(days=1), NOW) == []


def test_scene_row_goes_through_model_for_old_and_dialogue_scripts():
    """C1: the scenes columns come from the model — a scene with `lines` still has text_vi/text_en, char_refs is a list[str]."""
    from storyforge.ingest.script_parser import load_script

    old = load_script(ROOT / "examples" / "little-red-riding-hood.json")
    row = dbmod.scene_row(old.story_id, old.scenes[0])
    assert row[:2] == (old.story_id, 1) and row[2] == old.scenes[0].vi and row[3] == old.scenes[0].en
    assert row[4] == old.scenes[0].image_prompt and row[5] == old.scenes[0].char_ids
    assert all(isinstance(c, str) for c in row[5])

    dlg = load_script(ROOT / "tests" / "fixtures" / "lines-script.json")
    s2 = dlg.scenes[1]
    row = dbmod.scene_row(dlg.story_id, s2)
    assert row[2].startswith("[narrator] ") and "[wolf] Cháu đi đâu đấy?" in row[2]
    assert "[little-red] To visit grandma." in row[3]
    assert row[4] == "p" and row[5] == ["little-red", "wolf"]


def test_classify_youtube_signals():
    ok = {"status": {"uploadStatus": "processed", "privacyStatus": "public"}, "contentDetails": {}}
    assert enforcement.classify_youtube(ok, True).alert is None
    assert "rejectionReason" in enforcement.classify_youtube({"status": {"rejectionReason": "inappropriate"}}, False).alert
    assert "ytAgeRestricted" in enforcement.classify_youtube({"status": {}, "contentDetails": {"contentRating": {"ytRating": "ytAgeRestricted"}}}, False).alert
    assert "region" in enforcement.classify_youtube({"status": {}, "contentDetails": {"regionRestriction": {"blocked": ["VN"]}}}, False).alert
    assert "private" in enforcement.classify_youtube({"status": {"privacyStatus": "private"}}, True).alert
    # failureReason: technical, no alert
    assert enforcement.classify_youtube({"status": {"uploadStatus": "failed", "failureReason": "codec"}}, False).alert is None
    assert enforcement.classify_tiktok({"status": "spam_risk_text"}).alert
    assert enforcement.classify_tiktok({"status": "PUBLISH_COMPLETE"}).alert is None


def test_parse_report_aggregates_and_weights():
    csv_text = (
        "date,channel_id,video_id,country_code,views,watch_time_minutes,average_view_duration_percentage,likes,subscribers_gained\n"
        "20260915,c,v1,VN,100,50,40,3,1\n"
        "20260915,c,v1,US,300,200,60,1,0\n"
        "20260915,c,v2,VN,10,5,20,0,0\n"
    )
    rows = {r.video_id: r for r in yt_reporting.parse_report(csv_text)}
    assert rows["v1"].values["views"] == 400 and rows["v1"].values["likes"] == 4
    assert rows["v1"].values["avg_view_pct"] == pytest.approx((40 * 100 + 60 * 300) / 400)
    assert rows["v2"].date == "20260915"


def test_report_render_orders_urgent_first():
    d = report.ReportData(
        day=NOW.date(), totals=[("youtube", "vi", 1234, 500, 3)], top=[("s1", "vi", 900)], bottom=[],
        findings=[("low", "stale", "x", None), ("critical", "enforcement", "video rejected", "s2")],
        policy_alerts_pending=1, human_queue=["s3"], pending_private=2,
    )
    text = report.render(d)
    assert text.index("URGENT") < text.index("Yesterday") < text.index("Should do") < text.index("Waiting for you")
    assert "🚨" in text and "1 policy changes" in text and "publish_one --check" in text


# ---------------------------------------------------------------- DB integration


@pytest.fixture
def clean_db():
    with dbmod.connect() as c:
        for t in ("findings", "enforcement", "metrics_daily", "renders", "scenes", "publications", "stories"):
            c.execute(f"DELETE FROM {t}")
    yield
    with dbmod.connect() as c:
        for t in ("findings", "enforcement", "metrics_daily", "renders", "scenes", "publications", "stories"):
            c.execute(f"DELETE FROM {t}")


def _insert_pub(c, story, lang, vid, status="public", color="#2E5FA3", days_ago=1, platform="youtube"):
    pid = str(uuid.uuid4())
    c.execute("INSERT INTO stories (id, slug, title_vi, title_en, style_key, spot_color, target_age_tier) VALUES (%s,%s,%s,%s,'s',%s,'younger') ON CONFLICT (id) DO NOTHING",
              (story, story, story, story, color))
    c.execute("""INSERT INTO publications (id, render_path, story_id, lang, platform, platform_video_id, published_at, hashtags,
                 made_for_kids, is_aigc, contains_synthetic_media, status, status_at)
                 VALUES (%s,%s,%s,%s,%s,%s,%s,'{}',true,false,true,%s,now())""",
              (pid, f"/r/{story}-{lang}.mp4", story, lang, platform, vid, NOW - timedelta(days=days_ago), status))
    return pid


@needs_db
def test_migrate_is_idempotent_and_sync_imports(tmp_path, clean_db):
    assert dbmod.migrate() == []  # already applied
    base = tmp_path / "out"
    (base / "screenings").mkdir(parents=True)
    rec = {"id": str(uuid.uuid4()), "story_id": "s", "lang": "vi", "gate": "G0", "ruleset_version": "v1",
           "model_version": {"rubric": "x"}, "verdict": "pass", "scores": {}, "blocked_by": [], "attempt": 0,
           "text_snapshot": {"1": "a"}, "created_at": NOW.isoformat()}
    (base / "screenings" / "screenings.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    # C1: script.gated.json is a model_dump() — a script with dialogue must load (char_refs TEXT[], text_vi not empty)
    from storyforge.ingest.script_parser import load_script

    dlg = load_script(ROOT / "tests" / "fixtures" / "lines-script.json")
    (base / "work" / dlg.story_id).mkdir(parents=True)
    (base / "work" / dlg.story_id / "script.gated.json").write_text(
        json.dumps(dlg.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    counts = dbmod.sync_from_jsonl(base)
    assert counts["screenings"] == 1 and counts["stories"] == 1
    assert dbmod.sync_from_jsonl(base)["screenings"] == 1  # idempotent
    with dbmod.connect() as c:
        assert c.fetchone("SELECT COUNT(*) FROM screenings WHERE id = %s", (rec["id"],))[0] == 1
        c.execute("DELETE FROM screenings WHERE id = %s", (rec["id"],))
        rows = c.fetchall("SELECT idx, text_vi, text_en, char_refs FROM scenes WHERE story_id = %s ORDER BY idx", (dlg.story_id,))
        assert [r[0] for r in rows] == [1, 2, 3]
        assert rows[1][1] == dlg.scenes[1].text("vi") and "[wolf]" in rows[1][1]
        assert rows[1][2] == dlg.scenes[1].text("en")
        assert list(rows[1][3]) == ["little-red", "wolf"]


@needs_db
def test_enforcement_opens_one_critical_finding_per_video(clean_db):
    with dbmod.connect() as c:
        _insert_pub(c, "ok", "vi", "vid_ok")
        _insert_pub(c, "bad", "vi", "vid_bad")
    client = youtube.FakeYouTube(status_for={
        "vid_ok": {"status": {"uploadStatus": "processed", "privacyStatus": "public"}, "contentDetails": {}},
        "vid_bad": {"status": {"uploadStatus": "processed", "rejectionReason": "inappropriate"}, "contentDetails": {}},
    })
    r1 = enforcement.run({"vi": client}, {})
    r2 = enforcement.run({"vi": client}, {})
    assert (r1["checked"], r1["alerts"]) == (2, 1) and r2["alerts"] == 0  # the finding is not duplicated
    with dbmod.connect() as c:
        assert c.fetchone("SELECT COUNT(*) FROM enforcement")[0] == 4
        sev, = c.fetchone("SELECT severity FROM findings WHERE rule_key = 'enforcement' AND resolved_at IS NULL")
        assert sev == "critical"


@needs_db
def test_reporting_upsert_then_rules_then_report(clean_db):
    with dbmod.connect() as c:
        pids = [_insert_pub(c, f"s{i}", "vi", f"v{i}", days_ago=i + 1) for i in range(6)]
        rows = [yt_reporting.DailyRow(f"v{i}", (NOW - timedelta(days=1)).strftime("%Y%m%d"),
                                      {"views": 1000, "impressions": 5000, "ctr": 0.05, "avg_view_pct": 50}) for i in range(6)]
        rows[5] = yt_reporting.DailyRow("v5", rows[5].date, {"views": 900, "impressions": 5000, "ctr": 0.01, "avg_view_pct": 50})
        assert yt_reporting.upsert_metrics(c, rows, "test") == 6
        assert yt_reporting.upsert_metrics(c, rows, "test2") == 6  # upsert, no duplication
        assert c.fetchone("SELECT COUNT(*) FROM metrics_daily")[0] == 6

    res = rules.run(RS, NOW)
    with dbmod.connect() as c:
        open_ = {rk for (rk,) in c.fetchall("SELECT rule_key FROM findings WHERE resolved_at IS NULL")}
    assert "low_ctr" in open_ and "spot_color_streak" in open_ and "stale" not in open_
    assert res["opened"] >= 2

    # the rule no longer holds → the finding is closed
    with dbmod.connect() as c:
        c.execute("UPDATE stories SET spot_color = '#A6462E' WHERE id = 's0'")
    rules.run(RS, NOW)
    with dbmod.connect() as c:
        assert c.fetchone("SELECT COUNT(*) FROM findings WHERE rule_key = 'spot_color_streak' AND resolved_at IS NULL")[0] == 0
        data = report.gather(c, (NOW - timedelta(days=1)).date())
    text = report.render(data)
    assert "youtube/vi: 5900 views" in text and "[low_ctr]" in text and "s5" in text
    _ = pids


@needs_db
def test_reviewed_alert_leaves_morning_report_count(tmp_path):
    """B4: once reviewed → sync updates the decision → the report no longer counts it."""
    from storyforge.comply import watcher

    base = tmp_path / "out"
    store = watcher.WatcherStore(base / "policy")
    a = store.open_alert("src", "html", "diff", "https://x")
    try:
        assert dbmod.sync_from_jsonl(base)["policy_alerts"] == 1
        with dbmod.connect() as c:
            assert c.fetchone("SELECT decision FROM policy_alerts WHERE id = %s", (a["id"],))[0] is None
            before = report.gather(c, NOW.date()).policy_alerts_pending
        store.review(a["id"], by="reviewer", decision="no_change")
        dbmod.sync_from_jsonl(base)
        with dbmod.connect() as c:
            row = c.fetchone("SELECT reviewed_by, decision FROM policy_alerts WHERE id = %s", (a["id"],))
            assert tuple(row) == ("reviewer", "no_change")
            assert report.gather(c, NOW.date()).policy_alerts_pending == before - 1
    finally:
        with dbmod.connect() as c:
            c.execute("DELETE FROM policy_alerts WHERE id = %s", (a["id"],))


@needs_db
def test_manual_tiktok_publication_is_polled_and_checked(tmp_path, clean_db):
    """B5: a hand-posted TikTok video → sync → tiktok_poll snapshots the metrics via extra.post_ids; G3 checks with video.query."""
    from storyforge.observe import tiktok_poll
    from storyforge.publish import publications as pubs
    from storyforge.publish import tiktok

    base = tmp_path / "out"
    store = pubs.PublicationStore(base / "publications.jsonl")
    p = pubs.add_manual(store, platform="tiktok", lang="vi", video_id="7000000000000000123", story_id="manual-1")
    with dbmod.connect() as c:
        c.execute("INSERT INTO stories (id, slug, title_vi, title_en, style_key, spot_color, target_age_tier) VALUES (%s,%s,%s,%s,'s','#2E5FA3','younger') ON CONFLICT (id) DO NOTHING",
                  ("manual-1", "manual-1", "m", "m"))
    dbmod.sync_from_jsonl(base)
    client = tiktok.FakeTikTok()
    assert tiktok_poll.run({"vi": client})["videos"] == 1
    with dbmod.connect() as c:
        assert c.fetchone("SELECT view_count FROM tiktok_snap WHERE publication_id = %s", (p.id,))[0] == 120
    r = enforcement.run({}, {"vi": client})
    assert (r["checked"], r["alerts"], r["errors"]) == (1, 0, 0)
    assert ("query", ("7000000000000000123",)) in client.calls  # fetch_status is not called because there is no publish_id

    class Gone(tiktok.FakeTikTok):
        def query_videos(self, video_ids):
            return []

    r = enforcement.run({}, {"vi": Gone()})
    assert r["alerts"] == 1
    with dbmod.connect() as c:
        c.execute("DELETE FROM tiktok_snap WHERE publication_id = %s", (p.id,))


@needs_db
def test_shared_rate_limiter_spaces_requests_across_processes():
    """B7: two limiters (two workers) with the same key → the minimum spacing is measured on the DB clock, nobody exceeds it."""
    import time

    from storyforge.produce import voice

    key = f"test-{uuid.uuid4()}"
    a = voice.build_rate_limiter(key, per_minute=600)  # 0.1 s
    b = voice.build_rate_limiter(key, per_minute=600)
    assert isinstance(a, voice.SharedRateLimiter) and isinstance(b, voice.SharedRateLimiter)
    t0 = time.perf_counter()
    for lim in (a, b, a, b):
        lim.wait()
    assert time.perf_counter() - t0 >= 0.3 - 0.03  # 4 turns → 3 intervals
    with dbmod.connect() as c:
        assert c.fetchone("SELECT COUNT(*) FROM rate_limits WHERE key = %s", (key,))[0] == 1
        c.execute("DELETE FROM rate_limits WHERE key = %s", (key,))
    a.close()
    b.close()


# ---------------------------------------------------------------- retention_cliff fallback (B9)


def _render_log(scene_lens):
    return {"scenes": [{"idx": i, "audio_len_s": s} for i, s in enumerate(scene_lens, start=1)],
            "timeline_total_s": sum(scene_lens)}


def test_scene_ends_from_render_log():
    assert rules.scene_ends_from_render_log(_render_log([10.0, 20.0, 5.0])) == [(1, 10.0), (2, 30.0), (3, 35.0)]
    assert rules.scene_ends_from_render_log({}) == []


def test_render_log_fallback_reads_work_dir(tmp_path):
    (tmp_path / "s1" / "vi" / "vertical").mkdir(parents=True)
    (tmp_path / "s1" / "vi" / "vertical" / "render_log.json").write_text(json.dumps(_render_log([10.0, 20.0])), encoding="utf-8")
    # the DB has a render_log → use the DB, do not read the file
    ends, dur = rules.resolve_scene_ends(_render_log([5.0]), 5.0, "s1", "vi", tmp_path)
    assert ends == [(1, 5.0)] and dur == 5.0
    # the DB has none → out/work/<story>/<lang>/render_log.json, duration taken from timeline_total_s
    ends, dur = rules.resolve_scene_ends(None, None, "s1", "vi", tmp_path)
    assert ends == [(1, 10.0), (2, 30.0)] and dur == 30.0
    # neither available → empty, the rule still reports by % mark
    assert rules.resolve_scene_ends(None, None, "s1", "en", tmp_path) == ([], None)
    assert rules.resolve_scene_ends({}, 42.0, "missing", "vi", tmp_path) == ([], 42.0)
    # two formats: prefer the one whose output equals render_path
    (tmp_path / "s1" / "vi" / "horizontal").mkdir()
    (tmp_path / "s1" / "vi" / "horizontal" / "render_log.json").write_text(
        json.dumps({**_render_log([7.0]), "output": "X/h.mp4"}), encoding="utf-8")
    assert rules.resolve_scene_ends(None, None, "s1", "vi", tmp_path, "X/h.mp4")[0] == [(1, 7.0)]
    assert rules.resolve_scene_ends(None, None, "s1", "vi", tmp_path, "other.mp4")[0] == [(1, 10.0), (2, 30.0)]
    (tmp_path / "s1" / "vi" / "vertical" / "render_log.json").write_text("{broken", encoding="utf-8")
    (tmp_path / "s1" / "vi" / "horizontal" / "render_log.json").unlink()
    assert rules.resolve_scene_ends(None, None, "s1", "vi", tmp_path) == ([], None)


def test_retention_cliff_names_scene_with_fallback(tmp_path):
    curve_no = rules.RetentionCurve("p", "s", [(0.1, 0.9), (0.2, 0.85), (0.3, 0.5), (0.4, 0.45)], [], None)
    assert "mark 20%" in rules.rule_retention_cliff([curve_no])[0].action_text
    ends, dur = rules.resolve_scene_ends(_render_log([10.0, 10.0, 10.0, 10.0, 10.0]), None, "s", "vi", tmp_path)
    curve_yes = rules.RetentionCurve("p", "s", curve_no.points, ends, dur)
    f = rules.rule_retention_cliff([curve_yes])[0]
    assert "scene 2" in f.action_text and f.detail["scene"] == 2  # drop within 20–30 % of 50 s = 10–15 s → scene 2


@needs_db
def test_load_retention_uses_work_dir_when_renders_missing(tmp_path, clean_db):
    with dbmod.connect() as c:
        pid = _insert_pub(c, "old-story", "vi", "vid_old")  # no row in renders
        for r, w in [(0.1, 0.9), (0.2, 0.85), (0.3, 0.5)]:
            c.execute("INSERT INTO retention (publication_id, ratio_bucket, watch_ratio) VALUES (%s,%s,%s)", (pid, r, w))
    (tmp_path / "old-story" / "vi" / "vertical").mkdir(parents=True)
    (tmp_path / "old-story" / "vi" / "vertical" / "render_log.json").write_text(json.dumps(_render_log([10.0, 10.0, 10.0, 10.0, 10.0])), encoding="utf-8")
    with dbmod.connect() as c:
        curves = rules.load_retention(c, work_root=tmp_path)
    assert len(curves) == 1 and curves[0].scene_ends[-1] == (5, 50.0) and curves[0].duration_s == 50.0
    assert rules.rule_retention_cliff(curves)[0].detail["scene"] == 2
    with dbmod.connect() as c:
        c.execute("DELETE FROM retention WHERE publication_id = %s", (pid,))

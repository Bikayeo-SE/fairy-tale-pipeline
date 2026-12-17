"""Trends + score (pure and DB), the background-music rule, email/queue run_after."""

from datetime import UTC, datetime, timedelta

import pytest

from storyforge.advise import report, rules, score
from storyforge.comply.ruleset import load_ruleset
from storyforge.core import db as dbmod
from storyforge.core import queue
from storyforge.core.config import TrendTopic, load_trends
from storyforge.observe import trends

RS = load_ruleset()
CFG = load_trends()
NOW = datetime.now(UTC)
needs_db = pytest.mark.skipif(not dbmod.available(), reason="needs Postgres")


def _topic(**kw):
    base = {"key": "t", "keywords": ["tấm cám"], "origin": "vn_folklore", "public_domain": True, "slug": None}
    base.update(kw)
    return TrendTopic(**base)


def test_mentions_ignores_diacritics_and_case():
    t = _topic(keywords=["Tấm Cám"])
    assert score.mentions(t, ["TAM CAM ke chuyen", "Tấm Cám", "Peppa"]) == 2


def test_growth_fit_saturation_channel():
    assert score.growth_score(0, 0) == 0.5 and score.growth_score(10, 0) > 0.9 and score.growth_score(0, 10) < 0.1
    assert score.fit_score(_topic(slug="tam-cam"), RS) == 1.0
    assert score.fit_score(_topic(), RS) == 0.7
    assert score.fit_score(_topic(public_domain=False), RS) == 0.0
    assert score.fit_score(_topic(keywords=["nàng tiên cá Ariel"]), RS) == 0.0  # IP denylist
    assert score.fit_score(_topic(keywords=["cây tre trăm đốt"]), RS) == 0.7  # "dot" does not hit "doc"
    assert score.saturation_score(30, 20) == 1.0 and score.saturation_score(5, 20) == 0.25
    assert score.channel_match_score(_topic(), []) == 0.5
    assert score.channel_match_score(_topic(origin="grimm"), ["grimm", "grimm", "andersen"]) == pytest.approx(0.5 + 0.5 * 2 / 3, abs=1e-3)


def test_score_topic_prefers_growing_fitting_unsaturated():
    hot = _topic(key="hot", slug="tam-cam", keywords=["tấm cám"])
    cold = _topic(key="cold", keywords=["xyz"])
    kw = {"prev_texts": [], "popular_now": ["tấm cám"], "published_origins": [], "rs": RS, "cfg": CFG}
    a = score.score_topic(hot, now_texts=["tấm cám"] * 8, **kw)
    b = score.score_topic(cold, now_texts=[], **kw)
    assert a.score > b.score and 0 <= a.score <= 1


def test_music_streak_rule():
    lim = RS.variation_checks.same_music_track_max_streak
    assert rules.rule_music_streak(["a.mp3"] * (lim + 1), RS)[0].rule_key == "music_streak"
    assert rules.rule_music_streak(["a.mp3"] * lim + ["b.mp3"], RS) == []
    assert rules.rule_music_streak([None, "a.mp3", "a.mp3"], RS) == []  # missing data → no conclusion


def test_report_shows_topics():
    d = report.ReportData(day=NOW.date(), totals=[], top=[], bottom=[], findings=[], policy_alerts_pending=0,
                          human_queue=[], pending_private=0, topics=[("thach-sanh", 0.62, "needs a rule pack")])
    assert "Topics for next week" in report.render(d) and "thach-sanh" in report.render(d)


@needs_db
def test_trends_scan_then_score_then_suggest():
    client = trends.FakeTrends(titles=["Thạch Sanh chém chằn tinh", "Tấm Cám", "Peppa Pig"],
                               suggestions=["truyện cổ tích thạch sanh", "thạch sanh lý thông"])
    with dbmod.connect() as c:
        c.execute("DELETE FROM trend_raw")
        c.execute("DELETE FROM trend_scores")
    r = trends.run(client, CFG)
    n_mp = len(CFG.youtube.regions) * len(CFG.youtube.category_ids)
    assert r["most_popular"] == 3 * n_mp and r["errors"] == 0
    assert sum(1 for c in client.calls if c[0] == "ac") == sum(len(a.seeds) for a in CFG.autocomplete.values())

    scores = score.run(CFG, RS, datetime.now(UTC))
    by = {s.key: s for s in scores}
    assert by["thach-sanh"].growth > 0.5 and by["tam-cam"].fit == 1.0
    with dbmod.connect() as c:
        assert c.fetchone("SELECT COUNT(*) FROM trend_scores WHERE date = %s", (datetime.now(UTC).date(),))[0] == len(CFG.topics)
        sugg = score.suggestions(c, CFG)
    assert sugg and all(s >= CFG.scoring.min_score_to_suggest for _, s, _ in sugg)
    with dbmod.connect() as c:
        c.execute("DELETE FROM trend_raw")
        c.execute("DELETE FROM trend_scores")


@needs_db
def test_enqueue_run_after_not_claimed_early():
    with dbmod.connect() as c:
        c.execute("DELETE FROM jobs")
    jid = queue.enqueue("render_publish", {"script_path": "x"}, run_after=NOW + timedelta(hours=1))
    assert queue.claim("w") is None
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET run_after = now() WHERE id = %s", (jid,))
    assert queue.claim("w").id == jid
    with dbmod.connect() as c:
        c.execute("DELETE FROM jobs")

"""Queue + worker (Postgres) and the retention/TikTok rules (pure)."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from storyforge.advise import rules
from storyforge.core import db as dbmod
from storyforge.core import queue
from storyforge.core.config import ConfigError
from storyforge.observe import tiktok_poll, yt_analytics
from storyforge.produce import worker
from storyforge.produce.pipeline import RenderOutcome
from storyforge.publish import tiktok
from storyforge.publish.pipeline import PublishOutcome

NOW = datetime.now(UTC)
needs_db = pytest.mark.skipif(not dbmod.available(), reason="needs Postgres")


# ---------------------------------------------------------------- pure rules


def _curve(points, scene_ends=((1, 10), (2, 25), (3, 40)), dur=40.0):
    return rules.RetentionCurve(str(uuid.uuid4()), "s", list(points), list(scene_ends), dur)


def test_retention_intro_and_cliff_map_to_scene():
    good = _curve([(i / 10, 1 - i * 0.05) for i in range(11)])
    assert rules.rule_retention_intro([good]) == [] and rules.rule_retention_cliff([good]) == []
    bad_intro = _curve([(0.0, 1.0), (0.1, 0.4), (0.2, 0.35)])
    assert rules.rule_retention_intro([bad_intro])[0].rule_key == "retention_intro"
    cliff = _curve([(0.0, 1.0), (0.1, 0.9), (0.5, 0.85), (0.6, 0.5), (0.7, 0.45)])  # a 35-point drop at 50→60 % = 20–24 s = scene 2
    f = rules.rule_retention_cliff([cliff])[0]
    assert "scene 2" in f.action_text and f.detail["scene"] == 2


def test_tiktok_stall_rule():
    snaps = [("a", NOW - timedelta(days=3), 40.0), ("b", NOW - timedelta(days=3), 5000.0), ("c", NOW - timedelta(hours=2), 3.0)]
    assert [f.publication_id for f in rules.rule_tiktok_stall(snaps, NOW)] == ["a"]


# ---------------------------------------------------------------- queue


@pytest.fixture
def clean_jobs():
    with dbmod.connect() as c:
        c.execute("DELETE FROM jobs")
        c.execute("DELETE FROM findings WHERE rule_key = 'spot_color_streak'")
    queue.PAUSE_FILE.unlink(missing_ok=True)
    yield
    with dbmod.connect() as c:
        c.execute("DELETE FROM jobs")
        c.execute("DELETE FROM findings WHERE rule_key = 'spot_color_streak'")
    queue.PAUSE_FILE.unlink(missing_ok=True)


@needs_db
def test_claim_is_exclusive_and_ordered(clean_jobs):
    a = queue.enqueue("render_publish", {"script_path": "a.json"})
    b = queue.enqueue("render_publish", {"script_path": "b.json"}, priority=5)
    j1 = queue.claim("w1")
    j2 = queue.claim("w2")
    assert j1.id == b and j2.id == a  # higher priority first
    assert queue.claim("w3") is None
    queue.complete(j1.id, {"ok": True})
    assert queue.fail(j2, "temporary error") == "queued"  # attempt 1/3 → retry, run_after pushed back
    assert queue.claim("w1") is None  # run_after not reached yet
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET run_after = now() WHERE id = %s", (a,))
    j = queue.claim("w1")
    assert j.id == a and j.attempts == 2
    queue.fail(j, "x")
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET run_after = now() WHERE id = %s", (a,))
    j = queue.claim("w1")
    assert queue.fail(j, "x") == "failed"  # all 3 attempts used


@needs_db
def test_pause_reasons(clean_jobs):
    assert queue.paused_reason() is None
    queue.PAUSE_FILE.parent.mkdir(parents=True, exist_ok=True)
    queue.PAUSE_FILE.write_text("x", encoding="utf-8")
    assert "set by a person" in queue.paused_reason()
    queue.PAUSE_FILE.unlink()
    with dbmod.connect() as c:
        c.execute("INSERT INTO findings (date, rule_key, severity, action_text) VALUES (CURRENT_DATE, 'spot_color_streak', 'high', '6 videos in the same colour')")
    assert "spot_color_streak" in queue.paused_reason()


@needs_db
def test_worker_process_paths(clean_jobs, tmp_path):
    from storyforge.ingest.script_parser import load_script

    script = load_script(Path("examples/little-red-riding-hood.json"))
    ok_render = RenderOutcome("done", script, tmp_path, {"vi": tmp_path / "v.mp4"}, {"g0_passed": True, "g1_passed": True, "skip_gates": False})

    # done: render ok + youtube ok + tiktok goes to the human queue
    jid = queue.enqueue("render_publish", {"script_path": "x.json", "langs": ["vi"], "platforms": ["youtube", "tiktok"]})
    job = queue.claim("w")
    worker.TIKTOK_PENDING = tmp_path / "tiktok_pending.jsonl"
    st = worker.process(job, render=lambda o: ok_render, publish=lambda w, lang, p: PublishOutcome("done", "PRIVATE x", "vid"),
                        publish_enabled=True)
    assert st == "done"
    pending = [json.loads(ln) for ln in worker.TIKTOK_PENDING.read_text(encoding="utf-8").splitlines()]
    assert pending[0]["lang"] == "vi" and "--platform tiktok" in pending[0]["cmd"]
    with dbmod.connect() as c:
        (res,) = c.fetchone("SELECT result FROM jobs WHERE id = %s", (jid,))
    res = json.loads(res) if isinstance(res, str) else res
    assert res["publish"]["youtube/vi"].startswith("done") and "tiktok_pending" in res["publish"]["tiktok/vi"]

    # human: G0/G1 sends it to the human queue → job 'human', no retry
    queue.enqueue("render_publish", {"script_path": "y.json"})
    job = queue.claim("w")
    human = RenderOutcome("human_queue", script, tmp_path, {}, {}, tmp_path / "q.json")
    assert worker.process(job, render=lambda o: human, publish=None) == "human"

    # retry: a config/API error in render → queued with backoff
    queue.enqueue("render_publish", {"script_path": "z.json"})
    job = queue.claim("w")

    def boom(o):
        raise ConfigError("provider died")

    assert worker.process(job, render=boom, publish=None) == "queued"

    # blocked at G2 → human
    queue.enqueue("render_publish", {"script_path": "g.json", "platforms": ["youtube"]})
    job = queue.claim("w")
    assert worker.process(job, render=lambda o: ok_render, publish=lambda w, lang, p: PublishOutcome("blocked", "G2 blocked"),
                          publish_enabled=True) == "human"

    # PUBLISH_ENABLED=false: render completes, publish is not called, tiktok_pending is not written, job done
    worker.TIKTOK_PENDING.unlink()
    jid = queue.enqueue("render_publish", {"script_path": "p.json", "langs": ["vi"], "platforms": ["youtube", "tiktok"]})
    job = queue.claim("w")

    def must_not_publish(w, lang, p):
        raise AssertionError("publish was called although the flag is off")

    assert worker.process(job, render=lambda o: ok_render, publish=must_not_publish, publish_enabled=False) == "done"
    assert not worker.TIKTOK_PENDING.exists()
    with dbmod.connect() as c:
        (res,) = c.fetchone("SELECT result FROM jobs WHERE id = %s", (jid,))
    res = json.loads(res) if isinstance(res, str) else res
    assert res["publish"] == {"*": "skipped: PUBLISH_ENABLED=false"} and res["outputs"]


# ---------------------------------------------------------------- observe


class FakeAnalytics:
    def retention(self, video_id, start, end):
        return [(i / 10, 1 - i * 0.08) for i in range(11)]


@pytest.fixture
def one_pub():
    pid = str(uuid.uuid4())
    with dbmod.connect() as c:
        c.execute("DELETE FROM publications WHERE story_id = 'obs-test'")
        c.execute("""INSERT INTO publications (id, render_path, story_id, lang, platform, platform_video_id, published_at, hashtags,
                     made_for_kids, is_aigc, contains_synthetic_media, status, status_at, extra)
                     VALUES (%s,'/r/x.mp4','obs-test','vi','youtube','vid_obs',%s,'{}',true,false,true,'public',now(),'{}'::jsonb)""",
                  (pid, NOW - timedelta(days=5)))
        tid = str(uuid.uuid4())
        c.execute("""INSERT INTO publications (id, render_path, story_id, lang, platform, platform_video_id, published_at, hashtags,
                     made_for_kids, is_aigc, contains_synthetic_media, status, status_at, extra)
                     VALUES (%s,'/r/t.mp4','obs-test','vi','tiktok','pub1',%s,'{}',true,true,true,'tiktok_published',now(),%s::jsonb)""",
                  (tid, NOW - timedelta(days=3), json.dumps({"post_ids": ["700"]})))
    yield pid, tid
    with dbmod.connect() as c:
        c.execute("DELETE FROM publications WHERE story_id = 'obs-test'")


@needs_db
def test_yt_analytics_and_tiktok_poll(one_pub):
    pid, tid = one_pub
    r = yt_analytics.run({"vi": FakeAnalytics()})
    assert r["videos"] == 1 and r["points"] == 11
    r2 = tiktok_poll.run({"vi": tiktok.FakeTikTok()})
    assert r2["videos"] == 1
    with dbmod.connect() as c:
        assert c.fetchone("SELECT COUNT(*) FROM retention WHERE publication_id = %s", (pid,))[0] == 11
        assert c.fetchone("SELECT view_count FROM tiktok_snap WHERE publication_id = %s", (tid,))[0] == 120
        curves = rules.load_retention(c)
        assert any(cv.publication_id == pid and len(cv.points) == 11 for cv in curves)
        assert any(p == tid for p, _, _ in rules.load_tiktok_latest(c))

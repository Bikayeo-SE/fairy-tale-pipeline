"""G2 + publish with fake clients: the final stop for a stub render, subtitles == approved text, the id is recorded immediately, a 429 stops, TikTok pre-selects no privacy level."""

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from storyforge.comply import gate_upload
from storyforge.comply.models import ProviderError, ProviderResult
from storyforge.comply.ruleset import load_ruleset
from storyforge.comply.screenings import ScreeningLog
from storyforge.core.config import ConfigError, load_publish, load_style, load_tale
from storyforge.ingest.script_parser import load_script
from storyforge.produce import align
from storyforge.produce.timeline import Cue
from storyforge.publish import metadata, tiktok, youtube
from storyforge.publish.publications import PublicationStore
from conftest import require_tool

ROOT = Path(__file__).resolve().parents[1]
RS = load_ruleset()
CFG = load_publish()
STYLE = load_style()


@pytest.fixture
def red():
    return load_script(ROOT / "examples" / "little-red-riding-hood.json"), load_tale("little-red-riding-hood")


class FakeModerator:
    name = "fake_img_mod"

    def __init__(self, flag=False, error=False):
        self.flag, self.error = flag, error

    def classify_image(self, path):
        if self.error:
            raise ProviderError("fake timeout")
        return ProviderResult(self.name, "v1", self.flag, {"violence": 0.9 if self.flag else 0.0}, {})


def _ass_from_script(script, lang, path):
    """Subtitles exactly as align would produce them: one cue per sentence with its speaker (split_cues adds the dialogue prefix)."""
    cues, t = [], 0.0
    for sc, units in zip(script.scenes, script.sentence_units(lang)):
        for j, u in enumerate(units):
            cues.append(Cue(sc.idx, j, u.text, t, t + 2, u.speaker))
            t += 2.5
    from storyforge.produce.timeline import SceneSpan, Timeline

    tl = Timeline(cues=cues, scenes=[SceneSpan(1, 0, t)], total_s=t)
    return align.write_ass(align.split_cues(tl, STYLE.subtitles), STYLE, path)


@pytest.fixture
def work(tmp_path, red):
    script, _ = red
    w = tmp_path / "work"
    (w / "vi" / "vertical").mkdir(parents=True)
    (w / "gate_status.json").write_text(json.dumps({"g0_passed": True, "g1_passed": {"vertical": True}, "skip_gates": False}), encoding="utf-8")
    (w / "vi" / "vertical" / "gate_status.json").write_text(json.dumps({"g0_passed": True, "g1_passed": True, "skip_gates": False, "format": "vertical"}), encoding="utf-8")
    (w / "script.gated.json").write_text(json.dumps(script.model_dump(), ensure_ascii=False), encoding="utf-8")
    _ass_from_script(script, "vi", w / "vi" / "vertical" / "subs-vi.ass")
    mp4 = tmp_path / "x.mp4"
    mp4.write_bytes(b"\x00" * 1024)
    return w, mp4


def _deps(tmp_path, moderator=None):
    return gate_upload.UploadGateDeps(moderator, ScreeningLog(tmp_path / "scr"), RS)


# ---------------------------------------------------------------- G2


def test_subtitles_roundtrip_matches_approved_text(red, work):
    script, _ = red
    w, _ = work
    ok, why = gate_upload.subtitles_match(script, "vi", w / "vi" / "vertical" / "subs-vi.ass")
    assert ok, why


def test_subtitles_match_dialogue_script_with_prefixed_cues(tmp_path):
    """I2: a script with dialogue — the .ass has the `– ` prefix, the approved text must be built from the same units (sentence_units)."""
    script = load_script(ROOT / "tests" / "fixtures" / "lines-script.json")
    for lang in ("vi", "en"):
        p = _ass_from_script(script, lang, tmp_path / f"subs-{lang}.ass")
        assert f"{align.DIALOGUE_PREFIX}" in p.read_text(encoding="utf-8-sig")
        ok, why = gate_upload.subtitles_match(script, lang, p)
        assert ok, why
    # a one-word difference is still caught
    p = tmp_path / "subs-vi.ass"
    p.write_text(p.read_text(encoding="utf-8-sig").replace("thăm bà", "thăm dì"), encoding="utf-8-sig")
    ok, why = gate_upload.subtitles_match(script, "vi", p)
    assert not ok and "mismatch" in why


def test_g2_blocks_ungated_render(red, work, tmp_path):
    script, _ = red
    w, mp4 = work
    (w / "vi" / "vertical" / "gate_status.json").write_text(json.dumps({"g0_passed": False, "g1_passed": False, "skip_gates": True}), encoding="utf-8")
    out = gate_upload.run(gate_upload.UploadCandidate("s", "vi", mp4, w, script), _deps(tmp_path, None))
    assert out.verdict == "blocked" and any(r.rule == "not_gated" for r in out.screening.reasons)


def test_g2_blocks_skip_g0_build(red, work, tmp_path):
    # --skip-g0: G1 passes but G0 did not run → still must not be published (D-036)
    script, _ = red
    w, mp4 = work
    (w / "vi" / "vertical" / "gate_status.json").write_text(
        json.dumps({"g0_passed": False, "g1_passed": True, "skip_gates": False, "skip_g0": True, "format": "vertical"}),
        encoding="utf-8",
    )
    out = gate_upload.run(gate_upload.UploadCandidate("s", "vi", mp4, w, script), _deps(tmp_path, None))
    assert out.verdict == "blocked" and any(r.rule == "not_gated" for r in out.screening.reasons)


def test_g2_blocks_subtitle_mismatch(red, work, tmp_path):
    script, _ = red
    w, mp4 = work
    p = w / "vi" / "vertical" / "subs-vi.ass"
    p.write_text(p.read_text(encoding="utf-8-sig").replace("nuốt chửng", "ăn thịt"), encoding="utf-8-sig")
    out = gate_upload.run(gate_upload.UploadCandidate("s", "vi", mp4, w, script), _deps(tmp_path, None))
    assert any(r.rule == "subtitle_mismatch" for r in out.screening.reasons)
    rec = json.loads((tmp_path / "scr" / "screenings.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["gate"] == "G2" and rec["ruleset_version"] == "v1"


def test_g2_samples_frames_and_fails_closed(red, work, tmp_path):
    require_tool("ffmpeg", shutil.which("ffmpeg"))
    script, _ = red
    w, _ = work
    # a real mp4 is needed to extract frames
    mp4 = next(ROOT.glob("out/renders/*.mp4"), None)
    if mp4 is None:
        pytest.skip("no render exists yet")
    out = gate_upload.run(gate_upload.UploadCandidate("s", "vi", mp4, w, script), _deps(tmp_path, FakeModerator(error=True)))
    assert out.verdict == "error"
    out2 = gate_upload.run(gate_upload.UploadCandidate("s", "vi", mp4, w, script), _deps(tmp_path, FakeModerator(flag=True)))
    assert out2.verdict == "blocked" and len(out2.frames) == 4


# ---------------------------------------------------------------- metadata


def test_metadata_template_and_override(red):
    script, tale = red
    m = metadata.build(script, tale, "vi", CFG.youtube.templates["vi"], RS)
    assert m.title.startswith("Cô bé quàng khăn đỏ") and "AI" in m.description and m.hashtags
    s2 = type(script).model_validate({**script.model_dump(), "publish": {"title_vi": "Tiêu đề riêng", "hashtags": ["a", "b"]}})
    m2 = metadata.build(s2, tale, "vi", CFG.youtube.templates["vi"], RS)
    assert m2.title == "Tiêu đề riêng" and m2.hashtags == ["a", "b"]


def test_metadata_attribution_for_vn_folklore():
    tale = load_tale("tam-cam")
    script = load_script(ROOT / "tests" / "regression" / "cases" / "tam-cam-clean.json")
    m = metadata.build(script, tale, "vi", CFG.youtube.templates["vi"], RS)
    assert RS.required_attribution.text_vi in m.description


# ---------------------------------------------------------------- YouTube


def test_upload_records_id_first_and_survives_thumbnail_failure(red, tmp_path):
    script, tale = red
    store = PublicationStore(tmp_path / "pubs.jsonl")
    client = youtube.FakeYouTube(fail_thumbnail=True)
    meta = metadata.build(script, tale, "vi", CFG.youtube.templates["vi"], RS)
    mp4 = tmp_path / "v.mp4"
    mp4.write_bytes(b"0")
    res = youtube.upload(client, CFG, store, story_id="s1", lang="vi", mp4=mp4, thumbnail=mp4, meta=meta)
    pub = store.list()[0]
    assert pub.platform_video_id == "vid1" and pub.status == "uploaded_private" and not res.thumbnail_ok
    body = client.calls[0][2]
    assert body["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": True,
                              "containsSyntheticMedia": True, "license": "youtube", "embeddable": True}
    assert body["snippet"]["defaultLanguage"] == "vi" and "#truyencotich" in body["snippet"]["description"]
    with pytest.raises(ConfigError, match="already published"):
        youtube.upload(client, CFG, store, story_id="s1", lang="vi", mp4=mp4, thumbnail=None, meta=meta)


def test_quota_exhausted_propagates(red, tmp_path):
    script, tale = red
    store = PublicationStore(tmp_path / "pubs.jsonl")
    client = youtube.FakeYouTube(quota_after=0)
    meta = metadata.build(script, tale, "vi", CFG.youtube.templates["vi"], RS)
    with pytest.raises(youtube.QuotaExhausted):
        youtube.upload(client, CFG, store, story_id="s1", lang="vi", mp4=tmp_path, thumbnail=None, meta=meta)
    assert store.list() == []


def _item(**kw):
    base = {"status": {"uploadStatus": "processed", "privacyStatus": "private"}, "processingDetails": {"processingStatus": "succeeded"}, "contentDetails": {}}
    for k, v in kw.items():
        base[k].update(v)
    return base


def test_evaluate_status_rules():
    up = datetime(2026, 9, 16, 0, 0, tzinfo=UTC)
    ev = youtube.evaluate_status
    assert ev(_item(), up, 2, up + timedelta(hours=1))[0] == "wait"
    assert ev(_item(), up, 2, up + timedelta(hours=3))[0] == "ready"
    assert ev(_item(status={"rejectionReason": "inappropriate"}), up, 2, up)[0] == "rejected"
    assert ev(_item(contentDetails={"contentRating": {"ytRating": "ytAgeRestricted"}}), up, 2, up)[0] == "rejected"
    assert ev(_item(contentDetails={"regionRestriction": {"blocked": ["VN"]}}), up, 2, up)[0] == "rejected"
    # failureReason is technical, NOT rejected
    d, _ = ev(_item(status={"uploadStatus": "failed", "failureReason": "codec"}), up, 2, up)
    assert d == "failed_technical"
    assert ev(_item(processingDetails={"processingStatus": "processing"}, status={"uploadStatus": "uploaded"}), up, 2, up + timedelta(hours=5))[0] == "processing"


def test_check_and_publish_flips_to_public_only_when_ready(red, tmp_path):
    script, tale = red
    store = PublicationStore(tmp_path / "pubs.jsonl")
    meta = metadata.build(script, tale, "vi", CFG.youtube.templates["vi"], RS)
    client = youtube.FakeYouTube(status_for={"vid2": _item(status={"rejectionReason": "copyright"})})
    mp4 = tmp_path / "v.mp4"
    mp4.write_bytes(b"0")
    youtube.upload(client, CFG, store, story_id="a", lang="vi", mp4=mp4, thumbnail=None, meta=meta)
    youtube.upload(client, CFG, store, story_id="b", lang="vi", mp4=mp4, thumbnail=None, meta=meta)

    soon = datetime.now(UTC) + timedelta(minutes=5)
    r = youtube.check_and_publish(client, CFG, store, now=soon)
    assert {x.video_id: x.decision for x in r} == {"vid1": "wait", "vid2": "rejected"}
    assert ("privacy", "vid1", "public") not in client.calls

    later = datetime.now(UTC) + timedelta(hours=CFG.youtube.checks_wait_hours + 1)
    r = youtube.check_and_publish(client, CFG, store, now=later)
    assert {x.video_id: x.decision for x in r} == {"vid1": "published"}
    assert ("privacy", "vid1", "public") in client.calls
    assert {p.platform_video_id: p.status for p in store.list()} == {"vid1": "public", "vid2": "rejected"}


# ---------------------------------------------------------------- TikTok


def test_tiktok_confirm_requires_human_choice(red):
    script, tale = red
    meta = metadata.build(script, tale, "vi", CFG.tiktok.templates["vi"], RS)
    info = tiktok.CreatorInfo("nick", ["PUBLIC_TO_EVERYONE", "SELF_ONLY"], False, False, True, 600)
    shown = []
    assert tiktok.confirm(info, meta, ask=lambda q: "", out=shown.append) is None  # nothing chosen → cancelled
    assert any("@nick" in s for s in shown)  # the nickname must be shown
    answers = iter(["2", "n", "n", "y"])
    post = tiktok.confirm(info, meta, ask=lambda q: next(answers), out=shown.append)
    assert post.privacy_level == "SELF_ONLY" and post.disable_stitch is True and not post.disable_comment


def test_tiktok_publish_chunks_and_records(red, tmp_path):
    script, tale = red
    meta = metadata.build(script, tale, "vi", CFG.tiktok.templates["vi"], RS)
    store = PublicationStore(tmp_path / "pubs.jsonl")
    mp4 = tmp_path / "v.mp4"
    mp4.write_bytes(b"x" * (CFG.tiktok.chunk_size_bytes * 2 + 12345))
    client = tiktok.FakeTikTok()
    answers = iter(["1", "n", "n", "y"])
    pub = tiktok.publish(client, CFG, store, story_id="s", lang="vi", mp4=mp4, meta=meta, ask=lambda q: next(answers), out=lambda s: None, sleep=lambda s: None)
    init = next(c for c in client.calls if c[0] == "init")
    assert init[4] == 2 and init[5] is True  # 2 chunks (the last chunk absorbs the remainder), is_aigc
    chunks = [c for c in client.calls if c[0] == "chunk"]
    assert chunks[0][1:3] == (0, CFG.tiktok.chunk_size_bytes - 1) and chunks[-1][2] == mp4.stat().st_size - 1
    assert pub.status == "tiktok_published" and "NOT passed moderation" in pub.note
    assert pub.extra["post_ids"] == ["7000000000000000001"] and pub.extra["privacy_level"] == "PUBLIC_TO_EVERYONE"


def test_tiktok_declined_publishes_nothing(red, tmp_path):
    script, tale = red
    meta = metadata.build(script, tale, "vi", CFG.tiktok.templates["vi"], RS)
    store = PublicationStore(tmp_path / "pubs.jsonl")
    client = tiktok.FakeTikTok()
    assert tiktok.publish(client, CFG, store, story_id="s", lang="vi", mp4=tmp_path, meta=meta, ask=lambda q: "", out=lambda s: None) is None
    assert store.list() == [] and not any(c[0] == "init" for c in client.calls)


# ---------------------------------------------------------------- hand-posted video (B5)


def test_manual_add_tiktok_records_post_id_for_poll(tmp_path):
    from storyforge.publish import publications as pubs

    store = PublicationStore(tmp_path / "pubs.jsonl")
    p = pubs.add_manual(store, platform="tiktok", lang="vi", video_id="7000000000000000009", story_id="tam-cam-01")
    assert p.status == "tiktok_published" and p.platform_video_id == "7000000000000000009"
    assert p.extra["post_ids"] == ["7000000000000000009"] and p.extra["manual"] is True
    assert p.made_for_kids is True and p.is_aigc is True and p.render_path == ""
    # duplicate → rejected, no extra line written
    with pytest.raises(ConfigError, match="already exists"):
        pubs.add_manual(store, platform="tiktok", lang="vi", video_id="x", story_id="tam-cam-01")
    assert len(store.list()) == 1


def test_manual_add_youtube_defaults_public_and_keeps_given_time(tmp_path):
    from storyforge.publish import publications as pubs

    store = PublicationStore(tmp_path / "pubs.jsonl")
    p = pubs.add_manual(store, platform="youtube", lang="en", video_id="abc123", story_id="s1",
                        published_at="2026-09-01T10:00:00+00:00", render_path=str(tmp_path / "s1-en.mp4"), note="posted by hand")
    assert p.status == "public" and p.published_at == "2026-09-01T10:00:00+00:00" and p.note == "posted by hand"
    assert p.is_aigc is False and p.contains_synthetic_media is True and "post_ids" not in p.extra
    with pytest.raises(ConfigError, match="status"):
        pubs.add_manual(store, platform="youtube", lang="vi", video_id="v", story_id="s2", status="tiktok_published")


def test_manual_add_cli(tmp_path, monkeypatch):
    from storyforge.publish import publications as pubs

    path = tmp_path / "pubs.jsonl"
    monkeypatch.setattr(pubs, "_default_store", lambda: PublicationStore(path))
    assert pubs.main(["add", "--platform", "tiktok", "--lang", "vi", "--video-id", "700", "--story", "s1"]) == 0
    assert pubs.main(["add", "--platform", "tiktok", "--lang", "vi", "--video-id", "701", "--story", "s1"]) == 2
    assert pubs.main(["list"]) == 0
    assert len(PublicationStore(path).list(platform="tiktok")) == 1


# ---------------------------------------------------------------- publish flag


def test_publish_enabled_parses_truthy_strings(monkeypatch):
    from storyforge.core.config import Settings

    assert Settings().publish_enabled is False
    for v, want in (("true", True), ("1", True), ("yes", True), ("false", False), ("0", False), ("", False)):
        assert Settings(publish_enabled=v).publish_enabled is want, v


def test_publish_one_refuses_when_flag_off(monkeypatch, tmp_path):
    import sys

    from storyforge.core import config as cfg

    sys.path.insert(0, str(ROOT / "scripts"))
    import publish_one

    monkeypatch.setattr(publish_one, "load_settings", lambda: cfg.Settings(publish_enabled=False))
    with pytest.raises(ConfigError, match="PUBLISH_ENABLED"):
        publish_one.main([str(tmp_path), "--lang", "vi", "--platform", "youtube"])
    with pytest.raises(ConfigError, match="PUBLISH_ENABLED"):
        publish_one.main(["--check"])

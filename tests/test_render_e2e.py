"""Run the whole chain with stubs on a 2-scene script. Needs ffmpeg; no API needed."""

import json
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

from storyforge.core.media import probe_video
from conftest import require_tool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture(autouse=True)
def _can_ffmpeg():
    """Skip if ffmpeg is missing, but RECORD it so the end-of-session summary prints it (see conftest)."""
    require_tool("ffmpeg", shutil.which("ffmpeg"))


def _fmt_dims() -> tuple[str, tuple[int, int]]:
    """B1: the REAL format/size when a test does not pass `--format` (the style.yaml default is used), derived
    from `load_style().default_formats[0]` as `tests/test_produce_pure.py` does, NOT hard-coding
    "vertical"/(1080, 1920): `default_formats` changing to `[horizontal]` (D-042 item 6, the demo default) once made
    these tests silently wrong about the directory/size; "silently" because `pytestmark` above skips the whole file on a machine
    without ffmpeg, so nobody saw red here."""
    from storyforge.core.config import load_style

    fmt = load_style().default_formats[0]
    return fmt, ((1920, 1080) if fmt == "horizontal" else (1080, 1920))


@pytest.fixture
def tiny_script(tmp_path):
    data = {
        "story_id": "little-red-riding-hood-99",
        "style_key": "textbook-2color",
        "spot_color": "#A6462E",
        "target_age_tier": "younger",
        "characters": ["little-red"],
        "scenes": [
            {"idx": 1, "vi": "Ngày xưa có một cô bé. Em rất ngoan.", "en": "Once. Twice.",
             "image_prompt": "p"},
            {"idx": 2, "vi": "Cây rừng nghiêng ngả tựa hồ đang thì thầm.", "en": "Trees.",
             "image_prompt": "p"},
        ],
    }
    p = tmp_path / "tiny.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


def test_stub_render_end_to_end(tiny_script, tmp_path):
    import render_one

    out = tmp_path / "tiny.mp4"
    work = tmp_path / "work"
    rc = render_one.main(
        [str(tiny_script), "--stub-images", "--stub-voice", "--skip-gates",
         "--out", str(out), "--work-dir", str(work)]
    )
    assert rc == 0 and out.exists()

    fmt, (w, h) = _fmt_dims()
    info = probe_video(out)
    assert (info["width"], info["height"]) == (w, h)
    assert info["fps"] == 25

    wl = work / "vi"
    wf = wl / fmt
    tl = json.loads((wl / "timeline.json").read_text(encoding="utf-8"))
    assert abs(info["duration"] - tl["total_s"]) < 0.2
    assert len(tl["cues"]) == 3 and len(tl["scenes"]) == 2

    ass = (wf / "subs-vi.ass").read_text(encoding="utf-8-sig")
    assert "nghiêng ngả tựa hồ" in ass.replace("\\N", " ") and "Be Vietnam Pro" in ass
    assert (wf / "filter_complex.txt").read_text(encoding="utf-8").count("xfade=") == 1
    status = json.loads((wf / "gate_status.json").read_text(encoding="utf-8"))
    assert status == {  # a stub must not be mistaken for approved; textbook has no composited-frame/mouth-shape layer -> False
        "g0_passed": False, "g1_passed": False, "g1_frame_passed": False, "skip_gates": True, "skip_g0": False,
        "format": fmt, "lipsync_stub": False,
    }
    top = json.loads((work / "gate_status.json").read_text(encoding="utf-8"))
    assert top["g1_passed"] == {fmt: False} and top["g1_frame_passed"] == {fmt: False}


def test_render_without_keys_fails_closed(tiny_script, tmp_path, monkeypatch):
    import render_one

    from storyforge.core.config import ConfigError, load_settings

    for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GCP_PROJECT_ID", "GOOGLE_APPLICATION_CREDENTIALS"):
        monkeypatch.setenv(k, "")  # empty, not deleted, so load_dotenv does not load the real .env again
    load_settings.cache_clear()
    try:
        with pytest.raises(ConfigError, match="08-SETUP-KEYS"):
            render_one.main([str(tiny_script), "--stub-images", "--stub-voice",
                             "--out", str(tmp_path / "x.mp4"), "--work-dir", str(tmp_path / "w")])
    finally:
        load_settings.cache_clear()


def test_render_picks_manifest_track_and_logs_name(tiny_script, tmp_path, monkeypatch):
    """With a manifest -> the real track is looped/trimmed in assemble and its file name goes into render_log.music."""
    import render_one

    from storyforge.core import config
    from storyforge.core.media import run_ffmpeg

    mdir = tmp_path / "music"
    mdir.mkdir()
    run_ffmpeg(["-f", "lavfi", "-i", "sine=frequency=300:duration=1.5", "-c:a", "pcm_s16le", str(mdir / "short.wav")])
    (mdir / "manifest.json").write_text(json.dumps({"tracks": [
        {"file": "short.wav", "source": "test", "license": "CC0", "mood": "cheerful"}]}), encoding="utf-8")
    cfg = config.load_music().model_copy(update={"dir": mdir})  # an absolute dir -> ROOT / dir = dir
    monkeypatch.setattr("storyforge.produce.pipeline.load_music", lambda: cfg)

    out = tmp_path / "tiny.mp4"
    work = tmp_path / "work" / "story"
    rc = render_one.main([str(tiny_script), "--stub-images", "--stub-voice", "--skip-gates",
                          "--out", str(out), "--work-dir", str(work)])
    assert rc == 0
    fmt, _ = _fmt_dims()
    log = json.loads((work / "vi" / fmt / "render_log.json").read_text(encoding="utf-8"))
    assert log["music"] == "short.wav"
    assert abs(probe_video(out)["duration"] - log["timeline_total_s"]) < 0.2  # the 1.5 s track is looped long enough


def test_stub_render_with_dialogue_casts_and_prefixes(tmp_path):
    import render_one

    src = ROOT / "tests" / "fixtures" / "lines-script.json"
    out = tmp_path / "lines.mp4"
    work = tmp_path / "work"
    rc = render_one.main([str(src), "--stub-images", "--stub-voice", "--skip-gates",
                          "--out", str(out), "--work-dir", str(work)])
    assert rc == 0 and out.exists()

    wl = work / "vi"
    tl = json.loads((wl / "timeline.json").read_text(encoding="utf-8"))
    assert [c["speaker"] for c in tl["cues"]] == ["narrator", "narrator", "narrator", "wolf", "little-red", "little-red", "grandma"]
    cast = json.loads((wl / "cast.json").read_text(encoding="utf-8"))["vi"]
    assert set(cast) == {"wolf", "little-red", "grandma"} and cast["wolf"]["name"] != cast["little-red"]["name"]
    fmt, _ = _fmt_dims()
    ass = (wl / fmt / "subs-vi.ass").read_text(encoding="utf-8-sig")
    assert ",,– Cháu đi đâu đấy?" in ass and ",,Giữa rừng, sói cất tiếng hỏi:" in ass


def test_dialogue_script_now_reaches_real_g0(tmp_path, monkeypatch):
    """D-063: G0 scores and rewrites dialogue; a script with `lines` is NO LONGER blocked up front (the old I3 version
    rejected it with "stage 4") and reaches `gate_script.run`. Stop at `run` with a marker error so no
    real provider is needed."""
    import render_one

    from storyforge.comply import gate_script

    class _ReachedG0(Exception):
        pass

    def _reach(*a, **k):
        raise _ReachedG0

    monkeypatch.setattr(gate_script, "build_deps", lambda *a, **k: object())
    monkeypatch.setattr(gate_script, "run", _reach)
    src = ROOT / "tests" / "fixtures" / "lines-script.json"
    with pytest.raises(_ReachedG0):
        render_one.main([str(src), "--stub-images", "--stub-voice",
                         "--out", str(tmp_path / "x.mp4"), "--work-dir", str(tmp_path / "w")])


def test_missing_en_fails_before_any_work_file(tiny_script, tmp_path):
    """I4(a): a missing `en` in one scene must fail right after load_script, before the work dir is created."""
    import render_one

    from storyforge.core.config import ConfigError

    data = json.loads(tiny_script.read_text(encoding="utf-8"))
    data["scenes"][1].pop("en")
    tiny_script.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    work = tmp_path / "work"
    with pytest.raises(ConfigError, match="en"):
        render_one.main([str(tiny_script), "--lang", "vi,en", "--stub-images", "--stub-voice", "--skip-gates",
                         "--out", str(tmp_path / "out"), "--work-dir", str(work)])
    assert not work.exists()


def _ebur128(path: Path) -> tuple[float, float]:
    """(I LUFS, true peak dBTP) measured with ebur128, a meter independent of loudnorm."""
    import re
    import subprocess

    proc = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128=peak=true",
                           "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", check=False)
    summary = proc.stderr[proc.stderr.rfind("Summary:"):]
    i = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary).group(1))
    tp = float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary).group(1))
    return i, tp


def test_two_pass_loudnorm_hits_target(tiny_script, tmp_path):
    """The stub build (silent voice + sine music) lands on -16 LUFS +-0.5 and TP <= -1.5 (B2)."""
    import render_one

    out = tmp_path / "loud.mp4"
    work = tmp_path / "work"
    assert render_one.main([str(tiny_script), "--stub-images", "--stub-voice", "--skip-gates",
                            "--out", str(out), "--work-dir", str(work)]) == 0
    i, tp = _ebur128(out)
    assert abs(i - (-16.0)) <= 0.5, i
    assert tp <= -1.5, tp
    fmt, _ = _fmt_dims()
    log = json.loads((work / "vi" / fmt / "render_log.json").read_text(encoding="utf-8"))
    assert set(log["loudnorm"]) == {"measured_I", "measured_TP", "measured_LRA", "measured_thresh", "offset"}


def test_two_formats_share_voice_and_land_in_chapter_dir(tiny_script, tmp_path, monkeypatch):
    """--format vertical,horizontal: two mp4 files in the right frame, subtitles with the right PlayRes, the voice synthesised once,
    the default path out/renders/<slug>/<chapter>/."""
    import render_one

    from storyforge.produce import pipeline

    monkeypatch.setattr(pipeline, "RENDERS_DIR", tmp_path / "out" / "renders")
    work = tmp_path / "work"
    rc = render_one.main([str(tiny_script), "--stub-images", "--stub-voice", "--skip-gates",
                          "--format", "vertical,horizontal", "--work-dir", str(work)])
    assert rc == 0
    base = tmp_path / "out" / "renders" / "little-red-riding-hood" / "99"
    v, h = base / "little-red-riding-hood-99-vi-vertical.mp4", base / "little-red-riding-hood-99-vi-horizontal.mp4"
    assert v.exists() and h.exists()
    iv, ih = probe_video(v), probe_video(h)
    assert (iv["width"], iv["height"]) == (1080, 1920) and (ih["width"], ih["height"]) == (1920, 1080)
    assert abs(iv["duration"] - ih["duration"]) < 0.05  # the same timeline
    assert "PlayResX: 1080" in (work / "vi" / "vertical" / "subs-vi.ass").read_text(encoding="utf-8-sig")
    assert "PlayResX: 1920" in (work / "vi" / "horizontal" / "subs-vi.ass").read_text(encoding="utf-8-sig")
    # voice + timeline at the lang level, one set; stub images separate per format, with different sizes
    assert (work / "vi" / "voice.wav").exists() and (work / "vi" / "timeline.json").exists()
    assert not (work / "vi" / "vertical" / "voice.wav").exists()
    from PIL import Image

    assert Image.open(work / "scenes" / "vertical" / "01.png").size == (1080, 1920)
    assert Image.open(work / "scenes" / "horizontal" / "01.png").size == (1920, 1080)
    for fmt in ("vertical", "horizontal"):
        log = json.loads((work / "vi" / fmt / "render_log.json").read_text(encoding="utf-8"))
        assert log["format"] == fmt


def _fake_g0(tmp_path, monkeypatch):
    """I5: fake GateDeps (its own log, a clean VLM, a moderator with no flags) + gate_script.run returns the original as a pass.
    The real G0 is the business of test_gate_script; here only the two-layer G1 needs to run for real with stubs."""
    from storyforge.comply import gate_script
    from storyforge.comply.llm import FakeLLM
    from storyforge.comply.models import ProviderResult
    from storyforge.comply.ruleset import load_ruleset
    from storyforge.comply.screenings import ScreeningLog
    from storyforge.core.config import load_comply
    from storyforge.produce import pipeline

    class FakeModerator:
        name = "fake_img_mod"
        languages = ("vi", "en")

        def classify_image(self, path):
            return ProviderResult(self.name, "fake-img-v1", False, {}, {})

    def vlm(prompt, schema, images_):
        return {"images": [
            {"n": k + 1, "scariness": 0, "defects": [], "matches_prompt": True, "note": ""} for k in range(len(images_))
        ]}

    llm = FakeLLM(vlm)
    deps = gate_script.GateDeps(
        [FakeModerator()], llm, ScreeningLog(tmp_path / "screenings"),
        load_comply().model_copy(update={"human_queue_dir": tmp_path / "q"}), load_ruleset(),
    )
    monkeypatch.setattr(pipeline.gate_script, "build_deps", lambda cfg=None: deps)
    monkeypatch.setattr(pipeline.gate_script, "run", lambda script, tale, langs, d: gate_script.GateOutcome("pass", script, 0))
    return deps, llm


def _screenings(deps) -> list[dict]:
    return [json.loads(ln) for ln in deps.log.screenings.read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_gated_gems_render_runs_both_g1_tiers(tmp_path, monkeypatch):
    import render_one

    deps, llm = _fake_g0(tmp_path, monkeypatch)
    src = ROOT / "tests" / "fixtures" / "gems-narration.json"
    out, work = tmp_path / "gems.mp4", tmp_path / "work"
    rc = render_one.main([str(src), "--stub-images", "--stub-voice", "--out", str(out), "--work-dir", str(work)])
    assert rc == 0 and out.exists()
    fmt, _ = _fmt_dims()
    status = json.loads((work / "gate_status.json").read_text(encoding="utf-8"))
    assert status["g0_passed"] is True and status["g1_passed"][fmt] is True
    recs = _screenings(deps)
    kinds = [(r["gate"], r["lang"]) for r in recs]
    assert ("G1", "asset") in kinds and ("G1", "img") in kinds
    assert kinds.index(("G1", "asset")) < kinds.index(("G1", "img"))  # the asset layer before the frame layer
    img = [r for r in recs if r["lang"] == "img"][-1]
    assert img["verdict"] == "pass" and "color_count" not in img["model_version"] and img["model_version"]["vlm"] == "fake-llm"
    assert "cut-out" in llm.calls[-1] and "textbook" not in llm.calls[-1] and "shading_or_gradient" not in llm.calls[-1]
    assert not (ROOT / "assets" / "scenes" / "little-red-riding-hood-96").exists()
    # composited-frame layer: the middle frame of each scene after compose, once per format (first lang), records G1/img again
    assert status["g1_frame_passed"][fmt] is True
    assert (work / "vi" / fmt / "frames" / "02.png").exists()
    imgs = [r for r in recs if r["gate"] == "G1" and r["lang"] == "img"]
    assert len(imgs) >= 2  # background + composited frame
    snapshot = imgs[-1]["text_snapshot"]
    assert snapshot and all("frames" in p for p in snapshot.values())
    # I2: the composited-frame layer rubric receives the background + the list of characters, the background layer receives only the background description
    vlm_calls = [c for c in llm.calls if "cut-out" in c]
    assert len(vlm_calls) >= 2
    assert "characters in frame" in vlm_calls[-1] and "little-red (standing, left)" in vlm_calls[-1]
    assert "characters in frame" not in vlm_calls[0]
    fstatus = json.loads((work / "vi" / fmt / "gate_status.json").read_text(encoding="utf-8"))
    assert fstatus["g1_frame_passed"] is True
    assert fstatus["lipsync_stub"] is True  # stub voice -> stub mouth shapes, which must be recorded for G2


def test_skip_g0_runs_g1_tiers_on_dialogue_script_and_stays_unpublishable(tmp_path, monkeypatch):
    """--skip-g0 (D-036): a script with dialogue, skipping G0 (G0 can now score dialogue, D-063) still runs all three
    layers of G1 and writes screenings, but g0_passed is always False -> G2 does not allow publishing."""
    import render_one

    from storyforge.comply import gate_script

    src = ROOT / "tests" / "fixtures" / "gems-script.json"  # HAS dialogue; the real G0 would be rejected
    out = tmp_path / "gems.mp4"
    work = tmp_path / "work"
    deps, _llm = _fake_g0(tmp_path, monkeypatch)
    monkeypatch.setattr(gate_script, "build_deps", lambda cfg=None: deps)
    monkeypatch.setattr(gate_script, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("G0 must not run with --skip-g0")))
    rc = render_one.main([str(src), "--stub-images", "--stub-voice", "--skip-g0", "--out", str(out), "--work-dir", str(work)])
    assert rc == 0 and out.exists()
    fmt, _ = _fmt_dims()
    st = json.loads((work / "gate_status.json").read_text(encoding="utf-8"))
    assert st["skip_g0"] is True and st["g0_passed"] is False and st["skip_gates"] is False
    assert st["g1_passed"][fmt] is True and st["g1_frame_passed"][fmt] is True
    recs = [json.loads(line) for line in (deps.log.screenings).read_text(encoding="utf-8").splitlines()]
    assert {r["lang"] for r in recs if r["gate"] == "G1"} == {"asset", "img"}
    assert not any(r["gate"] == "G0" for r in recs)
    fst = json.loads((work / "vi" / fmt / "gate_status.json").read_text(encoding="utf-8"))
    assert fst["g0_passed"] is False and fst["g1_passed"] is True and fst["skip_g0"] is True


def test_real_voice_with_bad_rhubarb_path_fails_before_work_dir(tmp_path, monkeypatch):
    """I3: real voice + gems -> check Rhubarb RIGHT AFTER load_settings, before the work dir and every step that costs money
    (sheet/pose/background/TTS). A wrongly configured path -> ConfigError; it must not reach TTS."""
    from storyforge.animate import lipsync
    from storyforge.core.config import ConfigError
    from storyforge.produce import pipeline

    def _bad(cfg_bin):
        raise ConfigError("rhubarb: RHUBARB_BIN points to x but there is no such file")

    monkeypatch.setattr(lipsync, "find_rhubarb", _bad)
    monkeypatch.setattr(pipeline.voice, "synthesize_sentences", lambda *a, **k: (_ for _ in ()).throw(AssertionError("TTS must not be called")))
    work = tmp_path / "w"
    opts = pipeline.RenderOptions(
        script_path=ROOT / "tests" / "fixtures" / "gems-script.json", stub_images=True, stub_voice=False, skip_gates=True,
        out=tmp_path / "x.mp4", work_dir=work,
    )
    with pytest.raises(ConfigError, match="RHUBARB_BIN"):
        pipeline.render_story(opts)
    assert not work.exists()


def test_gems_real_sheets_use_script_look(tmp_path, monkeypatch):
    """C2: the real gems branch passes `descriptions` = character_look(script, tale, c) to build_sheets,
    so the sheet (reference image) and the pose/mouths share one description. Stop right after build_sheets, costing nothing."""
    from storyforge.produce import gems_assets, pipeline
    from storyforge.produce.stubs import FakeGemsGen

    class _Stop(Exception):
        pass

    seen: dict = {}

    def fake_sheets(tale, chars_, spot, style, cfg, gen, **kw):
        seen.update(kw)
        raise _Stop()

    monkeypatch.setattr(pipeline.chars, "build_sheets", fake_sheets)
    monkeypatch.setattr(pipeline, "GeminiImageGen", lambda timeout_s: FakeGemsGen.__new__(FakeGemsGen))
    monkeypatch.setattr(pipeline, "build_llm", lambda cfg: object())
    monkeypatch.setattr(pipeline.lipsync, "find_rhubarb", lambda b: None)
    src = ROOT / "tests" / "fixtures" / "gems-script.json"
    opts = pipeline.RenderOptions(script_path=src, stub_images=False, stub_voice=True, skip_gates=True, out=tmp_path / "x.mp4", work_dir=tmp_path / "w")
    with pytest.raises(_Stop):
        pipeline.render_story(opts)
    from storyforge.core.config import load_tale
    from storyforge.ingest.script_parser import load_script

    script, tale = load_script(src), load_tale("little-red-riding-hood")
    assert seen["descriptions"] == {c: gems_assets.character_look(script, tale, c) for c in script.characters}
    assert "a girl in a red hooded scarf" in seen["descriptions"]["little-red"]


def test_render_one_returns_2_on_provider_error(tmp_path, monkeypatch):
    """I6: ProviderError/LipsyncError from the pipeline -> exit code 2 (like a config error), no traceback."""
    import render_one

    from storyforge.animate.lipsync import LipsyncError
    from storyforge.comply.models import ProviderError

    src = ROOT / "tests" / "fixtures" / "gems-script.json"
    argv = [str(src), "--stub-images", "--stub-voice", "--skip-gates", "--out", str(tmp_path / "x.mp4"), "--work-dir", str(tmp_path / "w")]
    monkeypatch.setattr(render_one, "render_story", lambda opts: (_ for _ in ()).throw(ProviderError("x")))
    assert render_one.main(argv) == 2
    monkeypatch.setattr(render_one, "render_story", lambda opts: (_ for _ in ()).throw(LipsyncError("y")))
    assert render_one.main(argv) == 2


def test_skip_g0_and_skip_gates_together_rejected(tmp_path, monkeypatch):
    """M8: two mutually exclusive flags are rejected at the very start of render_story, even before load_style."""
    import render_one

    from storyforge.core.config import ConfigError
    from storyforge.produce import pipeline

    monkeypatch.setattr(pipeline, "load_style", lambda: (_ for _ in ()).throw(AssertionError("must be blocked before load_style")))
    src = ROOT / "tests" / "fixtures" / "gems-script.json"
    with pytest.raises(ConfigError, match="skip-g0"):
        render_one.main([str(src), "--stub-images", "--stub-voice", "--skip-g0", "--skip-gates",
                         "--out", str(tmp_path / "x.mp4"), "--work-dir", str(tmp_path / "w")])


def test_gated_gems_asset_tier_blocks_flat_background_then_passes(tmp_path, monkeypatch):
    import functools

    import render_one

    from storyforge.produce import pipeline
    from storyforge.produce.stubs import FakeGemsGen

    deps, _llm = _fake_g0(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "FakeGemsGen", functools.partial(FakeGemsGen, flat_bg_for={2}))
    src = ROOT / "tests" / "fixtures" / "gems-narration.json"
    out, work = tmp_path / "gems.mp4", tmp_path / "work"
    rc = render_one.main([str(src), "--stub-images", "--stub-voice", "--out", str(out), "--work-dir", str(work)])
    assert rc == 0
    asset = [r for r in _screenings(deps) if r["lang"] == "asset"]
    assert asset[0]["verdict"] == "blocked"
    assert asset[0]["reasons"][0]["code"] == "asset_bg" and asset[0]["reasons"][0]["scene_idx"] == 2
    assert asset[-1]["verdict"] == "pass" and asset[-1]["attempt"] == 1
    fmt, _ = _fmt_dims()
    assert json.loads((work / "gate_status.json").read_text(encoding="utf-8"))["g1_passed"][fmt] is True


def _rig_colour_share(img: Image.Image, rgb: tuple[int, int, int], tol: int = 20, step: int = 4) -> float:
    """The share of points (sampled every `step` px) whose colour is within +-tol of `rgb`. The stub rig fill colour (colors[1]) differs from the stub background
    (colors[0]/[2] +- noise of 28, the same noise on all three channels) by > 60 on the R/G channels, so with tol 20 the background does not slip in: evidence
    that the character IS PRESENT in the frame, independent of camera/noise."""
    import numpy as np

    a = np.asarray(img.convert("RGB"))[::step, ::step].astype(int)
    return float((np.abs(a - np.array(rgb)).max(axis=2) < tol).mean())


def test_stub_render_gems_cutout_builds_assets_and_video(tmp_path, monkeypatch):
    import numpy as np
    import render_one

    from storyforge.animate import compose, layout
    from storyforge.core.config import load_animate, load_rig, load_style

    monkeypatch.setenv("KEEP_PUPPETS", "1")  # the test inspects puppets/02/...; the pipeline deletes them after compose by default
    src = ROOT / "tests" / "fixtures" / "gems-script.json"
    out = tmp_path / "gems.mp4"
    work = tmp_path / "work"
    rc = render_one.main([str(src), "--stub-images", "--stub-voice", "--skip-gates", "--out", str(out), "--work-dir", str(work)])
    assert rc == 0 and out.exists()
    fmt, (out_w, out_h) = _fmt_dims()
    a = work / "assets"
    assert (a / "scenes" / "little-red-riding-hood-97" / fmt / "bg_01.png").exists()
    assert Image.open(a / "chars" / "little-red-riding-hood" / "little-red" / "rig.png").mode == "RGBA"
    rj = json.loads((a / "chars" / "little-red-riding-hood" / "wolf" / "rig.json").read_text(encoding="utf-8"))
    assert rj["body"] == "quadruped" and "front_near_foot" in rj["keypoints"] and rj["mouth_width"] > 0
    assert all((a / "chars" / "little-red-riding-hood" / "wolf" / f"mouth_{k}.png").exists() for k in "ABCDEF")
    gj = json.loads((a / "scenes" / "little-red-riding-hood-97" / fmt / "bg_01.ground.json").read_text(encoding="utf-8"))
    assert gj["horizon_y"] == pytest.approx(0.45) and gj["bg_sha1"]
    assert not (ROOT / "assets" / "scenes" / "little-red-riding-hood-97").exists()  # stubs do not write into the repo
    tl = json.loads((work / "vi" / "timeline.json").read_text(encoding="utf-8"))
    assert [c["speaker"] for c in tl["cues"]][-1] == "grandma"
    # stage 3: lipsync -> compose each scene -> assemble the scene videos
    wl = work / "vi"
    mcj = json.loads((wl / "mouth_cues.json").read_text(encoding="utf-8"))
    assert mcj["stub"] is True
    mc = mcj["cues"]
    assert {c["char"] for c in mc} == {"wolf", "little-red", "grandma"} and all(c["viseme"] in "BCDEF" for c in mc)
    assert json.loads((wl / fmt / "gate_status.json").read_text(encoding="utf-8"))["lipsync_stub"] is True
    scenes_dir = wl / fmt / "scenes"
    assert sorted(p.name for p in scenes_dir.glob("*.mp4")) == ["01.mp4", "02.mp4", "03.mp4"]
    # rig -> puppet: an RGBA PNG sequence per character at rig.fps, a fixed box; compose only overlays the sequence (no mouth/enable)
    pup = wl / fmt / "puppets" / "02"
    assert sorted(p.name for p in pup.iterdir()) == ["little-red", "wolf"]
    rig_fps = load_rig().fps  # read from the real config, not hard-coded (the rig fps changed 12->25 in D-042 item 1, not D-041; D-041 is about the art prompt/mouth cache, unrelated to the rig fps)
    meta = json.loads((pup / "wolf" / "meta.json").read_text(encoding="utf-8"))
    assert meta["fps"] == rig_fps and meta["frames"] >= 12 and (pup / "wolf" / f"{meta['frames']:04d}.png").exists()
    with Image.open(pup / "wolf" / "0001.png") as im:
        assert im.mode == "RGBA" and im.size == (meta["w"], meta["h"])
    # the characters must be VISIBLE: the box inside the canvas, tall enough; the wolf (quadruped, near, entering from the right) in the LAST frame (back in place)
    # covers alpha > 1 % and the right edge of the stroke does not touch the canvas edge (height_mult 0.55; before that the wolf was longer than the frame and got cut off)
    canvas_w, _ = layout.canvas_size((out_w, out_h), load_animate().canvas_scale)
    assert 0 <= meta["x"] and meta["x"] + meta["w"] <= canvas_w and meta["h"] > 100
    with Image.open(pup / "wolf" / f"{meta['frames']:04d}.png") as im:
        alpha = np.asarray(im)[..., 3] > 0
    assert alpha.mean() > 0.01
    assert meta["x"] + int(np.argwhere(alpha.any(axis=0)).max()) < canvas_w - 2, "the wolf still overflows the right edge of the canvas"
    with Image.open(pup / "little-red" / "0001.png") as im:  # the girl is already standing from the first frame
        assert (np.asarray(im)[..., 3] > 0).mean() > 0.01
    # the middle frame of scene 2 (the real video): the stub rig fill colour (palette colors[1]) covers > 1 % of the frame, while the background (scaled to the
    # output size) gives 0; comparing pixels with the background cannot tell noise/camera apart. The wolf (near, entering from the right) is by then
    # at its resting place: the resting centre is clamped into the camera window so the tail is not cut by the frame edge; the right column of the frame has wolf strokes.
    pal = load_style().gems("gems-cutout").palette("warm-ochre")
    fill = tuple(int(pal.colors[1].lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    frame = Image.open(compose.extract_frame(scenes_dir / "02.mp4", probe_video(scenes_dir / "02.mp4")["duration"] / 2, tmp_path / "f02.png"))
    bg = Image.open(a / "scenes" / "little-red-riding-hood-97" / fmt / "bg_02.png").convert("RGB").resize((out_w, out_h))
    assert frame.size == (out_w, out_h)
    assert _rig_colour_share(bg, fill) == 0.0 and _rig_colour_share(frame, fill) > 0.01
    right_strip = frame.crop((out_w - 8, 0, out_w, out_h))  # 8 px against the right edge: no strokes (the wolf's tail does not overflow the frame)
    assert _rig_colour_share(right_strip, fill, step=1) == 0.0
    ftxt = (wl / fmt / "logs" / "scene-02.filter.txt").read_text(encoding="utf-8")
    assert ftxt.count("overlay=") == 3 and "enable=" not in ftxt
    rl = json.loads((wl / fmt / "render_log.json").read_text(encoding="utf-8"))
    assert rl["scene_videos"] and len(rl["scene_videos"]) == 3
    assert rl["ground_fallback"] == [] and rl["rig_fps"] == rig_fps
    ga = json.loads((work / "gems_assets.json").read_text(encoding="utf-8"))
    assert ga["rigs"]["wolf"]["body"] == "quadruped" and ga["ground"][fmt]["1"]["fallback"] is False
    info = probe_video(out)
    assert abs(info["duration"] - tl["total_s"]) < 0.25
    assert not (wl / fmt / "frames").exists()  # --skip-gates: there is no composited-frame layer


def test_gems_puppets_dir_removed_after_compose_unless_kept(tmp_path, monkeypatch):
    """Disk: the puppets/ PNG sequences are deleted after compose (default); KEEP_PUPPETS=1 keeps them (the test above checks the keep branch)."""
    import render_one

    monkeypatch.delenv("KEEP_PUPPETS", raising=False)
    src = ROOT / "tests" / "fixtures" / "gems-narration.json"
    work = tmp_path / "work"
    rc = render_one.main([str(src), "--stub-images", "--stub-voice", "--skip-gates", "--out", str(tmp_path / "g.mp4"), "--work-dir", str(work)])
    assert rc == 0
    fmt, _ = _fmt_dims()
    # B1 (review): before the right `fmt` was used, a hard-coded "vertical" here never matched the real directory once
    # default_formats changed to horizontal; the "not exists" assert was vacuously true (the directory never existed under
    # that name) and no longer guarded the cleanup. The scenes half below proves `fmt` is the directory that WAS
    # rendered (a real mp4 exists) before asserting that puppets/ under the SAME directory was deleted.
    assert sorted(p.name for p in (work / "vi" / fmt / "scenes").glob("*.mp4"))
    assert not (work / "vi" / fmt / "puppets").exists()


def test_bad_action_time_fails_before_any_puppet_frame(tmp_path, monkeypatch):
    """actions.at beyond the scene length (it passes the parser) -> scene_specs for EVERY scene runs before render_all: a ValueError
    fires before any PNG frame is drawn (no minutes spent drawing and then dying in the middle of the parallel run)."""
    from storyforge.animate import puppet_render
    from storyforge.produce import pipeline

    data = json.loads((ROOT / "tests" / "fixtures" / "gems-script.json").read_text(encoding="utf-8"))
    data["scenes"][2]["chars"][0]["actions"] = [{"at": 999.0, "do": "pointing"}]  # grandma (humanoid_robe, sitting)
    src = tmp_path / "bad.json"
    src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(puppet_render, "render_char", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no frame may be drawn")))
    work = tmp_path / "w"
    opts = pipeline.RenderOptions(script_path=src, stub_images=True, stub_voice=True, skip_gates=True, out=tmp_path / "x.mp4", work_dir=work)
    with pytest.raises(ValueError, match="exceeds"):
        pipeline.render_story(opts)
    fmt, _ = _fmt_dims()
    assert not (work / "vi" / fmt / "puppets").exists()

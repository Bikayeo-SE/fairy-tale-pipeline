"""G1 asset layer: local checks, regeneration with a note, the human queue, writing screenings."""

import json
from pathlib import Path

import pytest

from storyforge.comply import gate_assets
from storyforge.comply.ruleset import load_ruleset
from storyforge.comply.screenings import ScreeningLog
from storyforge.core.config import load_comply, load_images, load_style, load_tale
from storyforge.ingest.script_parser import load_script
from storyforge.produce import gems_assets
from storyforge.produce.stubs import FakeGemsGen, StubVision

FIX = Path("tests/fixtures/gems-script.json")


@pytest.fixture
def env(tmp_path):
    style = load_style()
    gems = style.gems("gems-cutout")
    script = load_script(FIX)
    palette = gems.palette(script.palette_key)
    return {
        "style": style.for_format("vertical"), "gems": gems, "palette": palette, "script": script,
        "tale": load_tale(script.slug), "cfg": load_images(), "q": tmp_path / "q",
        "scenes_root": tmp_path / "scenes", "chars_root": tmp_path / "chars",
        "log": ScreeningLog(tmp_path / "screenings"),
        "comply": load_comply().model_copy(update={"human_queue_dir": tmp_path / "q"}),
    }


def build(env, gen):
    vision = StubVision()
    bgs = gems_assets.build_backgrounds(env["script"], env["gems"], env["palette"], env["style"], env["cfg"], gen, env["scenes_root"], env["q"])
    rigs = gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, vision, env["chars_root"], env["q"])
    mouths = gems_assets.build_mouths(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, env["chars_root"], env["q"])
    deps = gate_assets.AssetGateDeps(
        log=env["log"], rs=load_ruleset(), cfg=env["comply"], gems=env["gems"], palette=env["palette"], images_cfg=env["cfg"],
        gen=gen, vision=vision, style=env["style"], scenes_root=env["scenes_root"], chars_root=env["chars_root"],
    )
    return bgs, rigs, mouths, deps


def test_clean_assets_pass_and_log_versions(env):
    gen = FakeGemsGen(env["palette"])
    bgs, rigs, mouths, deps = build(env, gen)
    out = gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    assert out.passed and out.attempts == 0
    recs = [json.loads(line) for line in (env["log"].screenings).read_text(encoding="utf-8").splitlines()]
    assert recs[-1]["gate"] == "G1" and recs[-1]["lang"] == "asset" and recs[-1]["verdict"] == "pass"
    assert recs[-1]["ruleset_version"] and recs[-1]["model_version"]["asset_check"].startswith("local_std")
    snap = recs[-1]["text_snapshot"]
    assert set(snap.keys()) == {
        "1", "2", "3",
        "little-red/rig", "wolf/rig", "grandma/rig",
        "little-red/mouth", "wolf/mouth", "grandma/mouth",
    }
    mv = recs[-1]["model_version"]["asset_check"]
    assert "q16" in mv and "m40" in mv and "-mouth0.02-0.6" in mv and "-kp12-gap0.3" in mv
    # rule 7: rig.yaml (the keypoint set, gap_pairs) decides check_rig -> the version + the file's sha1 go into model_version
    import hashlib
    import re

    from storyforge.core.config import CONFIG_DIR, load_rig

    rig_v = recs[-1]["model_version"]["rig"]
    assert re.fullmatch(r"v\d+-[0-9a-f]{8}", rig_v) and rig_v.startswith(f"v{load_rig().version}-")
    assert rig_v.endswith(hashlib.sha1((CONFIG_DIR / "rig.yaml").read_bytes()).hexdigest()[:8])
    # D-041: the wording of mouth_suffix (style.yaml) goes into model_version — editing the wording (banning fangs...) must change the
    # record, so it is not mixed up with old scoring (rule 7)
    mouth_v = recs[-1]["model_version"]["mouth_suffix"]
    assert mouth_v == hashlib.sha1(env["gems"].mouth_suffix.encode()).hexdigest()[:8]


def test_flat_background_regenerated_with_note_then_passes(env):
    gen = FakeGemsGen(env["palette"], flat_bg_for={2})
    bgs, rigs, mouths, deps = build(env, gen)
    out = gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    assert out.passed and out.attempts == 1
    assert out.history[0].verdict == "blocked" and out.history[0].reasons[0].code == "asset_bg"
    assert out.history[0].reasons[0].scene_idx == 2
    regen = [c for c in gen.calls if "Note:" in c.prompt]
    assert len(regen) == 1 and "flat background" in regen[0].prompt
    assert out.backgrounds[1].attempts == 2


def test_max_attempts_then_human_queue(env):
    class AlwaysFlat(FakeGemsGen):
        def generate(self, req):
            self.flat_bg_for = {2}
            req = type(req)(req.model, req.prompt.replace("Note:", "Remark:"), req.refs, req.aspect_ratio, req.size)
            return super().generate(req)

    gen = AlwaysFlat(env["palette"])
    bgs, rigs, mouths, deps = build(env, gen)
    out = gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    assert out.verdict == "human_queue" and out.attempts == env["gems"].asset_check.max_attempts
    q = json.loads(out.human_queue_path.read_text(encoding="utf-8"))
    assert q["reason"] == "gate_assets" and q["scenes"] == [2]


def test_provider_error_during_regen_is_logged_then_reraised(env, monkeypatch):
    """Minor: vision fails while regenerating a rig -> one record with verdict=error lang=asset, then ProviderError propagates."""
    from storyforge.comply.llm import FakeLLM
    from storyforge.comply.models import ProviderError

    gen = FakeGemsGen(env["palette"])
    bgs, rigs, mouths, deps = build(env, gen)
    monkeypatch.setattr(gate_assets.asset_check, "check_rig", lambda raw, rgba, kps, body, cfg: ["character touches the frame edge"] if "wolf" in str(raw) else [])

    def boom(prompt, schema, images):
        raise ProviderError("fake vision timeout")

    deps.vision = FakeLLM(boom)
    with pytest.raises(ProviderError, match="vision timeout"):
        gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    recs = [json.loads(line) for line in env["log"].screenings.read_text(encoding="utf-8").splitlines()]
    assert recs[-2]["verdict"] == "blocked"
    err = recs[-1]
    assert err["gate"] == "G1" and err["lang"] == "asset" and err["verdict"] == "error"
    assert err["reasons"][0]["code"] == "error" and "vision timeout" in err["reasons"][0]["detail"]
    assert err["ruleset_version"] and err["model_version"]["asset_check"]


# ---------------------------------------------------------------- C2: a background regenerated from the frame layer goes back through the asset layer


def _regen_kwargs(env, gen):
    return {
        "script": env["script"], "gems": env["gems"], "palette": env["palette"], "style": env["style"],
        "images_cfg": env["cfg"], "gen": gen, "scenes_root": env["scenes_root"],
    }


def test_frame_tier_regen_returns_scene_image_when_asset_check_passes(env):
    from storyforge.produce import pipeline

    gen = FakeGemsGen(env["palette"])
    gems_assets.build_backgrounds(env["script"], env["gems"], env["palette"], env["style"], env["cfg"], gen, env["scenes_root"], env["q"])
    n = len(gen.calls)
    out = pipeline._gems_regen_background(env["script"].scenes[1], "x", **_regen_kwargs(env, gen))
    assert out is not None and out.path.name == "bg_02.png" and out.idx == 2
    assert len(gen.calls) == n + 1 and "Note: x." in gen.calls[-1].prompt


def test_frame_tier_regen_returns_none_after_max_attempts_when_still_flat(env, caplog):
    from storyforge.produce import pipeline

    class AlwaysFlat(FakeGemsGen):
        def generate(self, req):
            self.flat_bg_for = {2}
            req = type(req)(req.model, req.prompt.replace("Note:", "Remark:"), req.refs, req.aspect_ratio, req.size)
            return super().generate(req)

    gen = AlwaysFlat(env["palette"])
    n = len(gen.calls)
    with caplog.at_level("WARNING"):
        out = pipeline._gems_regen_background(env["script"].scenes[1], "x", **_regen_kwargs(env, gen))
    assert out is None
    assert len(gen.calls) == n + env["gems"].asset_check.max_attempts
    assert "flat background" in gen.calls[-1].prompt  # the asset-layer reason is appended to the note
    assert "still flat" in caplog.text


def test_frame_tier_regen_returns_none_when_ladder_blocked(env):
    from storyforge.produce import pipeline

    gen = FakeGemsGen(env["palette"], block_if=lambda p: p.startswith("Background of scene 2:"))
    assert pipeline._gems_regen_background(env["script"].scenes[1], "x", **_regen_kwargs(env, gen)) is None


# ---------------------------------------------------------------- re-anchor before regenerating the image


def _rig_dir(env, char):
    return env["chars_root"] / env["script"].slug / char


def _fail_rig_n_times(monkeypatch, char, reasons, times):
    """A fake check_rig: returns `reasons` for `char` for the first `times` attempts, then comes back clean."""
    seen = {"n": 0}

    def check(raw, rgba, kps, body, cfg):
        if char in str(raw).replace("\\", "/").split("/"):
            seen["n"] += 1
            return list(reasons) if seen["n"] <= times else []
        return []

    monkeypatch.setattr(gate_assets.asset_check, "check_rig", check)
    return seen


ANCHOR_WHY = "keypoint nose outside alpha (±12px) - vision anchored it wrongly"
LIMB_WHY = "limb gap forearm_near/torso: only 0% clear < 30% - limb is fused to the torso and will tear when it moves"


def test_rig_failing_only_on_anchor_is_reanchored_not_regenerated(env, monkeypatch):
    """A good image that vision anchored wrongly -> ask vision again on the old image; do not pay for a new image."""
    gen = FakeGemsGen(env["palette"])
    bgs, rigs, mouths, deps = build(env, gen)
    _fail_rig_n_times(monkeypatch, "wolf", [ANCHOR_WHY], 1)
    n_gen, n_vis = len(gen.calls), len(deps.vision.calls)
    out = gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    assert out.passed and out.attempts == 1
    assert len(gen.calls) == n_gen  # no new image generated
    assert len(deps.vision.calls) == n_vis + 1  # only one re-anchoring request
    assert out.rigs["wolf"].raw_sha1 == rigs["wolf"].raw_sha1
    mm = json.loads((_rig_dir(env, "wolf") / "manifest.json").read_text(encoding="utf-8"))
    assert mm["rig"]["reanchored"] is True


def test_rig_failing_on_limb_gap_regenerates_the_image(env, monkeypatch):
    """A limb gap is a PICTURE defect that re-anchoring cannot fix -> regenerate the image as before, with a note giving the reason."""
    gen = FakeGemsGen(env["palette"])
    bgs, rigs, mouths, deps = build(env, gen)
    _fail_rig_n_times(monkeypatch, "wolf", [LIMB_WHY], 1)
    n_gen = len(gen.calls)
    out = gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    assert out.passed and out.attempts == 1
    assert len(gen.calls) == n_gen + 1 and "limb gap" in gen.calls[-1].prompt
    mm = json.loads((_rig_dir(env, "wolf") / "manifest.json").read_text(encoding="utf-8"))
    assert "reanchored" not in mm["rig"]


def test_rig_mixing_anchor_and_image_reasons_regenerates_the_image(env, monkeypatch):
    """A single image-type reason is enough to regenerate the image — re-anchoring cannot fix the drawing."""
    gen = FakeGemsGen(env["palette"])
    bgs, rigs, mouths, deps = build(env, gen)
    _fail_rig_n_times(monkeypatch, "wolf", [ANCHOR_WHY, LIMB_WHY], 1)
    n_gen = len(gen.calls)
    out = gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    assert out.passed and len(gen.calls) == n_gen + 1


def test_second_anchor_failure_escalates_to_a_new_image(env, monkeypatch):
    """Re-anchored once and the anchors are still off -> a new image; do not ask vision endlessly about the same broken image."""
    gen = FakeGemsGen(env["palette"])
    bgs, rigs, mouths, deps = build(env, gen)
    _fail_rig_n_times(monkeypatch, "wolf", [ANCHOR_WHY], 2)
    n_gen = len(gen.calls)
    out = gate_assets.run(env["script"], env["tale"], {}, bgs, rigs, mouths, deps)
    assert out.passed and out.attempts == 2
    assert len(gen.calls) == n_gen + 1  # attempt 1 re-anchors, only attempt 2 generates an image


def test_asset_model_version_records_anchor_version(env):
    """Rule 7: the screenings record must make the anchoring method that was used reproducible."""
    v = gate_assets._version(env["gems"])
    assert v["anchor_version"] == f"v{gems_assets.ANCHOR_VERSION}"


def test_bad_rig_reason_names_asset(env, monkeypatch):
    gen = FakeGemsGen(env["palette"])
    bgs, rigs, mouths, _deps = build(env, gen)
    monkeypatch.setattr(gate_assets.asset_check, "check_rig", lambda raw, rgba, kps, body, cfg: ["character touches the frame edge"] if "wolf" in str(raw) else [])
    s = gate_assets.screen_assets(bgs, rigs, mouths, env["gems"], load_ruleset(), 0)
    assert s.verdict == "blocked"
    assert [(r.code, r.scene_idx, r.rule) for r in s.reasons] == [("asset_rig", 0, "wolf/rig")]

"""gems_assets with FakeGemsGen: cache, escalation ladder, human review queue, gems sheets in a separate directory."""

import json

import pytest
from PIL import Image

from storyforge.comply.llm import FakeLLM
from storyforge.core.config import load_images, load_style, load_tale
from storyforge.ingest.script_parser import load_script
from storyforge.produce import chars, gems_assets, images
from storyforge.produce.gems_assets import (
    BG_PREFIX,
    MOUTH_PREFIX,
    RIG_PREFIX,
    SHEET_PREFIX,
)
from storyforge.produce.stubs import STUB_KEYPOINTS, FakeGemsGen, StubVision

ROOT_FIX = "tests/fixtures/gems-script.json"


@pytest.fixture
def env(tmp_path):
    style = load_style()
    gems = style.gems("gems-cutout")
    script = load_script(__import__("pathlib").Path(ROOT_FIX))
    return {
        "style": style.for_format("vertical"), "gems": gems, "palette": gems.palette(script.palette_key),
        "script": script, "cfg": load_images(), "tale": load_tale(script.slug),
        "scenes_root": tmp_path / "scenes", "chars_root": tmp_path / "chars", "q": tmp_path / "q",
    }


def test_background_prompt_has_prefix_palette_and_no_people(env):
    p = gems_assets.background_prompt(env["script"].scenes[0], env["gems"], env["palette"])
    assert p.startswith(f"{BG_PREFIX} 1: ")
    assert env["palette"].colors[0] in p and "NO people" in p and "{" not in p


def test_frame_description_lists_background_and_chars(env):
    """I2: the description for the composited-frame layer rubric = background + the characters present (id, pose, position); a frame with people is not compared with an empty background."""
    sc = env["script"].scenes[1]
    assert gems_assets.frame_description(sc) == (
        "a forest path, large tree trunks, early sun through the leaves; characters in frame: little-red (standing, left), wolf (leaning, right)"
    )
    empty = sc.model_copy(update={"chars": [], "background": "  empty background  "})
    assert gems_assets.frame_description(empty) == "empty background; characters in frame: no characters"


def test_backgrounds_generated_once_per_format_then_cached(env):
    gen = FakeGemsGen(env["palette"])
    bgs = gems_assets.build_backgrounds(env["script"], env["gems"], env["palette"], env["style"], env["cfg"], gen, env["scenes_root"], env["q"])
    assert [b.idx for b in bgs] == [1, 2, 3]
    assert bgs[0].path == env["scenes_root"] / env["script"].story_id / "vertical" / "bg_01.png"
    assert Image.open(bgs[0].path).size == (1080, 1920)
    m = json.loads((bgs[0].path.parent / "manifest.json").read_text(encoding="utf-8"))
    assert m["bg_1"]["ladder_step"] == 0 and m["bg_1"]["model"] == env["cfg"].models.asset
    n = len(gen.calls)
    gems_assets.build_backgrounds(env["script"], env["gems"], env["palette"], env["style"], env["cfg"], gen, env["scenes_root"], env["q"])
    assert len(gen.calls) == n  # cache
    horiz = load_style().for_format("horizontal")
    gems_assets.build_backgrounds(env["script"], env["gems"], env["palette"], horiz, env["cfg"], gen, env["scenes_root"], env["q"])
    assert len(gen.calls) == n + 3 and gen.calls[-1].aspect_ratio == "16:9"


def test_background_force_regenerates_with_note(env):
    gen = FakeGemsGen(env["palette"])
    gems_assets.build_backgrounds(env["script"], env["gems"], env["palette"], env["style"], env["cfg"], gen, env["scenes_root"], env["q"])
    bg = gems_assets.generate_background(env["script"].scenes[1], env["script"].story_id, env["gems"], env["palette"], env["style"], env["cfg"], gen, env["scenes_root"], force=True, note="the previous one was flat")
    assert bg.attempts == 2 and "Note: the previous one was flat" in gen.calls[-1].prompt


def test_background_ladder_exhausted_queues_human(env):
    gen = FakeGemsGen(env["palette"], block_if=lambda p: p.startswith(f"{BG_PREFIX} 2:"))
    with pytest.raises(images.ImagesNeedHuman) as ei:
        gems_assets.build_backgrounds(env["script"], env["gems"], env["palette"], env["style"], env["cfg"], gen, env["scenes_root"], env["q"])
    assert ei.value.scenes == [2]
    q = json.loads(next(env["q"].glob("*-images.json")).read_text(encoding="utf-8"))
    assert q["reason"] == "safety_ladder_exhausted" and "2" in q["image_prompts"]
    assert q["image_prompts"]["2"] == env["script"].scenes[1].background
    assert sum(1 for c in gen.calls if c.prompt.startswith(f"{BG_PREFIX} 2:")) == len(env["gems"].ladders.background)


def test_gems_sheets_use_gems_suffix_and_separate_dir(env, tmp_path):
    # I2: there is a textbook anchor image in style_refs_dir but the gems branch passes refs=() -> it is not sent
    d = tmp_path / "style"
    d.mkdir()
    Image.new("RGB", (8, 8)).save(d / "x.png")
    cfg = load_images().model_copy(update={"style_refs_dir": d})
    gen = FakeGemsGen(env["palette"])
    suffix = f"{env['gems'].style_text(env['palette'])} {env['gems'].sheet_suffix}"
    sheets = chars.build_sheets(env["tale"], ["little-red"], "#A6462E", env["style"], cfg, gen, suffix=suffix, subdir="gems", chars_root=env["chars_root"], refs=())
    p = sheets["little-red"].paths["front"]
    assert p.parent == env["chars_root"] / "little-red-riding-hood" / "gems"
    assert gen.calls[0].prompt.startswith(SHEET_PREFIX) and "gouache" in gen.calls[0].prompt
    assert "two-colour offset print" not in gen.calls[0].prompt
    assert gen.calls[0].refs == ()


def test_gems_sheets_are_prompted_from_script_look_like_rigs(env):
    """C2: the gems sheet is the reference image for rig/mouths. The rig uses the script's `look`, so the sheet
    must also use exactly that `look`, not the character_sheets of tales/*.yaml (a textbook description
    containing "(use the spot colour)"). The manifest records the description source for comparison."""
    gen = FakeGemsGen(env["palette"])
    suffix = f"{env['gems'].style_text(env['palette'])} {env['gems'].sheet_suffix}"
    script, tale = env["script"], env["tale"]
    descriptions = {c: gems_assets.character_look(script, tale, c) for c in script.characters}
    chars.build_sheets(tale, ["little-red"], "#A6462E", env["style"], env["cfg"], gen, suffix=suffix, subdir="gems", chars_root=env["chars_root"], refs=(), descriptions=descriptions)
    prompt = gen.calls[0].prompt
    assert "a girl in a red hooded scarf" in prompt and "(use the spot colour)" not in prompt
    m = json.loads((env["chars_root"] / "little-red-riding-hood" / "gems" / "manifest.json").read_text(encoding="utf-8"))
    assert m["little-red-front"]["description_source"] == "script.look"
    # descriptions not passed -> as before: tale.character_sheets, with the matching source recorded
    gen2 = FakeGemsGen(env["palette"])
    chars.build_sheets(tale, ["grandma"], "#A6462E", env["style"], env["cfg"], gen2, suffix=suffix, subdir="gems", chars_root=env["chars_root"], refs=())
    assert " ".join(tale.sheet_description("grandma").split()) in gen2.calls[0].prompt
    m = json.loads((env["chars_root"] / "little-red-riding-hood" / "gems" / "manifest.json").read_text(encoding="utf-8"))
    assert m["grandma-front"]["description_source"] == "tale.character_sheets"


def test_character_look_prefers_script_then_tale(env):
    assert gems_assets.character_look(env["script"], env["tale"], "little-red").startswith("a girl")
    sc = env["script"].model_copy(deep=True)
    sc.characters["little-red"].look = None
    assert gems_assets.character_look(sc, env["tale"], "little-red") == env["tale"].sheet_description("little-red")


def test_needed_chars_in_order_of_appearance(env):
    assert gems_assets.needed_chars(env["script"]) == ["little-red", "wolf", "grandma"]


def test_rig_generated_keyed_anchored_and_cached(env):
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    vision = StubVision()
    rigs = gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, vision, env["chars_root"], env["q"])
    assert set(rigs) == {"little-red", "wolf", "grandma"}
    r = rigs["wolf"]
    assert r.body == "quadruped" and r.path.name == "rig.png" and r.raw_path.name == "rig.raw.png"
    assert Image.open(r.path).mode == "RGBA"
    assert set(r.keypoints) == set(__import__("storyforge.core.config", fromlist=["load_rig"]).load_rig().bodies["quadruped"].keypoints)
    assert all(0 <= x <= 1 and 0 <= y <= 1 for x, y in r.keypoints.values()) and 0 < r.mouth_width <= 1
    meta = json.loads(r.meta_path.read_text(encoding="utf-8"))
    assert meta["body"] == "quadruped" and meta["raw_sha1"] == r.raw_sha1 and "keypoints" in meta
    assert any(p.startswith(f"{RIG_PREFIX} (quadruped)") for p in [c.prompt for c in gen.calls])
    assert len(vision.calls) == 3
    n = len(gen.calls)
    again = gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, vision, env["chars_root"], env["q"])
    assert len(gen.calls) == n and again["wolf"].raw_sha1 == r.raw_sha1  # cache


def _pt(p) -> dict:
    """One joint in the form the model returns since D-039: an object with named axes."""
    return {"x": p[0], "y": p[1]}


def test_rig_schema_names_axes_per_joint():
    """D-039: a "2-number array" schema made the model return [y, x] for some joints; ask with an {x, y} object instead."""
    s = gems_assets.rig_schema(["nose", "hip"])
    joint = s["properties"]["keypoints"]["properties"]["nose"]
    assert joint["type"] == "object" and set(joint["properties"]) == {"x", "y"}
    assert sorted(joint["required"]) == ["x", "y"]
    assert all(joint["properties"][ax]["type"] == "number" for ax in ("x", "y"))
    assert s["properties"]["keypoints"]["required"] == ["nose", "hip"]
    assert s["properties"]["mouth_center"] == joint  # the mouth anchor also has named axes
    assert s["properties"]["mouth_width"]["type"] == "number"


def test_rig_anchor_missing_keypoint_fails_closed(env, tmp_path):
    from storyforge.comply.models import ProviderError

    raw = tmp_path / "rig.raw.png"
    Image.new("RGB", (100, 200), (255, 0, 255)).save(raw)
    kps = ["a", "b"]
    v = FakeLLM(lambda p, s, i: {"keypoints": {"a": _pt((10, 20))}, "mouth_center": _pt((5, 5)), "mouth_width": 3})
    with pytest.raises(ProviderError, match="keypoint"):
        gems_assets.rig_anchor(v, raw, "humanoid", kps)
    v = FakeLLM(lambda p, s, i: {"keypoints": {"a": _pt((10, 20)), "b": _pt((150, 20))}, "mouth_center": _pt((5, 5)), "mouth_width": 3})
    with pytest.raises(ProviderError, match="out of frame"):
        gems_assets.rig_anchor(v, raw, "humanoid", kps)
    # a joint missing an axis entirely -> a corrupt response, still fail closed
    v = FakeLLM(lambda p, s, i: {"keypoints": {"a": {"x": 10}, "b": _pt((50, 100))}, "mouth_center": _pt((5, 5)), "mouth_width": 3})
    with pytest.raises(ProviderError, match="corrupt"):
        gems_assets.rig_anchor(v, raw, "humanoid", kps)
    v = FakeLLM(lambda p, s, i: {"keypoints": {"a": _pt((10, 20)), "b": _pt((50, 100))}, "mouth_center": _pt((5, 5)), "mouth_width": 3})
    kp, mc, mw = gems_assets.rig_anchor(v, raw, "humanoid", kps)
    assert kp["b"] == pytest.approx((0.5, 0.5)) and mc == pytest.approx((0.05, 0.025)) and mw == pytest.approx(0.03)


def test_rig_ladder_exhausted_queues_human_with_asset_name(env):
    gen = FakeGemsGen(env["palette"], env["gems"].key_color, block_if=lambda p: p.startswith(RIG_PREFIX) and "(quadruped)" in p)
    with pytest.raises(images.ImagesNeedHuman) as ei:
        gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, StubVision(), env["chars_root"], env["q"])
    assert ei.value.assets == ["wolf/rig"]
    assert sum(1 for c in gen.calls if "(quadruped)" in c.prompt) == len(env["gems"].ladders.rig)


def test_rig_write_is_atomic_when_vision_fails(env):
    from storyforge.comply.models import ProviderError

    gen = FakeGemsGen(env["palette"], env["gems"].key_color)

    class Bad:
        model = "bad"

        def generate_json(self, *a, **k):
            raise ProviderError("vision died")

    args = ("little-red", "humanoid", "x", (), env["script"].slug, env["gems"], env["palette"], env["cfg"], gen)
    with pytest.raises(ProviderError):
        gems_assets.generate_rig(*args, Bad(), env["chars_root"])
    d = env["chars_root"] / env["script"].slug / "little-red"
    assert not (d / "rig.png").exists() and not (d / "rig.raw.png").exists() and not list(d.glob("*.tmp.png"))
    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8")) if (d / "manifest.json").exists() else {}
    assert "rig" not in manifest and not (d / "rig.json").exists()
    # next time (vision working) everything is regenerated, with no cache hit on the half-done one
    n = len(gen.calls)
    r = gems_assets.generate_rig(*args, StubVision(), env["chars_root"])
    assert r is not None and len(gen.calls) == n + 1 and (d / "rig.png").exists() and (d / "rig.json").exists()
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert m["rig"]["raw_sha1"] == r.raw_sha1 == json.loads((d / "rig.json").read_text(encoding="utf-8"))["raw_sha1"]


def test_rig_force_regen_clears_stale_meta_before_vision_fails(env):
    """I1: the old meta/manifest are deleted BEFORE generating; if vision fails midway there is no "old image + old anchor"
    pair left that matches the cache; the old image is still on disk (os.replace has not run) but load_rig_asset must return None."""
    from storyforge.comply.models import ProviderError

    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    ok = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    d = root / slug / "little-red"
    assert ok is not None and (d / "rig.json").exists() and "rig" in json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    old_raw, old_png = (d / "rig.raw.png").read_bytes(), (d / "rig.png").read_bytes()

    class Bad:
        model = "bad"

        def generate_json(self, *a, **k):
            raise ProviderError("vision died")

    with pytest.raises(ProviderError):
        gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, Bad(), root, force=True)
    assert not (d / "rig.json").exists()
    assert "rig" not in json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert not list(d.glob("*.tmp.png"))
    assert (d / "rig.raw.png").read_bytes() == old_raw and (d / "rig.png").read_bytes() == old_png  # os.replace has not run
    assert gems_assets.load_rig_asset("little-red", "humanoid", root, slug) is None


def test_rig_cache_rejects_raw_replaced_or_body_changed(env):
    """I1(b): the raw is changed behind our back (different sha) -> the old anchor is NOT accepted. If the image on disk is still readable it is
    re-anchored on exactly that image (cheaper than a new image, and G1 still scores the real picture); a meta body that differs from the script's body
    -> the cache is not accepted."""
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    vision = StubVision()
    slug, root = env["script"].slug, env["chars_root"]
    first = gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, vision, root, env["q"])["little-red"]
    n = len(gen.calls)
    raw = root / slug / "little-red" / "rig.raw.png"
    Image.new("RGB", (64, 64), (255, 0, 255)).save(raw)
    tampered = gems_assets._sha1_8(raw)
    assert tampered != first.raw_sha1
    again = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, vision, root)
    # re-anchored on the image currently on disk: the sha in the meta is always the sha of the real image, never the old sha
    assert len(gen.calls) == n and again.raw_sha1 == tampered == gems_assets._sha1_8(raw)
    assert json.loads(again.meta_path.read_text(encoding="utf-8"))["raw_sha1"] == tampered
    assert gems_assets.load_rig_asset("little-red", "bird", root, slug) is None  # a different body
    cached = gems_assets.load_rig_asset("little-red", "humanoid", root, slug)
    assert cached is not None and cached.raw_sha1 == again.raw_sha1 and cached.keypoints == again.keypoints
    assert gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, vision, root).raw_sha1 == again.raw_sha1
    assert len(gen.calls) == n  # sha matches again -> cache

    raw.write_bytes(b"not a png at all")  # the image is wholly corrupt -> it cannot be re-anchored, generate a new image
    fresh = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, vision, root)
    assert len(gen.calls) == n + 1 and fresh.raw_sha1 == gems_assets._sha1_8(raw)


def test_mouths_split_into_six_sprites(env):
    gen = FakeGemsGen(env["palette"])
    mouths = gems_assets.build_mouths(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, env["chars_root"], env["q"])
    assert set(mouths) == {"little-red", "grandma", "wolf"}
    m = mouths["little-red"]
    assert list(m.cells) == ["A", "B", "C", "D", "E", "F"]
    assert m.cells["A"] == env["chars_root"] / "little-red-riding-hood" / "little-red" / "mouth_A.png"
    assert Image.open(m.cells["A"]).mode == "RGBA"
    assert gen.calls[0].prompt.startswith(MOUTH_PREFIX)
    n = len(gen.calls)
    gems_assets.build_mouths(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, env["chars_root"], env["q"])
    assert len(gen.calls) == n


def test_mouth_prompt_bans_fangs_not_bare_teeth(env):
    """D-041 (fifth real render): the old prompt asked outright for "teeth" in the list of things to draw, so the wolf (a fierce animal)
    was drawn with sharp fangs, and the frame-layer G1 blocked `vlm_defect/image_prompt_hard_block: fangs_drool` in scene 3
    (`assets/chars/little-red-riding-hood/wolf/mouth_C.png`, `mouth_E.png`). The rubric was right and the prompt was wrong: the new
    prompt no longer lists "teeth" as something to draw, and forbids fangs/drool/blood outright, even for a fierce animal."""
    p = gems_assets.mouth_prompt("a big wolf, grey fur", env["gems"], env["palette"])
    assert "NO fangs" in p and "NO bared sharp teeth" in p and "NO drool" in p and "NO blood" in p
    assert "even for a fierce animal character" in p
    assert "lips, teeth, tongue" not in p  # the sentence listing "draw teeth" from the old prompt has been removed
    # the rest of the mouth-shapes sheet (6 cells, 2x3, order, magenta background, no frames/text/numbers) is unchanged
    assert "EXACTLY 6 cells, 2 rows x 3 columns" in p
    assert "A closed, B slightly open, C medium open, D round, E wide open, F pressed" in p
    assert "flat magenta #FF00FF" in p and "no cell frames, no text, no numbers" in p
    assert "NO eyes, NO nose, NO hair, NO whole face" in p


def test_mouth_ladder_second_rung_reinforces_no_fangs(env):
    """The mouth safety ladder does not just simplify: the second step must repeat the fang ban, because
    the reason for the block (fangs_drool) is content, not level of detail."""
    assert "fangs" in env["gems"].ladders.mouth[1]


def test_mouth_cache_invalidated_by_changed_prompt_sha1(env, caplog):
    """Editing the wording in mouth_suffix (as in D-041) must make the mouth cache miss by itself, like
    ANCHOR_VERSION for rigs, without deleting the assets/chars directory by hand. An unchanged prompt is still a cache hit."""
    import logging

    gen = FakeGemsGen(env["palette"])
    slug, root = env["script"].slug, env["chars_root"]
    look = gems_assets.character_look(env["script"], env["tale"], "little-red")
    m = gems_assets.generate_mouths("little-red", look, (), slug, env["gems"], env["palette"], env["cfg"], gen, root)
    d = root / slug / "little-red"
    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["mouth"]["prompt_sha1"]
    n = len(gen.calls)

    again = gems_assets.generate_mouths("little-red", look, (), slug, env["gems"], env["palette"], env["cfg"], gen, root)
    assert len(gen.calls) == n and again.attempts == m.attempts  # prompt unchanged -> cache hit

    manifest["mouth"]["prompt_sha1"] = "deadbeef"  # simulate that mouth_suffix was just edited
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        fresh = gems_assets.generate_mouths("little-red", look, (), slug, env["gems"], env["palette"], env["cfg"], gen, root)
    assert len(gen.calls) == n + 1  # prompt_sha1 differs -> cache miss, regenerate
    assert "prompt_sha1" in caplog.text
    manifest2 = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    # force=False -> attempts restart from 0 when the cache misses (same convention as rigs when anchor_version differs)
    assert manifest2["mouth"]["prompt_sha1"] not in ("deadbeef", "") and fresh.attempts == 1


def test_rig_cache_rejects_stale_keypoint_set(env, caplog):
    """rig.yaml changes its keypoint set after rig.json was written -> cache miss + a warning (vision re-anchors the new set
    on the old image), not a KeyError in check_rig/build_puppet."""
    import logging

    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    r = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    meta = json.loads(r.meta_path.read_text(encoding="utf-8"))
    meta["keypoints"].pop("wrist_l")
    r.meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert gems_assets.load_rig_asset("little-red", "humanoid", root, slug) is None
    assert "keypoint" in caplog.text
    meta["keypoints"]["wrist_l"] = [0.5, 0.5]
    meta["keypoints"]["extra_kp"] = [0.5, 0.5]  # an extra one is also a set mismatch
    r.meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert gems_assets.load_rig_asset("little-red", "humanoid", root, slug) is None
    n = len(gen.calls)
    again = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    # the keypoint set is complete again per rig.yaml, taken from the old image itself; no new image needed
    assert len(gen.calls) == n and set(again.keypoints) == set(r.keypoints) and again.raw_sha1 == r.raw_sha1


def test_rig_anchor_clamps_slight_overshoot_but_rejects_far(tmp_path):
    """Vision returns coordinates 1-2 % outside the frame (a stroke edge touching the border) -> clamp to [0, 1]; farther -> ProviderError."""
    from storyforge.comply.models import ProviderError

    raw = tmp_path / "rig.raw.png"
    Image.new("RGB", (100, 200), (255, 0, 255)).save(raw)
    kps = ["a", "b"]

    def ans(a, b, mc=(5, 5), mw=3):
        return FakeLLM(lambda p, s, i: {"keypoints": {"a": _pt(a), "b": _pt(b)}, "mouth_center": _pt(mc), "mouth_width": mw})

    kp, _, mw = gems_assets.rig_anchor(ans((-1, 20), (101.5, 203)), raw, "humanoid", kps)  # -1 %, +1.5 %
    assert kp["a"] == (0.0, pytest.approx(0.1)) and kp["b"] == (1.0, 1.0) and mw == pytest.approx(0.03)
    _, mc, _ = gems_assets.rig_anchor(ans((10, 20), (50, 100), mc=(-1.5, 202)), raw, "humanoid", kps)
    assert mc == (0.0, 1.0)
    with pytest.raises(ProviderError, match="out of frame"):
        gems_assets.rig_anchor(ans((-3, 20), (50, 100)), raw, "humanoid", kps)  # -3 % > the 2 % band
    with pytest.raises(ProviderError, match="out of frame"):
        gems_assets.rig_anchor(ans((10, 20), (50, 205)), raw, "humanoid", kps)  # +2.5 %
    # already normalised with one value of 1.01 -> clamp, do NOT treat it as pixels and divide by the image size
    kp, mc, mw = gems_assets.rig_anchor(ans((0.1, 0.2), (1.01, 0.5), mc=(0.5, 0.5), mw=0.05), raw, "humanoid", kps)
    assert kp["b"] == (1.0, 0.5) and kp["a"] == (0.1, 0.2) and mc == (0.5, 0.5) and mw == 0.05


def _anchor_px(raw, body: str, pts: dict[str, tuple[float, float]]) -> dict[str, tuple[float, float]]:
    """Ask for the anchor with exactly the keypoint set of `body`, in PIXEL coordinates like the real model; returns the normalised keypoints."""
    kps = list(STUB_KEYPOINTS[body])
    v = FakeLLM(lambda p, s, i: {
        "keypoints": {k: _pt(pts[k]) for k in kps}, "mouth_center": _pt((53, 32)), "mouth_width": 6,
    })
    return gems_assets.rig_anchor(v, raw, body, kps)[0]


def _px(body: str, w: int, h: int) -> dict[str, tuple[float, float]]:
    return {k: (x * w, y * h) for k, (x, y) in STUB_KEYPOINTS[body].items()}


def test_rig_anchor_enforces_near_layer_in_right_half(tmp_path):
    """D-040: near/far is the LAYER ORDER, derived from geometry: `_l` must be in the RIGHT half of the image. If the model assigns it the other way round,
    `rig_anchor` swaps the WHOLE limb chain, not only the deciding joint."""
    raw = tmp_path / "rig.raw.png"
    Image.new("RGB", (100, 200), (255, 0, 255)).save(raw)
    px = _px("humanoid", 100, 200)

    kp = _anchor_px(raw, "humanoid", px)  # already follows the convention -> no swap
    assert kp["shoulder_l"][0] > kp["shoulder_r"][0]
    assert kp["elbow_l"][0] == pytest.approx(0.70) and kp["wrist_l"][0] == pytest.approx(0.78)

    bad = dict(px)  # the model assigned the whole arm chain the wrong way round (a drawing seen straight on: both shoulders are equally far from the camera)
    for s in ("shoulder", "elbow", "wrist"):
        bad[f"{s}_l"], bad[f"{s}_r"] = px[f"{s}_r"], px[f"{s}_l"]
    kp = _anchor_px(raw, "humanoid", bad)
    assert kp["shoulder_l"][0] > kp["shoulder_r"][0]
    assert kp["elbow_l"][0] == pytest.approx(0.70) and kp["wrist_l"][0] == pytest.approx(0.78)
    assert kp["elbow_r"][0] == pytest.approx(0.30) and kp["wrist_r"][0] == pytest.approx(0.22)
    assert kp["knee_l"][0] > kp["knee_r"][0]  # the leg chain was already right -> left untouched

    bad = dict(px)  # leg chain reversed, arm chain right -> only the knees + ankles are swapped
    for s in ("knee", "ankle"):
        bad[f"{s}_l"], bad[f"{s}_r"] = px[f"{s}_r"], px[f"{s}_l"]
    kp = _anchor_px(raw, "humanoid", bad)
    assert kp["knee_l"][0] == pytest.approx(0.58) and kp["ankle_l"][0] == pytest.approx(0.60)
    assert kp["shoulder_l"][0] == pytest.approx(0.56)


def test_rig_anchor_near_far_handles_bodies_without_those_pairs(tmp_path):
    """humanoid_robe has no knee/ankle (the skirt is one piece) and quadruped/bird have no `_l`/`_r` pair:
    there must be no KeyError and nothing may change."""
    raw = tmp_path / "rig.raw.png"
    Image.new("RGB", (100, 200), (255, 0, 255)).save(raw)

    px = _px("humanoid_robe", 100, 200)
    bad = dict(px)
    for s in ("shoulder", "elbow", "wrist"):
        bad[f"{s}_l"], bad[f"{s}_r"] = px[f"{s}_r"], px[f"{s}_l"]
    kp = _anchor_px(raw, "humanoid_robe", bad)
    assert kp["shoulder_l"][0] == pytest.approx(0.56) and kp["wrist_l"][0] == pytest.approx(0.78)
    assert kp["foot_near"][0] == pytest.approx(0.56) and "knee_l" not in kp

    kp = _anchor_px(raw, "quadruped", _px("quadruped", 100, 200))
    assert kp == {k: pytest.approx(v) for k, v in STUB_KEYPOINTS["quadruped"].items()}


def test_rig_anchor_prompt_and_rig_prompt_wording(env):
    p = gems_assets.rig_anchor_prompt(1024, 768, "quadruped", ["nose", "hip"])
    assert "(quadruped)" in p and "body=" not in p and "nose = tip of the nose" in p
    # D-039: state the axis directions and return each joint as {"x": ..., "y": ...}, no more "[x, y]"
    assert "TOP-LEFT CORNER" in p and "0 <= x < 1024" in p and "0 <= y < 768" in p
    assert '"x"' in p and '"y"' in p and "[x, y]" not in p
    assert "EXACTLY on the centre of that joint" in p
    # D-040: paired joints are asked for by IMAGE HALF; "near/far from the camera" cannot be answered for a drawing seen straight on
    h = gems_assets.rig_anchor_prompt(512, 512, "humanoid", ["shoulder_l", "shoulder_r", "knee_l", "ankle_r"])
    assert "shoulder_l = shoulder in the RIGHT HALF of the image" in h and "shoulder_r = shoulder in the LEFT HALF of the image" in h
    assert "knee_l = knee in the RIGHT HALF of the image" in h and "ankle_r = ankle in the LEFT HALF of the image" in h
    assert "camera" not in h
    assert env["gems"].rig_suffix in gems_assets.rig_prompt("x", "bird", env["gems"], env["palette"])


def test_rig_pose_prompt_demands_limbs_clear_of_torso(env):
    """Group 2 of the real render: `ba` (grandmother) / `little-red` were drawn with arms hanging against the torso -> limb gap 0 %."""
    p = gems_assets.rig_prompt("a girl", "humanoid", env["gems"], env["palette"])
    assert "CLEARLY AWAY from the torso" in p and "empty background" in p
    # the ladder has a step that restates the limb-separation requirement before the abstraction step
    assert any("separated" in step and "body" in step for step in env["gems"].ladders.rig[1:-1])


def test_rig_meta_records_anchor_version_and_old_cache_misses(env, caplog):
    """Changing the anchor prompt/schema -> ANCHOR_VERSION goes up -> old rigs miss the cache by themselves, no manual deletion."""
    import logging

    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    r = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    meta = json.loads(r.meta_path.read_text(encoding="utf-8"))
    assert meta["anchor_version"] == gems_assets.ANCHOR_VERSION
    mm = json.loads((root / slug / "little-red" / "manifest.json").read_text(encoding="utf-8"))
    assert mm["rig"]["anchor_version"] == gems_assets.ANCHOR_VERSION
    assert gems_assets.load_rig_asset("little-red", "humanoid", root, slug) is not None
    meta["anchor_version"] = gems_assets.ANCHOR_VERSION - 1
    r.meta_path.write_text(json.dumps(meta), encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert gems_assets.load_rig_asset("little-red", "humanoid", root, slug) is None
    assert "anchor_version" in caplog.text
    meta.pop("anchor_version")  # an old-generation rig.json (without the key) is also a cache miss
    r.meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert gems_assets.load_rig_asset("little-red", "humanoid", root, slug) is None


def test_reanchor_rig_reuses_existing_raw_without_new_image(env):
    """Wrong anchor but a good image -> ask vision again on `rig.raw.png` itself; ImageGen is not called, raw_sha1 does not change."""
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    r = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    n_gen = len(gen.calls)
    raw_before, png_before = r.raw_path.read_bytes(), r.path.read_bytes()

    v = StubVision()
    again = gems_assets.reanchor_rig("little-red", "humanoid", slug, v, root)
    assert again is not None and len(v.calls) == 1
    assert len(gen.calls) == n_gen  # do NOT pay for a new image
    assert again.raw_sha1 == r.raw_sha1
    assert again.raw_path.read_bytes() == raw_before and again.path.read_bytes() == png_before
    assert again.attempts == r.attempts + 1 and again.keypoints == r.keypoints
    meta = json.loads(again.meta_path.read_text(encoding="utf-8"))
    assert meta["raw_sha1"] == r.raw_sha1 and meta["anchor_version"] == gems_assets.ANCHOR_VERSION
    mm = json.loads((root / slug / "little-red" / "manifest.json").read_text(encoding="utf-8"))
    assert mm["rig"]["reanchored"] is True and mm["rig"]["attempts"] == r.attempts + 1
    assert mm["rig"]["prompt"] and mm["rig"]["raw_sha1"] == r.raw_sha1  # keep the trace of the original image
    assert gems_assets.load_rig_asset("little-red", "humanoid", root, slug) is not None


class NoImageGen:
    """Fake ImageGen: every image generation is wasted money when the old image is still usable."""

    def generate(self, req):
        raise AssertionError(f"must not generate a new image, only re-anchor: {req.prompt[:40]!r}")


def _stale_rigs(env, gen, change) -> dict:
    """Build real rigs, then make rig.json stale according to `change`; returns each character's raw sha1."""
    rigs = gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], gen, StubVision(), env["chars_root"], env["q"])
    for r in rigs.values():
        meta = json.loads(r.meta_path.read_text(encoding="utf-8"))
        change(meta)
        r.meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return {c: r.raw_sha1 for c, r in rigs.items()}


def test_stale_anchor_version_is_reanchored_not_repainted(env):
    """A stale ANCHORING METHOD does not spoil the picture: re-anchor the old image, do not pay for 4 new images."""
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    sha = _stale_rigs(env, gen, lambda m: m.__setitem__("anchor_version", 1))
    again = gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], NoImageGen(), StubVision(), env["chars_root"], env["q"])
    assert set(again) == set(sha)
    for char, r in again.items():
        assert r.raw_sha1 == sha[char]
        assert json.loads(r.meta_path.read_text(encoding="utf-8"))["anchor_version"] == gems_assets.ANCHOR_VERSION
    # once re-anchored, next time it is a real cache hit and vision is not asked again
    v = StubVision()
    gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], NoImageGen(), v, env["chars_root"], env["q"])
    assert v.calls == []


def test_stale_keypoint_set_is_reanchored_not_repainted(env):
    """rig.yaml changes its keypoint set -> ask vision for the new set on the old image; no new image needed either."""
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    sha = _stale_rigs(env, gen, lambda m: m["keypoints"].pop(next(iter(m["keypoints"]))))
    again = gems_assets.build_rigs(env["script"], env["tale"], {}, env["gems"], env["palette"], env["cfg"], NoImageGen(), StubVision(), env["chars_root"], env["q"])
    from storyforge.core.config import load_rig

    for char, r in again.items():
        assert r.raw_sha1 == sha[char]
        assert set(r.keypoints) == set(load_rig().bodies[r.body].keypoints)


def test_force_still_pays_for_a_new_image(env):
    """The gate asks for a DIFFERENT PICTURE (limb gap, touching the edge, ...) -> force=True still goes up the ladder as before."""
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    args = ("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen)
    gems_assets.generate_rig(*args, StubVision(), root)
    n = len(gen.calls)
    r = gems_assets.generate_rig(*args, StubVision(), root, force=True, note="limb gap")
    assert len(gen.calls) == n + 1 and "Note: limb gap" in gen.calls[-1].prompt
    assert json.loads(r.meta_path.read_text(encoding="utf-8"))["anchor_version"] == gems_assets.ANCHOR_VERSION


def test_no_raw_on_disk_still_generates(env):
    """No image yet (or the image was deleted) -> generate as before, there is no shortcut."""
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    args = ("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen)
    r = gems_assets.generate_rig(*args, StubVision(), root)
    assert len(gen.calls) == 1
    r.raw_path.unlink()
    again = gems_assets.generate_rig(*args, StubVision(), root)
    assert len(gen.calls) == 2 and again is not None and again.raw_path.exists()


def test_reanchor_during_generate_fails_closed_without_buying_an_image(env):
    """Vision fails while re-anchoring -> ProviderError propagates; it must NOT silently fall through to buying a new image."""
    from storyforge.comply.models import ProviderError

    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    args = ("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen)
    r = gems_assets.generate_rig(*args, StubVision(), root)
    meta = json.loads(r.meta_path.read_text(encoding="utf-8"))
    meta["anchor_version"] = 1
    r.meta_path.write_text(json.dumps(meta), encoding="utf-8")

    class Bad:
        model = "bad"

        def generate_json(self, *a, **k):
            raise ProviderError("vision died")

    n = len(gen.calls)
    with pytest.raises(ProviderError):
        gems_assets.generate_rig(*args, Bad(), root)
    assert len(gen.calls) == n


def test_body_change_does_not_reuse_the_old_drawing(env):
    """If the body changes, the PICTURE itself is wrong (the pose depends on the body); re-anchoring the old image is meaningless."""
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    assert gems_assets.reanchor_rig("little-red", "bird", slug, StubVision(), root) is None
    n = len(gen.calls)
    r = gems_assets.generate_rig("little-red", "bird", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    assert len(gen.calls) == n + 1 and r.body == "bird"


def test_reanchor_rig_without_raw_returns_none(env, tmp_path):
    """No image yet (or rig.json is gone) -> None so the caller generates an image; if rig.json is gone but the raw remains it can be re-anchored."""
    assert gems_assets.reanchor_rig("little-red", "humanoid", env["script"].slug, StubVision(), tmp_path / "empty") is None
    gen = FakeGemsGen(env["palette"], env["gems"].key_color)
    slug, root = env["script"].slug, env["chars_root"]
    r = gems_assets.generate_rig("little-red", "humanoid", "a girl", (), slug, env["gems"], env["palette"], env["cfg"], gen, StubVision(), root)
    r.meta_path.unlink()
    again = gems_assets.reanchor_rig("little-red", "humanoid", slug, StubVision(), root)
    assert again is not None and again.meta_path.exists() and again.raw_sha1 == r.raw_sha1
    r.raw_path.unlink()
    assert gems_assets.reanchor_rig("little-red", "humanoid", slug, StubVision(), root) is None

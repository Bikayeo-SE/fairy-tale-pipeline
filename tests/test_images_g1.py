"""chars.py / images.py / gate_image.py with a fake ImageGen + LLM — no API needed."""

import json
from pathlib import Path

import pytest
from PIL import Image

from storyforge.comply import gate_image
from storyforge.comply.llm import FakeLLM
from storyforge.comply.models import ProviderError, ProviderResult
from storyforge.comply.ruleset import load_ruleset
from storyforge.comply.screenings import ScreeningLog
from storyforge.core.config import load_comply, load_images, load_style, load_tale
from storyforge.ingest.script_parser import load_script
from storyforge.produce import chars, images
from storyforge.produce.imagegen import FakeImageGen, SafetyBlocked

ROOT = Path(__file__).resolve().parents[1]
STYLE = load_style()


@pytest.fixture
def cfg(tmp_path):
    """images.yaml, but with the cache pointed into tmp so the real assets/ is not touched."""
    base = load_images()
    return base.model_copy(update={
        "chars_dir": tmp_path / "chars", "scenes_dir": tmp_path / "scenes",
        "style_refs_dir": tmp_path / "style",
    })


@pytest.fixture
def red():
    return load_script(ROOT / "examples" / "little-red-riding-hood.json"), load_tale("little-red-riding-hood")


# ---------------------------------------------------------------- chars


def test_sheets_generated_once_then_cached(red, cfg):
    script, tale = red
    gen = FakeImageGen()
    sheets = chars.build_sheets(tale, script.characters, script.spot_color, STYLE, cfg, gen)
    assert set(sheets) == set(script.characters)
    n_views = len(cfg.views)
    assert len(gen.calls) == len(script.characters) * n_views
    assert all(len(s.refs) == n_views and all(p.exists() for p in s.refs) for s in sheets.values())
    # prompt: description + viewing angle + a style suffix carrying the spot colour
    assert "red hooded scarf" in gen.calls[0].prompt and script.spot_color in gen.calls[0].prompt
    assert gen.calls[0].model == cfg.models.character_sheet and gen.calls[0].size == "2K"

    gen2 = FakeImageGen()
    chars.build_sheets(tale, script.characters, script.spot_color, STYLE, cfg, gen2)
    assert gen2.calls == []  # cached per story


def test_sheet_safety_block_points_to_yaml(red, cfg):
    script, tale = red
    gen = FakeImageGen(block_if=lambda p: "wolf" in p)
    with pytest.raises(SafetyBlocked, match="character_sheets"):
        chars.build_sheets(tale, script.characters, script.spot_color, STYLE, cfg, gen)


def test_style_refs_sent_when_present(red, cfg, tmp_path):
    script, tale = red
    d = tmp_path / "style"
    d.mkdir()
    for i in range(5):
        Image.new("RGB", (8, 8)).save(d / f"ref{i}.png")
    gen = FakeImageGen()
    chars.build_sheets(tale, ["grandma"], script.spot_color, STYLE, cfg, gen)
    assert len(gen.calls[0].refs) == cfg.max_style_refs


# ---------------------------------------------------------------- images


def test_scene_uses_char_refs_and_caches(red, cfg, tmp_path):
    script, tale = red
    gen = FakeImageGen()
    sheets = chars.build_sheets(tale, script.characters, script.spot_color, STYLE, cfg, gen)
    gen.calls.clear()
    out = images.generate_all(script, sheets, STYLE, cfg, gen, tmp_path / "q")
    assert [im.idx for im in out] == [s.idx for s in script.scenes]
    # A concrete literal per format — do not read STYLE.render.aspect_ratio again, or the
    # test and the code under test would read the same source and no value would be guarded.
    default_fmt = STYLE.default_formats[0]
    expected_ar = "16:9" if default_fmt == "horizontal" else "9:16"
    call3 = gen.calls[2]  # scene 3: little-red + wolf
    assert len(call3.refs) == 2 * len(cfg.views) and call3.aspect_ratio == expected_ar and call3.size == "1K"
    assert "leaning in the wind" in call3.prompt and STYLE.prompt_suffix.splitlines()[0].strip() in call3.prompt
    # The format is derived from default_formats[0]; with a horizontal default, the directory is "horizontal"
    manifest = json.loads((cfg.scenes_dir / script.story_id / default_fmt / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["3"]["attempts"] == 1 and manifest["3"]["ladder_step"] == 0

    gen.calls.clear()
    images.generate_all(script, sheets, STYLE, cfg, gen, tmp_path / "q")
    assert gen.calls == []


def test_safety_ladder_escalates_then_queues_human(red, cfg, tmp_path):
    script, tale = red
    # scene 4 (the wolf in bed): blocked unless the prompt has escalated to "back to the viewer"
    gen = FakeImageGen(block_if=lambda p: "scene 4:" in p and "back to the viewer" not in p)
    sheets = chars.build_sheets(tale, script.characters, script.spot_color, STYLE, cfg, gen)
    out = images.generate_all(script, sheets, STYLE, cfg, gen, tmp_path / "q")
    im4 = next(im for im in out if im.idx == 4)
    assert im4.attempts == 3 and im4.ladder_step == 2 and "back to the viewer" in im4.prompt

    # blocked absolutely -> the ladder runs out -> human queue, no hanging
    gen2 = FakeImageGen(block_if=lambda p: "scene 4:" in p)
    with pytest.raises(images.ImagesNeedHuman) as e:
        images.generate_all(script, sheets, STYLE, cfg.model_copy(update={"scenes_dir": tmp_path / "s2"}), gen2, tmp_path / "q")
    assert e.value.scenes == [4]
    q = json.loads(e.value.path.read_text(encoding="utf-8"))
    assert q["reason"] == "safety_ladder_exhausted" and "4" in q["image_prompts"]


def test_provider_error_propagates(red, cfg, tmp_path):
    script, tale = red
    gen = FakeImageGen(fail_if=lambda p: "scene 2" in p)
    sheets = chars.build_sheets(tale, script.characters, script.spot_color, STYLE, cfg, gen)
    with pytest.raises(ProviderError):
        images.generate_all(script, sheets, STYLE, cfg, gen, tmp_path / "q")


# ---------------------------------------------------------------- G1: colour count


def test_color_count_passes_flat_and_fails_gradient(tmp_path):
    from storyforge.produce.stubs import stub_image

    sc = STYLE.style_check
    flat = stub_image(1, 8, STYLE, "#A6462E", tmp_path / "flat.png")
    assert gate_image.count_dominant_colors(flat, sc.quantize_colors) == 3 <= sc.max_distinct_colors

    grad = tmp_path / "grad.png"
    img = Image.new("RGB", (256, 256))
    img.putdata([(x, y, (x + y) // 2) for y in range(256) for x in range(256)])
    img.save(grad)
    assert gate_image.count_dominant_colors(grad, sc.quantize_colors) > sc.max_distinct_colors

    # a paper background with noise like a real Gemini image: 3 colours + ±6 noise on the paper -> still 3 clusters (a raw count gives 16)
    import random

    rnd = random.Random(1)
    noisy = Image.open(flat).convert("RGB")
    px = noisy.load()
    for y in range(0, noisy.height, 2):
        for x in range(0, noisy.width, 2):
            r, g, b = px[x, y]
            if r > 200:  # paper only
                d = rnd.randint(-6, 6)
                px[x, y] = (r + d, g + d, b + d)
    p = tmp_path / "noisy.png"
    noisy.save(p)
    assert gate_image.count_dominant_colors(p, sc.quantize_colors, merge_distance=0) > sc.max_distinct_colors
    assert gate_image.count_dominant_colors(p, sc.quantize_colors, merge_distance=sc.merge_distance) == 3


# ---------------------------------------------------------------- G1: orchestration


class FakeModerator:
    name = "fake_img_mod"

    def __init__(self, flag_paths=(), raise_error=False):
        self.flag_paths = set(flag_paths)
        self.raise_error = raise_error

    def classify_image(self, path):
        if self.raise_error:
            raise ProviderError("fake timeout")
        flagged = path.name in self.flag_paths
        return ProviderResult(self.name, "fake-img-v1", flagged, {"violence": 0.9 if flagged else 0.0}, {})


def make_vlm(scary_for=(), defects_for=None):
    """scary_for: the set of image ordinals (1-based within the pass) that are scored 3."""
    defects_for = defects_for or {}

    def handler(prompt, schema, images_):
        return {"images": [
            {"n": k + 1, "scariness": 3 if (k + 1) in scary_for else 0,
             "defects": defects_for.get(k + 1, []), "matches_prompt": True, "note": ""}
            for k in range(len(images_))
        ]}

    return FakeLLM(handler)


@pytest.fixture
def g1(red, cfg, tmp_path):
    script, tale = red
    gen = FakeImageGen(spot=script.spot_color)
    sheets = chars.build_sheets(tale, script.characters, script.spot_color, STYLE, cfg, gen)
    imgs = images.generate_all(script, sheets, STYLE, cfg, gen, tmp_path / "q")

    def make(moderator=None, llm=None):
        deps = gate_image.ImageGateDeps(
            moderator=moderator if moderator is not None else FakeModerator(),
            llm=llm or make_vlm(),
            log=ScreeningLog(tmp_path / "screenings"),
            cfg=load_comply().model_copy(update={"human_queue_dir": tmp_path / "q"}),
            rs=load_ruleset(), style=STYLE, images_cfg=cfg, gen=gen,
        )
        return script, imgs, sheets, deps, gen

    return make


def test_g1_clean_passes_and_logs(g1):
    script, imgs, sheets, deps, _ = g1()
    out = gate_image.run(script, imgs, sheets, deps)
    assert out.verdict == "pass" and out.attempts == 0 and len(out.images) == len(script.scenes)
    rec = json.loads(deps.log.screenings.read_text(encoding="utf-8").splitlines()[0])
    assert rec["gate"] == "G1" and rec["lang"] == "img" and rec["ruleset_version"] == "v1"
    assert rec["model_version"]["vlm"] == "fake-llm" and rec["model_version"]["fake_img_mod"] == "fake-img-v1"
    assert rec["text_snapshot"]["1"].endswith("01.png")


def test_g1_moderation_error_fails_closed(g1):
    script, imgs, sheets, deps, gen = g1(moderator=FakeModerator(raise_error=True))
    n = len(gen.calls)
    out = gate_image.run(script, imgs, sheets, deps)
    assert out.verdict == "error" and len(gen.calls) == n  # no regeneration after an error verdict


def test_g1_scary_image_regenerated_with_note_then_passes(g1):
    calls = {"n": 0}

    def handler(prompt, schema, images_):
        calls["n"] += 1
        # first pass: image 4 is scary; later passes are clean
        return {"images": [
            {"n": k + 1, "scariness": 3 if (calls["n"] == 1 and k + 1 == 4) else 0,
             "defects": [], "matches_prompt": True, "note": "the wolf is far too scary"} for k in range(len(images_))
        ]}

    script, imgs, sheets, deps, gen = g1(llm=FakeLLM(handler))
    n_before = len(gen.calls)
    out = gate_image.run(script, imgs, sheets, deps)
    assert out.verdict == "pass" and out.attempts == 1
    assert len(gen.calls) == n_before + 1  # only exactly one scene is regenerated
    assert "the previous version was rejected" in gen.calls[-1].prompt and "A-9" in gen.calls[-1].prompt
    assert out.history[0].blocked_by == ["vlm_scary:A-9@4"]
    assert out.images[3].attempts == 2


def test_g1_hard_defect_and_moderation_both_block(g1):
    script, imgs, _sheets, deps, _ = g1(
        moderator=FakeModerator(flag_paths={"02.png"}),
        llm=make_vlm(defects_for={5: ["fangs_drool"], 6: ["shading_or_gradient"]}),
    )
    s = gate_image.screen_images(imgs, script, deps, 0)
    assert s.blocked_by == [
        "provider:fake_img_mod@2", "vlm_defect:image_prompt_hard_block@5", "vlm_defect:render_defect@6",
    ]


def test_g1_max_attempts_then_human_queue(g1):
    script, imgs, sheets, deps, _ = g1(llm=make_vlm(scary_for={1}))
    out = gate_image.run(script, imgs, sheets, deps)
    assert out.verdict == "human_queue" and out.attempts == STYLE.style_check.max_attempts
    q = json.loads(out.human_queue_path.read_text(encoding="utf-8"))
    assert q["reason"] == "gate_image" and q["scenes"] == [1]


def test_g1_max_attempts_zero_queues_human_without_regeneration(g1, tmp_path):
    script, imgs, sheets, deps, _gen = g1(llm=make_vlm(scary_for=(1,)))
    deps.max_attempts = 0
    calls = []
    deps.regenerate = lambda scene, note: calls.append(scene.idx)
    out = gate_image.run(script, imgs, sheets, deps)
    assert out.verdict == "human_queue" and out.attempts == 0 and calls == []
    assert json.loads(out.human_queue_path.read_text(encoding="utf-8"))["reason"] == "gate_image"


def test_g1_skips_color_count_when_disabled(g1, tmp_path):
    p = tmp_path / "grad.png"
    img = Image.new("RGB", (64, 64))
    # a genuinely two-dimensional gradient (not just one channel) so that median-cut + merging at merge_distance=40 still
    # gives > max_distinct_colors clusters — a single randomly varying channel gets merged down too far (measured: 5).
    img.putdata([(x * 4 % 256, y * 4 % 256, ((x + y) * 2) % 256) for y in range(64) for x in range(64)])
    img.save(p)
    script, _imgs, _sheets, deps, _gen = g1()
    deps.check_colors = False
    s = gate_image.screen_images([images.SceneImage(1, p, "x", 1, 0)], script, deps, 0)
    assert not [r for r in s.reasons if r.code == "style_colors"]
    assert "color_count" not in s.model_version
    deps.check_colors = True
    s = gate_image.screen_images([images.SceneImage(1, p, "x", 1, 0)], script, deps, 0)
    assert [r for r in s.reasons if r.code == "style_colors"]


# ---------------------------------------------------------------- G1: the frame layer knows the style (C1 + I4)


def test_vlm_prompt_defaults_to_textbook_brief_and_checks_shading():
    p = gate_image.vlm_prompt([(1, "scene one")])
    assert gate_image.TEXTBOOK_BRIEF in p and "shading_or_gradient" in p
    assert "Do not return a code that is not in the list" in p


def test_vlm_prompt_with_custom_brief_drops_textbook_and_shading():
    p = gate_image.vlm_prompt([(1, "scene one")], "style X", check_shading=False)
    assert "style X" in p
    assert "textbook" not in p and "shading_or_gradient" not in p


def test_screen_images_ignores_shading_defect_when_colors_disabled(g1):
    script, imgs, _sheets, deps, _gen = g1(llm=make_vlm(defects_for={1: ["shading_or_gradient"]}))
    deps.check_colors = False
    s = gate_image.screen_images(imgs, script, deps, 0)
    assert s.verdict == "pass" and s.reasons == []
    assert "shading_or_gradient" not in deps.llm.calls[-1]
    deps.check_colors = True
    s = gate_image.screen_images(imgs, script, deps, 0)
    assert s.verdict == "blocked" and [r.code for r in s.reasons] == ["vlm_defect"]


def test_run_regen_note_ends_with_deps_regen_hint(g1):
    calls = {"n": 0}

    def handler(prompt, schema, images_):
        calls["n"] += 1
        return {"images": [
            {"n": k + 1, "scariness": 3 if (calls["n"] == 1 and k + 1 == 2) else 0,
             "defects": [], "matches_prompt": True, "note": "wolf"} for k in range(len(images_))
        ]}

    script, imgs, sheets, deps, _gen = g1(llm=FakeLLM(handler))
    notes: list[str] = []

    def regen(scene, note):
        notes.append(note)
        return imgs[scene.idx - 1]

    deps.regenerate = regen
    deps.regen_hint = "HINT-X"
    out = gate_image.run(script, imgs, sheets, deps)
    assert out.verdict == "pass" and notes and notes[0].endswith("HINT-X")
    assert notes[0].startswith("the previous version was rejected because A-9:")


def test_build_deps_passes_style_brief_and_regen_hint(g1):
    from storyforge.comply import gate_script

    _script, _imgs, _sheets, deps, gen = g1()
    g0 = gate_script.GateDeps([deps.moderator], deps.llm, deps.log, deps.cfg, deps.rs)
    d = gate_image.build_deps(g0, STYLE, deps.images_cfg, gen)
    assert d.style_brief == gate_image.TEXTBOOK_BRIEF and d.regen_hint == gate_image.TEXTBOOK_REGEN_HINT
    assert d.prompt_for is None
    d = gate_image.build_deps(g0, STYLE, deps.images_cfg, gen, check_colors=False, style_brief="style X", regen_hint="H")
    assert (d.style_brief, d.regen_hint, d.check_colors) == ("style X", "H", False)

    def pf(scene):
        return "DESCRIPTION-X"

    assert gate_image.build_deps(g0, STYLE, deps.images_cfg, gen, prompt_for=pf).prompt_for is pf


def test_screen_images_uses_prompt_for_when_given(g1):
    """I2: the compositing frame layer comparing a frame WITH characters against an empty-background description is a false block — deps.prompt_for
    lets that layer supply its own description (background + characters); the default is still `scene.visual_prompt`."""
    script, imgs, _sheets, deps, _gen = g1()
    gate_image.screen_images(imgs, script, deps, 0)
    assert script.scenes[0].visual_prompt in deps.llm.calls[-1]
    assert "COMPOSITE-FRAME" not in deps.llm.calls[-1]

    seen: list[int] = []

    def pf(scene):
        seen.append(scene.idx)
        return f"COMPOSITE-FRAME scene {scene.idx}"

    deps.prompt_for = pf
    s = gate_image.screen_images(imgs, script, deps, 0)
    assert s.verdict == "pass"
    assert seen == [sc.idx for sc in script.scenes]
    assert "COMPOSITE-FRAME scene 1" in deps.llm.calls[-1] and f"COMPOSITE-FRAME scene {len(imgs)}" in deps.llm.calls[-1]
    assert script.scenes[0].visual_prompt not in deps.llm.calls[-1]


def test_gems_cfg_vlm_brief_and_regen_hint():
    g = STYLE.gems("gems-cutout")
    pal = g.palette("warm-ochre")
    brief = g.vlm_brief(pal)
    assert brief.startswith("2D cut-out animation style: ") and "gouache" in brief and "#C8973E" in brief
    assert "gouache" in g.regen_hint and "no text" in g.regen_hint


def test_gemini_retry_predicate_only_on_429_and_5xx():
    from storyforge.produce.imagegen import _retryable

    class Err(Exception):
        def __init__(self, code):
            self.code = code

    assert _retryable(Err(429)) and _retryable(Err(503))
    assert not _retryable(Err(400)) and not _retryable(Err(403))
    assert _retryable(TimeoutError())  # no code -> treated as a transient error


def test_gemini_no_image_finish_is_safety_block_not_provider_error():
    from types import SimpleNamespace as NS

    from storyforge.produce.imagegen import GeminiImageGen, GenRequest, SafetyBlocked

    gen = object.__new__(GeminiImageGen)
    gen.timeout_ms = 1000

    class Types:
        class Part:
            @staticmethod
            def from_bytes(data, mime_type):
                return data

        GenerateContentConfig = lambda **kw: kw
        ImageConfig = lambda **kw: kw
        HttpOptions = lambda **kw: kw

    resp = NS(prompt_feedback=None, candidates=[NS(content=NS(parts=[NS(inline_data=None, text="Sorry, I cannot draw that")]), finish_reason="FinishReason.NO_IMAGE")])
    gen._genai = NS(types=Types)
    gen._client = NS(models=NS(generate_content=lambda **kw: resp))
    with pytest.raises(SafetyBlocked, match="NO_IMAGE"):
        gen.generate(GenRequest("m", "p", (), "9:16", "1K"))

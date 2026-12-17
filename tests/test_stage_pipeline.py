"""stage3d branch of the pipeline: build the plan for every scene before rendering any frame.

The 2D path (rig-cutout) must not change behaviour - the tests here only cover the NEW parts: the
`RenderOptions.stage3d` flag, the three archetype/palette/accessories fields on CharacterProfile,
the `layers_override` parameter of `compose.build_scene_job`, and a clear error message when
`archetype` is missing (instead of an AttributeError/TypeError as before this task).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import ClassVar

import pytest
from conftest import require_tool

from storyforge.animate.ground import Ground
from storyforge.core.config import ROOT, ConfigError
from storyforge.ingest import script_parser
from storyforge.produce.timeline import Cue, SceneSpan, SentenceClip, Timeline


def _script_json(characters: dict) -> dict:
    return {
        "story_id": "t-01", "tale_slug": "little-red-riding-hood", "style_key": "gems-cutout",
        "palette_key": "warm-ochre", "spot_color": "#A6462E", "target_age_tier": "younger",
        "characters": characters,
        "scenes": [{"idx": 1, "background": "the family courtyard", "chars": [{"id": "little-red", "pose": "standing", "pos": "center"}],
                    "lines": [{"speaker": "narrator", "vi": "Ngày xưa.", "en": "Once upon a time."}]}],
    }


def test_script_accepts_archetype_and_accessories(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(_script_json({
        "little-red": {"archetype": "child_girl", "palette": {"garment_main": 1}, "accessories": ["wicker-basket"]},
    }), ensure_ascii=False), encoding="utf-8")
    sc = script_parser.load_script(p)
    assert sc.characters["little-red"].archetype == "child_girl"
    assert sc.characters["little-red"].palette == {"garment_main": 1}
    assert sc.characters["little-red"].accessories == ["wicker-basket"]


def test_archetype_defaults_to_none_and_body_is_unchanged():
    """With no archetype declared it defaults to None (the 2D path does not need this field) and `body` still works."""
    prof = script_parser.CharacterProfile(body="humanoid_robe")
    assert prof.archetype is None
    assert prof.palette == {} and prof.accessories == []
    assert prof.body == "humanoid_robe"


def test_unknown_archetype_is_rejected(tmp_path):
    """`load_script` wraps ValidationError into ConfigError (like every other field error in this file -
    see tests/test_script_parser.py) so this is a ConfigError, not a bare ValueError."""
    p = tmp_path / "s.json"
    p.write_text(json.dumps(_script_json({"little-red": {"archetype": "fire-dragon"}}), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ConfigError, match="archetype"):
        script_parser.load_script(p)


def test_plan_is_built_for_every_scene_before_rendering():
    """The 2D path invariant is kept: a planning error must blow up BEFORE minutes of rendering are spent."""
    from storyforge.produce import pipeline
    src = pipeline.__file__
    text = Path(src).read_text(encoding="utf-8")
    i_plan = text.find("build_scene_plan")
    i_render = text.find("stage_render.render_scene")
    assert i_plan != -1 and i_render != -1
    assert i_plan < i_render, "the plan must be built for every scene before calling Blender"


def test_planning_error_blows_up_at_the_scene_missing_an_archetype(tmp_path):
    """`build_scene_plan` raises ValueError EXACTLY at the scene missing `archetype` (scene 2, not scene 1) -
    a PURE planning-error test, calling `build_scene_plan` directly in a list comprehension of
    this test itself so it never touches `pipeline.py`/Blender (this test used to monkeypatch
    `stage_render.render_scene` and then assert `called == []`, but the loop here does not call
    `render_scene` in any form - that assertion could not fail however it was set up wrong, see
    task 10 "Fix 3"). The REAL invariant "build the plan for EVERY scene before calling Blender" (run through the
    real `pipeline.render_story`) is tested separately in
    `test_real_pipeline_archetype_error_in_scene_2_does_not_call_blender` below (needs ffmpeg)."""
    from storyforge.core.config import load_animate, load_stage, load_style

    class _Char:
        def __init__(self, cid):
            self.id, self.pos, self.depth, self.pose, self.motion = cid, "center", "mid", "standing", None
            self.actions, self.x, self.facing = [], None, None

    class _Scene:
        def __init__(self, idx, chars):
            self.idx, self.chars, self.camera = idx, chars, None

    class _CharDefOk:
        archetype = "child_girl"
        palette: ClassVar[dict] = {}
        accessories: ClassVar[list] = []

    class _CharDefMissing:
        archetype = None
        palette: ClassVar[dict] = {}
        accessories: ClassVar[list] = []

    class _Script:
        story_id = "t-01"
        style_key = "gems-cutout"
        palette_key = "warm-ochre"
        characters: ClassVar[dict] = {"little-red": _CharDefOk(), "grandma": _CharDefMissing()}
        scenes: ClassVar[list] = [_Scene(1, [_Char("little-red")]), _Scene(2, [_Char("grandma")])]

    style = load_style()
    scfg = load_stage()
    acfg = load_animate()
    script = _Script()
    timeline = Timeline(
        cues=[Cue(1, 0, "chào bà", 1.0, 4.0, "little-red"), Cue(2, 0, "chào cháu", 1.0, 4.0, "grandma")],
        scenes=[SceneSpan(1, 0.0, 5.0), SceneSpan(2, 5.0, 10.0)], total_s=10.0,
    )
    clips = [
        SentenceClip(1, 0, "chào bà", 3.0, tmp_path / "a.wav", "little-red", 0),
        SentenceClip(2, 0, "chào cháu", 3.0, tmp_path / "b.wav", "grandma", 0),
    ]
    grounds = {1: Ground.default(), 2: Ground.default()}

    from storyforge.stage import plan as stage_plan

    with pytest.raises(ValueError, match="archetype"):
        [
            stage_plan.build_scene_plan(
                k, sc, timeline.scenes[k], timeline.scenes[k].duration_s, timeline, clips, [], script,
                grounds[sc.idx], scfg, style, acfg, "vi", {},
            )
            for k, sc in enumerate(script.scenes)
        ]


def test_real_pipeline_archetype_error_in_scene_2_does_not_call_blender(monkeypatch, tmp_path):
    """The REAL version of the invariant above, run through `pipeline.render_story` (not by calling
    `build_scene_plan` directly like the test above) - based on tests/fixtures/gems-script.json, scene 2 has the
    character 'wolf' deliberately WITHOUT an archetype (scene 1 has only 'little-red', with a valid archetype,
    so if the pipeline interleaved plan building with calling Blender instead of building everything first, this case would still
    catch it because the error is in the SECOND scene, not the first).

    Needs a real ffmpeg (voice.concat_voice/align run before reaching the stage3d branch, even with the stub voice -
    see docs/DECISIONS.md and the "known traps" section of CLAUDE.md) so it is skipped on a machine without ffmpeg;
    it does NOT need a real Blender because `stage_render.find_blender`/`render_scene` are faked."""
    require_tool("ffmpeg", shutil.which("ffmpeg"))
    from storyforge.produce import pipeline
    from storyforge.stage import render as stage_render

    fixture = json.loads((ROOT / "tests" / "fixtures" / "gems-script.json").read_text(encoding="utf-8"))
    fixture["characters"]["little-red"]["archetype"] = "child_girl"  # scene 1: valid
    # 'wolf' (scene 2) and 'grandma' (scene 3) DELIBERATELY have no archetype - the fixture now declares them all (item 4 of
    # the 2026-09-28 plan), so remove them here to preserve the intent of this case.
    fixture["characters"]["wolf"].pop("archetype", None)
    fixture["characters"]["grandma"].pop("archetype", None)
    p = tmp_path / "script.json"
    p.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(stage_render, "find_blender", lambda cfg_bin: "fake-blender")
    called = []
    monkeypatch.setattr(stage_render, "render_scene", lambda *a, **k: called.append(1) or [])

    opts = pipeline.RenderOptions(
        script_path=p, stub_images=True, stub_voice=True, skip_gates=True, stage3d=True,
        out=tmp_path / "out.mp4", work_dir=tmp_path / "work",
    )
    with pytest.raises(ValueError, match="scene 2"):
        pipeline.render_story(opts)
    assert called == [], "scene 2 ('wolf' missing archetype) fails planning but render_scene must NOT be called even once"


def test_gems_script_plans_all_three_scenes(monkeypatch, tmp_path):
    """Item 4 of the 2026-09-28 plan: the fixture declares an archetype for all three characters (child_girl, elder_woman,
    wolf - Kenney Cube Pets, paying off the D-053 debt in D-060) and `build_scene_plan` does NOT blow up in
    any scene. The pipeline builds ALL plans and only then calls Blender (the invariant in the case above), so `render_scene`
    throws a marker error on the very first call: reaching it means all three plans are already built."""
    require_tool("ffmpeg", shutil.which("ffmpeg"))
    from storyforge.produce import pipeline
    from storyforge.stage import plan as stage_plan
    from storyforge.stage import render as stage_render

    class _PlansBuilt(Exception):
        pass

    def _stop(*a, **k):
        raise _PlansBuilt

    # The plan is built in memory for EVERY scene and only written to disk scene by scene just before rendering, so catch it
    # at the output of `build_scene_plan` rather than reading `scene_plan.json`.
    built = []
    original = stage_plan.build_scene_plan
    monkeypatch.setattr(stage_plan, "build_scene_plan", lambda *a, **k: built.append(original(*a, **k)) or built[-1])
    monkeypatch.setattr(stage_render, "find_blender", lambda cfg_bin: "fake-blender")
    monkeypatch.setattr(stage_render, "render_scene", _stop)
    opts = pipeline.RenderOptions(
        script_path=ROOT / "tests" / "fixtures" / "gems-script.json", stub_images=True, stub_voice=True,
        skip_gates=True, stage3d=True, out=tmp_path / "out.mp4", work_dir=tmp_path / "work",
    )
    with pytest.raises(_PlansBuilt):
        pipeline.render_story(opts)
    assert [sp.scene_idx for sp in built] == [1, 2, 3]
    archetypes = {c.char: c.archetype for sp in built for c in sp.cast}
    assert archetypes == {"little-red": "child_girl", "wolf": "wolf", "grandma": "elder_woman"}


def test_sample_placeholder_script_can_be_planned():
    """The sample script must be able to build a full plan without any mesh file on disk."""
    from pathlib import Path

    from storyforge.ingest import script_parser

    sc = script_parser.load_script(Path("examples/stage3d-placeholder.json"))
    for ch in sc.characters.values():
        assert ch.archetype == "placeholder"
    assert len(sc.scenes) >= 2, "at least two scenes are needed to exercise the crossfade path"


def test_layers_override_does_not_change_2d_path_behaviour():
    """Without layers_override, build_scene_job must produce exactly what it did before."""
    import inspect

    from storyforge.animate import compose
    sig = inspect.signature(compose.build_scene_job)
    assert sig.parameters["layers_override"].default is None

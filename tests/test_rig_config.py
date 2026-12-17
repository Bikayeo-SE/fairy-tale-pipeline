"""config/rig.yaml: bones, poses, cycles, layers - references consistent with vocab."""

import pytest
import yaml

from storyforge.core import vocab
from storyforge.core.config import CONFIG_DIR, ConfigError, RigConfig, load_rig


def test_rig_yaml_covers_bodies_and_poses():
    r = load_rig()
    assert set(r.bodies) == set(vocab.BODIES)
    for body, cfg in r.bodies.items():
        assert set(vocab.POSES_BY_BODY[body]) <= set(cfg.poses), body
        assert cfg.root in cfg.bones and cfg.bones[cfg.root].parent is None
        assert cfg.head_bone in cfg.bones and cfg.lean_bone in cfg.bones and cfg.locomotion in cfg.cycles
        for name, b in cfg.bones.items():
            assert b.from_ in cfg.keypoints and b.to in cfg.keypoints, name
            assert b.parent is None or b.parent in cfg.bones
        for pair in cfg.gap_pairs:
            assert all(p in cfg.bones for p in pair)
        for pair in cfg.touch_pairs:
            assert all(p in cfg.bones for p in pair)
        assert cfg.foot_bones and all(b in cfg.bones for b in cfg.foot_bones)


def test_rig_yaml_rejects_unknown_bone_reference():
    d = load_rig().model_dump(by_alias=True)
    d["bodies"]["humanoid"]["poses"]["pointing"]["angles"]["tentacle"] = 10
    with pytest.raises((ConfigError, ValueError), match="tentacle"):
        RigConfig.model_validate(d)
    d = load_rig().model_dump(by_alias=True)
    d["bodies"]["humanoid"]["bones"]["head"]["parent"] = "nope"
    with pytest.raises((ConfigError, ValueError), match="nope"):
        RigConfig.model_validate(d)


def test_rig_yaml_rejects_unknown_bone_in_touch_pairs():
    """touch_pairs (the shared boundary after partition, D-040 addendum) are reference-checked like gap_pairs."""
    d = load_rig().model_dump(by_alias=True)
    d["bodies"]["humanoid"]["touch_pairs"].append(["tentacle", "torso"])
    with pytest.raises((ConfigError, ValueError), match="tentacle"):
        RigConfig.model_validate(d)


def test_rig_yaml_rejects_unknown_bone_in_foot_bones():
    """foot_bones (Task 4: motion.plan_char locks the lowest limb tip among them to the ground) are reference-checked
    like gap_pairs/touch_pairs - a mistyped bone name must blow up as soon as the config is loaded, not as a confusing
    KeyError at render time."""
    d = load_rig().model_dump(by_alias=True)
    d["bodies"]["humanoid"]["foot_bones"].append("tentacle")
    with pytest.raises((ConfigError, ValueError), match="tentacle"):
        RigConfig.model_validate(d)


def test_rig_yaml_rejects_unknown_bone_in_idle_arm_bones():
    """layers.idle.arm_bones (Task 5: motion.plan_char swings the arms gently while standing still) are reference-checked
    like gap_pairs/touch_pairs/foot_bones - a mistyped bone name must blow up as soon as the config is loaded."""
    d = load_rig().model_dump(by_alias=True)
    d["bodies"]["humanoid"]["layers"]["idle"]["arm_bones"].append("tentacle")
    with pytest.raises((ConfigError, ValueError), match="tentacle"):
        RigConfig.model_validate(d)


def test_bird_has_flying_and_humanoid_does_not():
    r = load_rig()
    assert "flying" in r.bodies["bird"].poses and "flying" not in r.bodies["humanoid"].poses


def test_humanoid_measures_leg_gap_at_shins_not_thighs():
    """D-040: clothing covers the THIGHS even when the shins below the hem are clearly separate -> the leg gap is measured at the shin.
    The arm/torso pair is measured with touch_pairs (the shared boundary after partition), not gap_pairs (the background strip gets
    this invariant wrong - D-040 addendum)."""
    cfg = load_rig().bodies["humanoid"]
    assert cfg.gap_pairs == [("shin_near", "shin_far")]
    assert not any("thigh" in a or "thigh" in b for a, b in cfg.gap_pairs)
    assert ("forearm_near", "torso") in cfg.touch_pairs
    assert ("forearm_far", "torso") in cfg.touch_pairs


def test_humanoid_robe_has_no_leg_bones_and_only_measures_arm_gap():
    """A long skirt = ONE `skirt` piece, no thigh/shin rig; only the arm/torso gap is measured (D-040)."""
    cfg = load_rig().bodies["humanoid_robe"]
    assert set(vocab.POSES_BY_BODY["humanoid_robe"]) <= set(cfg.poses) and "flying" not in cfg.poses
    assert not [b for b in cfg.bones if b.startswith(("thigh", "shin"))]
    assert not [k for k in cfg.keypoints if k.startswith(("knee", "ankle"))]
    assert {"hem", "foot_near", "foot_far"} <= set(cfg.keypoints)
    skirt = cfg.bones["skirt"]
    assert skirt.parent == "torso" and (skirt.from_, skirt.to) == ("hip", "hem")
    for foot in ("foot_near", "foot_far"):
        assert cfg.bones[foot].parent == "skirt" and cfg.bones[foot].z > skirt.z
    # legs are not measured (the skirt is one piece); arm/torso is measured with touch_pairs, not gap_pairs (D-040 addendum)
    assert cfg.gap_pairs == []
    assert ("forearm_near", "torso") in cfg.touch_pairs and ("forearm_far", "torso") in cfg.touch_pairs
    assert cfg.locomotion in cfg.cycles and set(cfg.cycles[cfg.locomotion].keys) <= set(cfg.bones)
    assert "skirt" in cfg.cycles[cfg.locomotion].keys and cfg.height_mult == 1.0


def test_humanoid_robe_reuses_humanoid_arm_and_head_bones():
    """`layers.talk.gestures` points at upper_arm_near/forearm_near... - copied verbatim so motion runs exactly like the humanoid."""
    r = load_rig()
    cfg, hum = r.bodies["humanoid_robe"], r.bodies["humanoid"]
    for b in ("torso", "head", "upper_arm_near", "forearm_near", "upper_arm_far", "forearm_far"):
        assert cfg.bones[b] == hum.bones[b], b
    assert cfg.layers == hum.layers
    assert (cfg.root, cfg.head_bone, cfg.lean_bone) == (hum.root, hum.head_bone, hum.lean_bone)


def test_rig_yaml_rejects_shadow_color_index_below_negative_one(tmp_path):
    """`shadow.color_index` below -1 must blow up RIGHT when the config is loaded - `-1` is the ONLY valid negative index (the
    darkest colour by luminance); `-2` used to silently behave like `-1` although the docstring only mentions `-1`.

    Item 7 of review round 2: the previous version round-tripped `model_dump` -> `RigConfig.model_validate` - which does not go through the
    real YAML loading path (`load_rig`), and `ConfigError` inside `pytest.raises` was a dead branch because pydantic only
    raises `ValidationError` on that path. The real YAML path DOES guard it (wrapping `ValidationError` into `ConfigError`
    in `_parse`, see config.py) - fixed so the test writes a temporary YAML file and loads it through `load_rig(path)`, guarding
    the exception that really blows up on the path production uses.

    Item 6: the UPPER bound can no longer be enforced here (a palette has 5 or 6 colours depending on the story, config/style.yaml -
    `lt=6` once let `color_index: 5` pass validation and then blow up with an IndexError in
    `puppet_render.shadow_rgb`/`pipeline.py` with 3/6 gems-cutout palettes having only 5 colours). The upper bound is now
    enforced in `shadow_rgb` once the real palette is known - see
    `test_shadow_rgb_out_of_range_raises_with_palette_name_and_count` in test_puppet_render.py."""
    real_yaml = (CONFIG_DIR / "rig.yaml").read_text(encoding="utf-8")
    d = yaml.safe_load(real_yaml)
    d["shadow"]["color_index"] = -2
    bad_path = tmp_path / "rig.yaml"
    bad_path.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError, match="color_index"):
        load_rig(bad_path)
    # upper bound: no longer blows up at the config layer (it depends on the palette, which the config cannot know the colour count of)
    d2 = yaml.safe_load(real_yaml)
    d2["shadow"]["color_index"] = 9
    ok_path = tmp_path / "rig_ok.yaml"
    ok_path.write_text(yaml.safe_dump(d2, allow_unicode=True), encoding="utf-8")
    load_rig(ok_path)


def test_shadow_enabled_defaults_true_and_is_toggle(tmp_path):
    """A3: `ShadowCfg.enabled` defaults to `True` (an old config shadow with no `enabled` declared stays on as before -
    existing configs are not broken), and `config/rig.yaml` declares `enabled: true` explicitly. `False` must be
    loadable (not rejected by StrictModel) - the real shadow-off behaviour (render_scene passes shadow=None) is
    guarded in test_puppet_render.py::test_render_scene_wires_shadow_and_respects_enabled_flag."""
    from storyforge.core.config import ShadowCfg

    assert ShadowCfg(squash=0.18, shear=0.55, alpha=0.30).enabled is True
    assert load_rig().shadow.enabled is True  # config/rig.yaml declares it explicitly

    real_yaml = (CONFIG_DIR / "rig.yaml").read_text(encoding="utf-8")
    d = yaml.safe_load(real_yaml)
    d["shadow"]["enabled"] = False
    p = tmp_path / "rig.yaml"
    p.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    assert load_rig(p).shadow.enabled is False


def test_shadow_shear_field_rejects_out_of_range(tmp_path):
    """A4: `shear: 50.0` (a meaningless, enormous sequence box) used to pass validation because the field enforced
    no bound - it must now blow up as soon as the config is loaded, not produce an enormous box that only shows up at render time."""
    real_yaml = (CONFIG_DIR / "rig.yaml").read_text(encoding="utf-8")
    d = yaml.safe_load(real_yaml)
    d["shadow"]["shear"] = 50.0
    p = tmp_path / "rig.yaml"
    p.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError, match="shear"):
        load_rig(p)
    # valid bounds still load (including both ends +-3 and negative values)
    from storyforge.core.config import ShadowCfg

    assert ShadowCfg(squash=0.18, shear=-3.0, alpha=0.30).shear == -3.0
    assert ShadowCfg(squash=0.18, shear=3.0, alpha=0.30).shear == 3.0


def test_rig_fps_matches_render_fps():
    """The character PNG sequence must have the same fps as the video: with a non-integer ratio ffmpeg holds frames at an
    uneven cadence (12 into 25 gives a repeating 2,2,...,3) and the eye sees that jerky rhythm."""
    from storyforge.core.config import load_style

    assert load_rig().fps == load_style().render.fps

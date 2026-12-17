"""figure: the placeholder character described as pure data - proportions, bone names, connectivity."""

import json
import math

import pytest

from storyforge.stage import figure


def test_every_bone_except_root_has_an_existing_parent():
    names = {b[0] for b in figure.BONES}
    for name, parent, _head, _tail in figure.BONES:
        if parent is None:
            assert name == "root", f"only `root` may have no parent, {name} may not"
        else:
            assert parent in names, f"bone {name} has a parent {parent} that does not exist"


def test_has_every_bone_the_rest_of_the_system_needs():
    from storyforge.stage.cast import ACCESSORY_SLOTS

    needed = {"root", "head", "hand_r", "hand_l", "foot_r", "foot_l"} | set(ACCESSORY_SLOTS.values())
    assert needed <= figure.BONE_NAMES


def test_every_bone_has_a_shape_block_and_a_material_slot():
    for name in figure.BONE_NAMES:
        assert name in figure.PARTS, f"bone {name} has no shape block"
        assert name in figure.MATERIAL_OF, f"bone {name} has no material slot"


def test_material_slots_lie_within_the_archetype_slot_set():
    valid_slots = {"skin", "hair", "garment_main", "garment_accent", "shoes"}
    assert set(figure.MATERIAL_OF.values()) <= valid_slots


@pytest.mark.parametrize("h", [0.9, 1.2, 1.75])
def test_height_equals_height_m(h):
    fig = figure.build_figure(h)
    zs = [c for b in fig["bones"] for c in (b["head"][2], b["tail"][2])]
    assert max(zs) == pytest.approx(h, rel=1e-9)
    assert min(zs) == pytest.approx(0.0, abs=1e-9)


def test_feet_touch_the_ground():
    fig = figure.build_figure(1.2)
    by = {b["name"]: b for b in fig["bones"]}
    assert by["foot_r"]["tail"][2] == pytest.approx(0.0, abs=1e-9)
    assert by["foot_l"]["tail"][2] == pytest.approx(0.0, abs=1e-9)


def test_two_feet_are_apart_along_the_x_axis():
    """Feet stuck together was exactly the bug of the old 2D rig - here they must be clearly apart."""
    fig = figure.build_figure(1.2)
    by = {b["name"]: b for b in fig["bones"]}
    assert abs(by["foot_r"]["head"][0] - by["foot_l"]["head"][0]) > 0.05


def test_scale_is_linear_in_height():
    a, b = figure.build_figure(1.0), figure.build_figure(2.0)
    for ba, bb in zip(a["bones"], b["bones"]):
        for i in range(3):
            assert bb["tail"][i] == pytest.approx(ba["tail"][i] * 2.0)


def test_is_json_serialisable():
    json.dumps(figure.build_figure(1.2))  # not raising is a pass


def test_mouth_anchor_lies_on_the_head():
    fig = figure.build_figure(1.2)
    by = {b["name"]: b for b in fig["bones"]}
    mz = fig["mouth"]["center"][2]
    assert by["head"]["head"][2] < mz < by["head"]["tail"][2]
    assert fig["mouth"]["width"] > 0


def test_six_mouth_shapes_match_the_existing_key_set():
    from storyforge.core.config import MOUTH_SPRITE_KEYS

    assert set(figure.MOUTH_SHAPES) == set(MOUTH_SPRITE_KEYS)


def test_closed_mouth_is_narrowest_and_wide_open_is_E():
    heights = {k: v[1] for k, v in figure.MOUTH_SHAPES.items()}
    assert heights["A"] == min(heights.values()), "A is the closed mouth so it must be the lowest"
    assert heights["E"] == max(heights.values()), "E is the wide-open mouth so it must be the tallest"


def test_every_mouth_shape_has_a_positive_size():
    for k, (w, h) in figure.MOUTH_SHAPES.items():
        assert w > 0 and h > 0, f"mouth shape {k} has a non-positive size"


def test_build_mouth_scales_with_height():
    a, b = figure.build_mouth(1.0), figure.build_mouth(2.0)
    assert b["center"][2] == pytest.approx(a["center"][2] * 2.0)
    assert set(b["shapes"]) == set(figure.MOUTH_SHAPES)


def test_mouth_shape_A_is_the_rest_state_and_must_exist():
    """`config/animate.yaml viseme_map` deliberately maps Rhubarb A/X to null, and
    `storyforge/animate/lipsync.py` drops any cue with a null sprite - meaning no cue in
    `CharPlan.mouth` picks the "A" block. `storyforge/stage/blender/mouth.py` (which cannot be imported outside
    Blender so it is not tested directly here) uses "A" as the DEFAULT mouth shape to fill exactly those
    gaps - if someone removes "A" from MOUTH_SHAPES (e.g. thinking it is "used by no cue so redundant"),
    the rest mouth block in Blender breaks at once. This test only keeps the invariant that "A" must
    exist; the actual per-frame show/hide behaviour has to be checked by eye in Blender (not available on
    CI/dev machines without Blender installed)."""
    assert "A" in figure.MOUTH_SHAPES


def test_generates_every_declared_clip():
    """CLIP_NAMES is the contract of figure.py; Task 3 will compare it with config/cast/placeholder.yaml."""
    acts = figure.build_actions(1.2, 25)
    assert set(acts) == set(figure.CLIP_NAMES)


def test_only_rotates_real_bones():
    acts = figure.build_actions(1.2, 25)
    for clip, act in acts.items():
        for k in act["keys"]:
            assert k["bone"] in figure.BONE_NAMES, f"{clip} rotates an unknown bone {k['bone']}"


def test_walk_is_periodic_first_frame_equals_last_frame():
    """If the cycle does not close, every loop will jerk once."""
    act = figure.build_actions(1.2, 25)["walk"]
    assert act["loop"] is True
    first = {k["bone"]: k["rot_deg"] for k in act["keys"] if k["frame"] == 1}
    last = {k["bone"]: k["rot_deg"] for k in act["keys"] if k["frame"] == act["frames"]}
    assert first and first.keys() == last.keys()
    for b, first_angle in first.items():
        assert first_angle == pytest.approx(last[b], abs=1e-9), f"bone {b} does not close the cycle"


# ---------------------------------------------------------------------------
# An independent FK simulation of the walk cycle - reusing EXACTLY what measure_stage.py measures.
#
# It deliberately does NOT call the private functions of figure.py (_rotate_yz, _leg_toe_y, ...): if a test reuses the very
# computation under test, a bug in that computation would never show (exactly why the old
# `test_stride_meets_acceptance_threshold` let the old rig through - it compared `stride_m/h`, an EXPRESSION entirely different
# from what measure_stage.py actually measures, see the function below). The test here only uses PUBLIC data
# (`figure.BONES` via `build_figure`, and `figure.build_actions()["walk"]["keys"]`), redoing planar FK
# from scratch with the standard 2D rotation formula - in the Y-Z plane, the walking plane of the 3D rig (D-043).
# ---------------------------------------------------------------------------

def _rotate_yz(v: tuple[float, float], deg: float) -> tuple[float, float]:
    th = math.radians(deg)
    c, s = math.cos(th), math.sin(th)
    y, z = v
    return (y * c - z * s, y * s + z * c)


def _rot_deg_at(acts: dict, frame: int, bone: str) -> float:
    for k in acts["walk"]["keys"]:
        if k["frame"] == frame and k["bone"] == bone:
            return k["rot_deg"][0]
    return 0.0


def _chain_tail_positions(fig: dict, acts: dict, frame: int, chain: tuple[str, ...]) -> dict[str, tuple[float, float]]:
    """(y, z) of the END POINT of each bone in `chain` (root -> tip) at `frame` of the "walk" clip.

    General FK: a child bone inherits the ACCUMULATED rotation of its parent (exactly how Blender applies pose bones),
    applied to the rest vector (tail - head) taken straight from `build_figure` - the geometry is not retyped by hand.
    The first point of the chain (`chain[0]`) does not rotate itself, it is just a fixed translation anchor (the hip joint).
    """
    by = {b["name"]: b for b in fig["bones"]}
    pos = (by[chain[0]]["head"][1], by[chain[0]]["head"][2])
    cum_deg = 0.0
    out: dict[str, tuple[float, float]] = {}
    for name in chain:
        b = by[name]
        local = (b["tail"][1] - b["head"][1], b["tail"][2] - b["head"][2])
        cum_deg += _rot_deg_at(acts, frame, name)
        dy, dz = _rotate_yz(local, cum_deg)
        pos = (pos[0] + dy, pos[1] + dz)
        out[name] = pos  # TAIL position of bone `name` after rotating (shin_r -> ankle, foot_r -> toe)
    return out


_WALK_FPS = 25
_WALK_CHAIN_R = ("thigh_r", "shin_r", "foot_r")


def _walk_stance_and_swing_frames(n: int = _WALK_FPS) -> tuple[int, int, int, int]:
    """The four keys of `_walk_keys`: heel strike, mid-stance, toe-off, mid-swing - right leg."""
    return (1, 1 + n // 4, 1 + n // 2, 1 + 3 * n // 4)


def test_stride_ratio_meets_the_6_4_threshold():
    """Simulate EXACTLY the quantity measure_stage.py computes for `stride_ratio`: the amplitude along the WALKING axis (y, see
    D-043) of the ANKLE (the end of the
    bone `bones.foot_r`, which is `shin_r`.tail in the FK above - see
    `config/cast/placeholder.yaml`) relative to the hip, divided by the height. spec §6.4 demands >= 0.35.

    The old test (deleted) compared `stride_m / h` with 0.35 - that is the distance the mannequin covers in a WHOLE CYCLE, entirely
    different from the one-direction peak-to-peak amplitude that measure_stage.py really computes (`stride_ratio`); both happened
    to exceed the threshold, so two consecutive reviews failed to notice the two quantities are not one.
    """
    h = 1.2
    fig = figure.build_figure(h)
    acts = figure.build_actions(h, _WALK_FPS)
    ankle_y = [
        _chain_tail_positions(fig, acts, f, _WALK_CHAIN_R)["shin_r"][0]
        for f in _walk_stance_and_swing_frames()
    ]
    stride_ratio = (max(ankle_y) - min(ankle_y)) / h
    assert stride_ratio >= 0.35


def test_foot_does_not_slide_during_stance():
    """Simulate `foot_slide_px`: in the right leg's STANCE PHASE (the first three keys - the foot is FLAT, see
    `figure._walk_leg_schedule`), the ankle must stay nearly still in world space while the root translates
    uniformly at exactly the `stride_m` that `walk_stride_m()` returns - this is the mechanism "match the root speed to the foot
    rhythm" described in the `walk_stride_m` docstring. A `stride_m` with the wrong radius (the earlier version used the thigh length
    alone instead of thigh + shin, off by 2.08x) would make the root move faster/slower than the feet, showing up as a
    large slide here - exactly the `foot_slide_px` magnitude of about 67 px the previous review measured.
    """
    h = 1.2
    fig = figure.build_figure(h)
    acts = figure.build_actions(h, _WALK_FPS)
    stride_m = acts["walk"]["stride_m"]
    stance_frames = _walk_stance_and_swing_frames()[:3]  # heel strike -> mid-stance -> toe-off
    world_ankle_y = []
    for idx, f in enumerate(stance_frames):
        ankle_rel_y = _chain_tail_positions(fig, acts, f, _WALK_CHAIN_R)["shin_r"][0]
        # The root moves UNIFORMLY FORWARD, i.e. -y (D-043): every 1/4 cycle it advances a further stride_m / 4.
        root_y = -stride_m * idx / 4.0
        world_ankle_y.append(root_y + ankle_rel_y)
    slide_m = max(world_ankle_y) - min(world_ankle_y)

    # Convert metres to pixels at the RELEASE frame with exactly the `_px_per_m_at_depth` formula of measure_stage.py,
    # with the stage's real camera parameters (config/stage.yaml: focal_mm/sensor_mm/camera_height_m,
    # depth_m.mid) and an illustrative pitch angle (the real pitch is derived from the horizon of the specific scene, not a
    # constant) - the slide measured here is a whole order of magnitude below the threshold so the conclusion holds even if the
    # real pitch differs by a few degrees from the illustrative number used here.
    focal_px = 40.0 / 36.0 * 1080  # focal_mm / sensor_mm * release_width
    pitch_rad = math.radians(15.0)
    depth_y, camera_height_m = 3.20, 1.55  # depth_m.mid, camera_height_m — config/stage.yaml
    fwd = depth_y * math.cos(pitch_rad) + camera_height_m * math.sin(pitch_rad)
    slide_px = slide_m * (focal_px / fwd)
    assert slide_px < 2.0


def test_ankle_height_varies_enough_not_to_break_stance_detection():
    """`measure_stage.py` treats a frame as "in stance" if the ankle is no more than 0.020 m above the lowest point
    observed. A rigid-stick leg (no knee) has an ankle whose height barely changes through the cycle, so that
    threshold swallows even the SWINGING frames - counting the airborne leg as "in stance", wrecking the meaning of the
    measurement (the previous review measured 0.030 m, which is SMALLER than the 0.020 m tolerance). Require the ankle height to change clearly more than
    that tolerance through the cycle - thanks to the knee bend during the swing (`WALK_KNEE_SWING_DEG`, see
    `figure._walk_leg_schedule`).
    """
    h = 1.2
    fig = figure.build_figure(h)
    acts = figure.build_actions(h, _WALK_FPS)
    ankle_z = [
        _chain_tail_positions(fig, acts, f, _WALK_CHAIN_R)["shin_r"][1]
        for f in _walk_stance_and_swing_frames()
    ]
    travel = max(ankle_z) - min(ankle_z)
    assert travel > 3 * 0.020, "the range must be clearly larger than measure_stage's 0.020 m 'standing still' tolerance"


def test_stride_matches_the_simulated_distance_per_cycle():
    """`stride_m` must equal exactly the distance the toe (tail of bone `foot_r`) covers from heel strike
    to toe-off (one step, see `walk_stride_m`), doubled for the two steps in a cycle - re-simulated with the
    independent FK above, without calling private functions, so the formula never drifts from the real
    geometry without some test complaining.
    """
    h = 1.2
    fig = figure.build_figure(h)
    acts = figure.build_actions(h, _WALK_FPS)
    frames = _walk_stance_and_swing_frames()
    toe_heel_strike = _chain_tail_positions(fig, acts, frames[0], _WALK_CHAIN_R)["foot_r"][0]
    toe_toe_off = _chain_tail_positions(fig, acts, frames[2], _WALK_CHAIN_R)["foot_r"][0]
    step_m = abs(toe_heel_strike - toe_toe_off)
    assert acts["walk"]["stride_m"] == pytest.approx(2.0 * step_m, rel=1e-6)


def test_stride_scales_with_height():
    a = figure.build_actions(1.0, 25)["walk"]["stride_m"]
    b = figure.build_actions(2.0, 25)["walk"]["stride_m"]
    assert b == pytest.approx(a * 2.0)


def test_the_four_talk_gestures_are_distinct():
    """spec §6.4 demands >= 4 distinct gesture clips; if they are alike you count 4 but they still look like one."""
    acts = figure.build_actions(1.2, 25)
    signatures = [tuple(sorted((k["bone"], tuple(k["rot_deg"])) for k in acts[n]["keys"]))
              for n in ("talk_a", "talk_b", "talk_c", "talk_d")]
    assert len(set(signatures)) == 4


def test_actions_are_json_serialisable():
    json.dumps(figure.build_actions(1.2, 25))


def test_every_action_has_at_least_one_keyframe():
    """Every action must have at least one keyframe. An empty action is rejected by figure_builder.py with a
    SystemExit, blocking the whole placeholder path (bug of 2026-09-25: idle = {} generated an action
    with no fcurve, blocking the placeholder). This test catches any static pose with empty angles."""
    acts = figure.build_actions(1.2, 25)
    for name, act in acts.items():
        assert len(act["keys"]) > 0, f"action '{name}' has no keyframe - figure_builder would reject it"


def test_every_action_keys_every_bone_at_every_mark():
    """Every action must key EVERY bone at EVERY frame mark - D-044.

    An NLA strip in REPLACE mode only overrides the CHANNELS its action has, so an action missing a bone lets that
    bone fall through to the track below, where the PREVIOUS strip still HOLD_FORWARDs its final pose.
    Measured on the Step 0-bis render pass: `idle` keyed only `root` so `soi` kept `upper_arm_r/l = -30`,
    `torso = -5` of `talk_d` for the rest of the scene - the character did not have a single frame in a true rest
    pose after it finished walking. No error raised an alarm: the action is valid, the strip is valid, only the pose is
    not fully defined.

    Check each MARK, not just each action: an action that keys all bones at frame 1 but misses some at frame 2
    still leaks in exactly the same way in the second half of the strip.
    """
    acts = figure.build_actions(1.2, _WALK_FPS)
    missing = {}
    for clip, act in acts.items():
        by_mark: dict[int, set[str]] = {}
        for k in act["keys"]:
            by_mark.setdefault(k["frame"], set()).add(k["bone"])
        for mark, bones in sorted(by_mark.items()):
            if bones != set(figure.BONE_NAMES):
                missing[f"{clip}@{mark}"] = sorted(set(figure.BONE_NAMES) - bones)
    assert not missing, f"actions missing bones: {missing}"


def test_idle_is_a_true_rest_pose_every_bone_at_zero():
    """`idle` must be a TRUE rest pose: every bone at 0 degrees, not just `root`.

    This is the concrete case where the bug above shows most clearly - `idle` is the base clip covering most of every scene's
    duration, so any bone it lacks keeps the pose of the preceding clip for almost the whole scene.
    """
    keys = figure.build_actions(1.2, _WALK_FPS)["idle"]["keys"]
    nonzero = [k for k in keys if any(abs(v) > 1e-9 for v in k["rot_deg"])]
    assert not nonzero, f"idle has bones that are not at 0 degrees: {nonzero}"
    assert {k["bone"] for k in keys} == set(figure.BONE_NAMES)

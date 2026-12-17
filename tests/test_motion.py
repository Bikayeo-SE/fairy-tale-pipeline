"""motion: the path + distance-driven phase, pose tweens, breath/talk/listen layers, actions, visemes."""

import math
from dataclasses import replace
from itertools import pairwise

import pytest

from storyforge.animate import motion
from storyforge.core.config import load_rig
from storyforge.ingest.script_parser import SceneChar

RCFG = load_rig()
HUM = RCFG.bodies["humanoid"]
# height_rig, feet_dy_rig, left/right extent from the pivot, then the bone geometry so FK can lock the support foot.
# A fake rig: the hip (0, 0) is the root pivot, the knees are +-40 px sideways and 200 px down, the ankles another 200 px down - the lowest
# limb tip is at y=400 (rig) when standing straight, so feet_dy_rig (bottom of the alpha bbox - root pivot) MUST be 400 so that the
# bbox really wraps down to the feet (feet_dy_rig=350 used to make the "foot" come out 56 px below the ground).
GEOM = motion.PuppetGeom(
    height_rig=800.0, feet_dy_rig=400.0, ext_left_rig=200.0, ext_right_rig=200.0,
    root="torso", flipped=False,
    parents={"torso": None, "head": "torso", "thigh_near": "torso", "shin_near": "thigh_near",
             "thigh_far": "torso", "shin_far": "thigh_far", "upper_arm_near": "torso",
             "forearm_near": "upper_arm_near", "upper_arm_far": "torso", "forearm_far": "upper_arm_far"},
    pivots={"torso": (0.0, 0.0), "head": (0.0, -150.0), "thigh_near": (0.0, 0.0), "shin_near": (40.0, 200.0),
            "thigh_far": (0.0, 0.0), "shin_far": (-40.0, 200.0), "upper_arm_near": (30.0, -120.0),
            "forearm_near": (60.0, -20.0), "upper_arm_far": (-30.0, -120.0), "forearm_far": (-60.0, -20.0)},
    tips={"torso": (0.0, -150.0), "head": (0.0, -250.0), "thigh_near": (40.0, 200.0), "shin_near": (40.0, 400.0),
          "thigh_far": (-40.0, 200.0), "shin_far": (-40.0, 400.0), "upper_arm_near": (60.0, -20.0),
          "forearm_near": (90.0, 60.0), "upper_arm_far": (-60.0, -20.0), "forearm_far": (-90.0, 60.0)},
    # A1: the leg bone chain (foot_bones + the bones between them and the root) - torso_sy (breathing) does not propagate here.
    no_scale_bones=frozenset({"thigh_near", "shin_near", "thigh_far", "shin_far"}),
)
CW = 1296.0

# A fake rig for body "bird" (test_bird_flies...): the body (0, 0) is the root pivot = body_center, the legs (`legs`)
# are also "from" body_center (as the humanoid's thigh shares a pivot with the torso), so the feet touch the ground at exactly
# feet_dy_rig, matching the old geometry (400, 150, 100, 100) this test used before Task 4.
BIRD_GEOM = motion.PuppetGeom(
    height_rig=400.0, feet_dy_rig=150.0, ext_left_rig=100.0, ext_right_rig=100.0,
    root="body", flipped=False,
    parents={"body": None, "head": "body", "wing": "body", "tail": "body", "legs": "body"},
    pivots={"body": (0.0, 0.0), "head": (0.0, -80.0), "wing": (20.0, -40.0), "tail": (-20.0, -40.0), "legs": (0.0, 0.0)},
    tips={"body": (0.0, -80.0), "head": (0.0, -140.0), "wing": (80.0, -40.0), "tail": (-80.0, -40.0), "legs": (0.0, 150.0)},
    no_scale_bones=frozenset({"legs"}),  # A1: foot_bones = [legs], a direct child of the root ("body")
)

# A fake rig for body "humanoid_robe": arms/head/torso copied verbatim from GEOM (same pivots), the lower body is a single
# `skirt` piece (pivot = hip = root pivot, like the humanoid's thigh) and the two feet are children of `skirt`.
ROBE_GEOM = motion.PuppetGeom(
    height_rig=800.0, feet_dy_rig=400.0, ext_left_rig=200.0, ext_right_rig=200.0,
    root="torso", flipped=False,
    parents={"torso": None, "head": "torso", "upper_arm_near": "torso", "forearm_near": "upper_arm_near",
             "upper_arm_far": "torso", "forearm_far": "upper_arm_far", "skirt": "torso",
             "foot_near": "skirt", "foot_far": "skirt"},
    pivots={"torso": (0.0, 0.0), "head": (0.0, -150.0), "upper_arm_near": (30.0, -120.0),
            "forearm_near": (60.0, -20.0), "upper_arm_far": (-30.0, -120.0), "forearm_far": (-60.0, -20.0),
            "skirt": (0.0, 0.0), "foot_near": (0.0, 200.0), "foot_far": (0.0, 200.0)},
    tips={"torso": (0.0, -150.0), "head": (0.0, -250.0), "upper_arm_near": (60.0, -20.0),
          "forearm_near": (90.0, 60.0), "upper_arm_far": (-60.0, -20.0), "forearm_far": (-90.0, 60.0),
          "skirt": (0.0, 200.0), "foot_near": (30.0, 400.0), "foot_far": (-30.0, 400.0)},
    # A1: foot_bones = [foot_near, foot_far], children of skirt (a child of the root) - all three are exempt from scaling.
    no_scale_bones=frozenset({"skirt", "foot_near", "foot_far"}),
)

# A fake rig for body "quadruped" (used by the dead-window test on all four bodies, item 2 of the idle review
# 2026-09-23): the body "body" (0, 0) is the root pivot = the SHOULDER (the "shoulder" point of gems_assets.py/stubs.py),
# and the head/tail/four legs are all direct children of "body" (no intermediate joint). The body is HORIZONTAL (shoulder ->
# hip along the x axis, unlike the vertical shoulder -> hip axis of GEOM/ROBE_GEOM): the "body" tip sits at the hip
# (-200, 0), different from the pivot's (0, 0) - before 2026-09-23 (review round 2, item 5) these two values COINCIDED
# (a root bone of length 0), unlike the other three fixtures. The four legs do NOT share one pivot like
# GEOM's thigh_near/thigh_far: each leg has its OWN pivot (matching the four keypoints front_near_root/
# front_far_root/back_near_root/back_far_root of the real rig, not a shared "hip"), and touches the ground straight down at
# feet_dy_rig=150 FROM that own pivot - near is offset forward/back (along the walking
# direction) from far of the same front/back pair, so the four legs/two legs of a pair are clearly separate instead of
# having pivot AND tip coincide as before.
QUAD_GEOM = motion.PuppetGeom(
    height_rig=400.0, feet_dy_rig=150.0, ext_left_rig=180.0, ext_right_rig=180.0,
    root="body", flipped=False,
    parents={"body": None, "head": "body", "tail": "body",
             "front_far": "body", "back_far": "body", "front_near": "body", "back_near": "body"},
    pivots={"body": (0.0, 0.0), "head": (30.0, -20.0), "tail": (-220.0, -10.0),
            "front_near": (60.0, 40.0), "front_far": (0.0, 40.0),
            "back_near": (-140.0, 40.0), "back_far": (-200.0, 40.0)},
    tips={"body": (-200.0, 0.0), "head": (140.0, -70.0), "tail": (-360.0, -80.0),
          "front_near": (60.0, 190.0), "front_far": (0.0, 190.0),
          "back_near": (-140.0, 190.0), "back_far": (-200.0, 190.0)},
    # A1: all four legs are foot_bones, direct children of the root ("body").
    no_scale_bones=frozenset({"front_near", "front_far", "back_near", "back_far"}),
)


def flat_ground(x):
    return (2000.0, 900.0)  # feet_y px, height px - independent of x


def spec(**kw):
    base = {
        "char": "a", "body": "humanoid", "pose": "standing", "motion": None, "actions": [], "pos": "left", "x_rest": 388.8,
        "columns": {"left": 388.8, "center": 648.0, "right": 907.2}, "facing_left": False, "talk": [], "others_talk": [], "visemes": [], "vlen": 4.0,
    }
    base.update(kw)
    return motion.CharSpec(**base)


def test_ramp_profile_preserves_distance():
    """A cosine ramp at both ends: covers exactly 1 unit of distance, symmetric, monotonically increasing."""
    for r in (0.0, 0.1, 0.5):
        assert motion.ramp_profile(0.0, r) == pytest.approx(0.0)
        assert motion.ramp_profile(1.0, r) == pytest.approx(1.0)
        assert motion.ramp_profile(0.5, r) == pytest.approx(0.5)
        vals = [motion.ramp_profile(i / 50, r) for i in range(51)]
        assert all(b >= a - 1e-9 for a, b in pairwise(vals))


def test_segment_time_preserves_distance():
    """T = d/v + ramp_s when the ramp fits; a segment shorter than the ramp has a ramp of only half the segment."""
    assert motion.segment_time(1000.0, 500.0, 0.3) == (pytest.approx(2.3), pytest.approx(0.3))
    assert motion.segment_time(50.0, 500.0, 0.3) == (pytest.approx(0.2), pytest.approx(0.1))
    assert motion.segment_time(0.0, 500.0, 0.3) == (0.0, 0.0)


def test_velocity_starts_and_ends_at_zero():
    """No jump to top speed within one frame: the speed difference between two adjacent frames is bounded by
    2 x v_max x dt / ramp (the upper bound of the cosine ramp's derivative is pi/2; 2 is taken for margin)."""
    s = spec(pose="walking", motion="enter_left", vlen=8.0)
    frames = motion.plan_char(s, HUM, RCFG, GEOM, flat_ground, CW, 1080.0)
    dt = 1.0 / RCFG.fps
    vel = [abs(b.x - a.x) / dt for a, b in pairwise(frames)]
    vmax = max(vel)
    assert vel[0] < vmax * 0.25
    bound = 2 * vmax * dt / RCFG.move_ramp_s
    assert max(abs(b - a) for a, b in pairwise(vel)) <= bound


def test_velocity_starts_and_ends_at_zero_mid_scene():
    """The invariant in the test above applies to EVERY movement segment, not just the walk_in at the start of the scene - the task
    requires a cosine ramp at both ends of EACH segment. A walk_to_* segment starting mid-scene (from actions) goes through the `moves`
    loop branch of `_path`, which differs from the walk_in `in_` branch - it needs its own check because the two branches call
    `segment_time`/build `_Segment` independently."""
    s = spec(actions=[motion.ActionAt(1.0, "walk_to_right")], vlen=4.0)
    frames = motion.plan_char(s, HUM, RCFG, GEOM, flat_ground, CW)
    dt = 1.0 / RCFG.fps
    vel = [abs(b.x - a.x) / dt for a, b in pairwise(frames)]
    vmax = max(vel)
    bound = 2 * vmax * dt / RCFG.move_ramp_s
    assert max(abs(b - a) for a, b in pairwise(vel)) <= bound


def test_eval_keys_periodic_cosine():
    keys = [(0.0, 10.0), (0.5, -10.0), (1.0, 10.0)]
    assert motion.eval_keys(keys, 0.0) == 10 and motion.eval_keys(keys, 0.5) == -10 and motion.eval_keys(keys, 1.0) == 10
    assert motion.eval_keys(keys, 0.25) == pytest.approx(0.0) and motion.eval_keys(keys, 1.25) == pytest.approx(0.0)
    assert motion.cosine(0) == 0 and motion.cosine(1) == 1 and motion.cosine(0.5) == pytest.approx(0.5)


def test_off_x_uses_camera_window_as_reference():
    """The character starts beyond the edge of the CAMERA WINDOW, not beyond the canvas edge: the canvas is wider than the
    frame only so the camera can pan/zoom, and measuring from the canvas would put half of the walk off-screen."""
    canvas_w, view_w, half_w, height = 1200.0, 1000.0, 200.0, 800.0
    off = RCFG.off_canvas_frac * height + half_w
    assert motion._off_x("left", RCFG, height, canvas_w, view_w, half_w) == pytest.approx(100.0 - off)
    assert motion._off_x("right", RCFG, height, canvas_w, view_w, half_w) == pytest.approx(1100.0 + off)


@pytest.mark.parametrize("fmt", ["horizontal", "vertical"])
@pytest.mark.parametrize("pos", ["left", "center", "right"])
def test_walk_in_reaches_at_least_92_percent_every_format_every_column(fmt, pos):
    """>= 92 % of the distance of a walk_in must lie inside the camera window, measured on REAL geometry (not the fake
    GEOM/CW used by the other tests in this file) - BOTH formats, ALL THREE columns, not just one column
    of horizontal as in the previous version.

    B3 (final branch review): the previous version pinned `700.0` as the "REAL height at this column" of horizontal,
    but the real `h_near` is 777.6 px (= output[1] x layout.height.near = 1080 x 0.72, config/animate.yaml)
    - an invented number, not measured from the config. Fixed to take ALL geometry (`layout.column_x`, `layout.height`,
    `camera.zoom_min`, `canvas_scale`) from the config itself through `layout`/`load_animate`/`load_style`. This is
    NOT "re-reading the source the code under test also reads": the code under test (`_off_x`/`_path`) only receives px that are
    already computed, whereas this is the LAYOUT GEOMETRY (layout/camera/canvas) - a completely different source, not guarding
    itself.

    After A2 (`off_canvas_frac` 0.1 -> 0.04) every format x column combination must reach >= 92 % (measured: the worst is
    vertical left/right ~ 93.1 %, see config/rig.yaml). It enters from the edge on the SAME SIDE as the target column (left -> from the left,
    right -> from the right) because that is the SHORTEST walk - the worst visible fraction."""
    from storyforge.animate import layout
    from storyforge.core.config import load_animate, load_style

    acfg = load_animate()
    st = load_style().for_format(fmt)
    output = tuple(st.render.output)
    canvas_w, _ = layout.canvas_size(output, acfg.canvas_scale)
    view_w = output[0] / acfg.camera.zoom_min
    h = output[1] * acfg.layout_for(fmt).height["near"]  # near depth, humanoid height_mult=1.0
    x_rest = layout.column_x(pos, fmt, output, acfg)
    columns = {p: layout.column_x(p, fmt, output, acfg) for p in ("left", "center", "right")}
    side = "right" if pos == "right" else "left"  # same side as the target column = the shortest walk (the worst case)

    def ground(x: float) -> tuple[float, float]:
        return 2000.0, h

    lo, hi = (canvas_w - view_w) / 2, (canvas_w + view_w) / 2
    half_w = (GEOM.ext_left_rig + GEOM.ext_right_rig) / 2 * h / GEOM.height_rig
    s = spec(pose="walking", motion=f"enter_{side}", vlen=8.0, x_rest=x_rest, columns=columns)
    frames = motion.plan_char(s, HUM, RCFG, GEOM, ground, canvas_w, view_w)
    xs = [f.x for f in frames]
    total = sum(abs(b - a) for a, b in pairwise(xs))
    seen = sum(
        abs(b - a) for a, b in pairwise(xs)
        if (max(a, b) + half_w > lo if side == "left" else min(a, b) - half_w < hi)
    )
    assert total > 0 and seen / total >= 0.92, f"{fmt}/{pos}: only {seen / total * 100:.2f}% of the walk is visible"


def test_off_x_adds_pan_amplitude_when_camera_not_hold():
    """Final branch review item 1: `_off_x` used to take the STATIC window at zoom_min as its reference - but the camera
    `pan_left`/`pan_right` also drifts the window by +-pan_frac*(CW-W)/2 around that centre (`presets._pan_x`), and the character
    layer shifts further by its own parallax (`compose.py` adds -(parallax-1)*offset(t)).
    The correct reference is the WIDEST window the scene still sweeps to: widen by `pan_margin = pan_amp * parallax / 2`
    (see `presets.pan_amplitude_px`, `puppet_render.render_scene`).

    The real measurement (config/animate.yaml, config/style.yaml, format vertical, `pan_left`, depth `mid`) matches exactly
    the case the reviewer built: without `pan_margin` the stroke edge intrudes ~26.4 px into the fully panned window - the production
    code (after the fix) no longer intrudes; setting `pan_margin=0` by hand (simulating the code BEFORE the fix) must intrude by
    exactly that much again.

    Mutation test: call `_off_x` with `pan_margin=0` even though the scene pans -> the assert below must go RED."""
    from storyforge.animate import layout, presets
    from storyforge.core.config import load_animate, load_style

    acfg = load_animate()
    fmt = "vertical"
    st = load_style().for_format(fmt)
    output = tuple(st.render.output)
    canvas = layout.canvas_size(output, acfg.canvas_scale)
    canvas_w, _ = canvas
    view_w = output[0] / acfg.camera.zoom_min
    h = output[1] * acfg.layout_for(fmt).height["near"]
    half_w = (GEOM.ext_left_rig + GEOM.ext_right_rig) / 2 * h / GEOM.height_rig

    amp = presets.pan_amplitude_px("pan_left", output, canvas, acfg.camera)
    assert amp > 0  # a real panning scene must have an amplitude > 0, otherwise this test is meaningless
    depth = "mid"
    pan_margin = amp * acfg.parallax[depth] / 2

    xc = (canvas_w - view_w) / 2
    window_left_when_fully_panned_left = xc - amp / 2  # left edge of the window at t = vlen (pan_left), see _pan_x

    edge_fixed = motion._off_x("left", RCFG, h, canvas_w, view_w, half_w, pan_margin) + half_w
    assert edge_fixed == pytest.approx(window_left_when_fully_panned_left - RCFG.off_canvas_frac * h)
    assert edge_fixed <= window_left_when_fully_panned_left, "the stroke edge still intrudes into the panned window even with pan_margin added"

    edge_before_fix = motion._off_x("left", RCFG, h, canvas_w, view_w, half_w, 0.0) + half_w
    assert edge_before_fix > window_left_when_fully_panned_left, "meaningless test: cannot tell whether pan_margin is present"
    # how much it intrudes (the code BEFORE the fix, STATIC reference at xc): amp/2 (how far the window has drifted) minus the existing margin
    # off_canvas_frac*h - NOT pan_margin (pan_margin is also multiplied by the parallax factor).
    assert edge_before_fix - window_left_when_fully_panned_left == pytest.approx(amp / 2 - RCFG.off_canvas_frac * h)

    # Wiring to plan_char: walk_out_left ends exactly at the off_x with pan_margin added (measured on a long vlen so
    # the movement segment reaches its target before the end of the scene - the allowed error is the distance covered in ONE frame, both on the
    # character side (the cosine ramp has not fully reached the target) and the window side (not yet fully panned at exactly t = vlen)).
    x_rest = layout.column_x("left", fmt, output, acfg)
    columns = {p: layout.column_x(p, fmt, output, acfg) for p in ("left", "center", "right")}

    def ground(x: float) -> tuple[float, float]:
        return 2000.0, h

    s = spec(pose="walking", motion="walk_out_left", vlen=8.0, x_rest=x_rest, columns=columns)
    frames = motion.plan_char(s, HUM, RCFG, GEOM, ground, canvas_w, view_w, pan_margin)
    cyc = HUM.cycles[HUM.locomotion]
    v = cyc.stride_frac * h / cyc.cycle_s
    tol = v / RCFG.fps + amp * (1.0 / RCFG.fps) / s.vlen  # 1 frame: the character + the window have both not quite reached the extreme
    assert frames[-1].x == pytest.approx(motion._off_x("left", RCFG, h, canvas_w, view_w, half_w, pan_margin), abs=tol)


def test_walk_in_invisible_distance_equals_off_canvas_frac_times_height():
    """The invariant `_off_x` really guarantees (not a percentage, which depends on geometry):
    the invisible walk distance of a walk_in is always exactly off_canvas_frac x height - half_w and all other
    geometry cancel out in the algebra (see the `_off_x` docstring). Measured as the sum of the steps NOT visible (stroke edge
    + half_w not yet beyond the window edge); the allowed error is one frame step because of discrete sampling at `fps`.
    An extra comparison: doubling off_canvas_frac must also double the invisible distance - otherwise some
    compensating constant could coincide by accident with the first measurement."""
    view_w = 1080.0
    lo = (CW - view_w) / 2
    h = flat_ground(0.0)[1]
    half_w = (GEOM.ext_left_rig + GEOM.ext_right_rig) / 2 * h / GEOM.height_rig
    cyc = HUM.cycles[HUM.locomotion]
    frame_step = cyc.stride_frac * h / cyc.cycle_s / RCFG.fps  # distance covered in one frame, used as the allowed error

    def invisible_dist(rcfg) -> float:
        fr = motion.plan_char(spec(pose="walking", motion="enter_left"), HUM, rcfg, GEOM, flat_ground, CW, view_w)
        xs = [f.x for f in fr]
        total = sum(abs(b - a) for a, b in pairwise(xs))
        seen = sum(abs(b - a) for a, b in pairwise(xs) if max(a, b) + half_w > lo)
        return total - seen

    inv = invisible_dist(RCFG)
    assert inv == pytest.approx(RCFG.off_canvas_frac * h, abs=frame_step)

    rcfg2 = RCFG.model_copy(update={"off_canvas_frac": RCFG.off_canvas_frac * 2})
    inv2 = invisible_dist(rcfg2)
    assert inv2 == pytest.approx(2 * inv, abs=2 * frame_step)  # doubling off_canvas_frac -> doubling the invisible distance


def test_resolve_at():
    ls = {0: 0.4, 1: 1.7}
    assert motion.resolve_at(1.2, ls, 4.0, 0.4) == 1.2 and motion.resolve_at("line:1", ls, 4.0, 0.4) == 1.7
    assert motion.resolve_at("end", ls, 4.0, 0.4) == pytest.approx(4.0 - 0.4 - 0.6)
    with pytest.raises(ValueError, match="line:2"):
        motion.resolve_at("line:2", ls, 4.0, 0.4)
    with pytest.raises(ValueError, match="exceeds"):
        motion.resolve_at(5.0, ls, 4.0, 0.4)


def test_support_foot_stays_on_ground_through_step_cycle():
    """The foot lock must cancel EXACTLY what the step cycle (thigh swinging +-25 deg) lifts the limb tip by - no more, no less.
    Since Task 1 (the motion-grounding design spec, section 2.5): the base side uses the SAME
    torso_sy as the current side, so breathing is no longer cancelled by the foot lock -
    the limb tip may bob slightly with the breathing rhythm (as before the support-foot lock) and that amplitude
    SHOWS in the measured limb tip. So we cannot compare "the limb tip in this frame against that frame" (the version before the bug
    fix) - we must compare the MEASURED limb tip (using `f.angles`, with the step cycle) against the limb tip COMPUTED independently from the
    base formula at the EXACT breath phase of that frame (using the base pose angles - here the pose "walking" does not change,
    so the base is always empty - with the SAME `f.torso_sy`, and the same `const_y` which is constant because the floor is flat/root_dy=0/no
    hop). By the algebra of `plan_char`, these two sides MUST coincide exactly at every frame - a non-zero difference
    means the step-cycle compensation does not match what it just lifted (a thigh rotating +-25 deg lifts the foot,
    the character looks like it is skating)."""
    from storyforge.animate import rig as rig_mod

    s = spec(pose="walking", motion="enter_left", vlen=6.0)
    frames = motion.plan_char(s, HUM, RCFG, GEOM, flat_ground, CW, 1080.0)
    feet = HUM.foot_bones

    def low(angles, torso_sy):
        m = rig_mod.fk_matrices(GEOM.parents, GEOM.pivots, angles, GEOM.flipped, GEOM.root, torso_sy, GEOM.no_scale_bones)
        return max(rig_mod.apply(m[b], *GEOM.tips[b])[1] for b in feet)

    feet_y, h = flat_ground(0.0)
    scale0 = h / GEOM.height_rig
    const_y = feet_y - GEOM.feet_dy_rig * scale0  # root_dy = 0 (pose "walking"), no hop/shake
    pivot = GEOM.pivots[GEOM.root][1]
    diffs = []
    for f in frames:
        actual = f.y + (low(f.angles, f.torso_sy) - pivot) * f.scale  # the real limb tip, using the angles WITH the step cycle
        expected = const_y + (low({}, f.torso_sy) - pivot) * f.scale  # the base limb tip at the same breath phase
        diffs.append(actual - expected)
    # "exactly coincident" means every difference is close to 0, not a small spread around some
    # non-zero constant (`max - min` would miss that case). Measured: the differences are ~+-2.3e-13 (float rounding noise),
    # so `max(abs(d))` is stricter than `max - min` at no cost.
    assert max(abs(d) for d in diffs) < 1e-6


def test_root_bob_while_walking_documents_current_state_unconfirmed_by_eye():
    """SPECIFIES THE CURRENT STATE; IT DOES NOT CLAIM THIS NUMBER IS GOOD. `cycles.walk.keys.shin_*` does not bend the shin
    in the stance phase (it stays at 0 deg for most of the cycle, bending only briefly around the swing phase), so the hip traces the arc of
    a "stiff leg" of ~400 rig px rotating +-25 deg around the hip pivot - the result is a root bob of ~64.39 px (~ 8.05 %
    of `GEOM.height_rig` = 800, NOT a % of the canvas height 900) per step cycle, ~5x the removed
    `root_bob_frac` constant (0.015 -> 13.5 px) (motion-grounding design, section 2.5). This number IS present in the code,
    measured directly with FK (not through `plan_char`, to avoid mixing in the cosine ramp/
    breath/discrete sampling by fps) - it has NOT been confirmed by eye on a real render (this machine
    has no ffmpeg).

    The band 60.0 < bob < 70.0 ONLY guards the THIGH amplitude: the root bob amplitude is determined by the STANCE leg (thigh at ~0 deg, i.e. when
    vertical) which decides the `max` limb tip, and this band is quite sensitive to it - measured: adding +-1.5 deg to the
    thigh amplitude (the original +-25 deg) already pushed bob out of 60-70 (e.g. +1.5 deg -> 70.16 px). This band does NOT guard
    `shin_*`: direct measurement shows that multiplying ALL the `shin_near`/`shin_far` keys by 0 (dropping the knee bend altogether) gives
    bob = 63.42 px, and multiplying by 2 also gives 63.42 px - both still fall in the band, because in this cycle at every
    moment when one leg bends its knee the other leg is always straight (thigh ~ 0 deg) and is the one that decides
    the `max` (lowest limb tip), so `shin_*` has no chance to show up through this `bob` measurement. The second assert
    below makes up for that by guarding `_lowest_tip_y` directly at two fixed phases (0.125 and 0.625)
    where the shin is clearly bent (~17.5 deg) - there both the 0 and the 2 multipliers deviate by ~9 px from the original measurement, enough to
    turn the test red when `shin_*` changes too."""
    from storyforge.animate import rig as rig_mod

    cyc = HUM.cycles["walk"]
    h = flat_ground(0.0)[1]
    scale = h / GEOM.height_rig

    def low(angles):
        m = rig_mod.fk_matrices(GEOM.parents, GEOM.pivots, angles, GEOM.flipped, GEOM.root, 1.0)
        return max(rig_mod.apply(m[b], *GEOM.tips[b])[1] for b in HUM.foot_bones)

    base = low({})
    n = 1000
    ys = []
    for i in range(n):
        phase = i / n
        angles = {bone: motion.eval_keys(keys, phase) for bone, keys in cyc.keys.items()}
        ys.append(-(low(angles) - base) * scale)  # sign as in production: y -= (low - low_base) * scale
    bob = max(ys) - min(ys)
    assert 60.0 < bob < 70.0, f"root bob amplitude while walking = {bob:.2f} px - outside the current-state band of 60-70 px, cycles.walk.keys has just changed (a person must look at a real render again before the band is updated)"

    # Makes up for the `bob` above being sensitive only to the thigh amplitude (see the docstring): guard the lowest limb tip directly
    # (`_lowest_tip_y`, not through the `max - min` of `bob`) at two phases where `shin_*` is clearly bent
    # (~17.5 deg), so a mutation of the knee-bend amplitude/phase offset is also caught. `expected` is measured directly with
    # `_lowest_tip_y(GEOM, angles, 1.0, HUM.foot_bones)` using the current `cycles.walk.keys`.
    for phase, expected in ((0.125, 402.7014888873943), (0.625, 378.4085491003299)):
        angles = {bone: motion.eval_keys(keys, phase) for bone, keys in cyc.keys.items()}
        got = motion._lowest_tip_y(GEOM, angles, 1.0, HUM.foot_bones)
        assert got == pytest.approx(expected, abs=0.05), (
            f"lowest limb tip (rig) at phase {phase} = {got:.4f} px - deviates from the measured {expected} px, "
            "cycles.walk.keys.shin_* has just changed"
        )


def test_sitting_is_not_pulled_down_by_foot_lock():
    """The foot lock takes a DIFFERENCE against the base pose, so the root_dy of sitting essentially keeps its effect.
    Since Task 1 (motion-grounding design, section 2.5): the base side uses the SAME
    torso_sy as the current side (no longer forced to 1.0), so when `angles` is identical to `base_angles` the foot-lock
    difference cancels to exactly 0. But since Task 5, in the first frame (t=0, standing still so w_idle=1) the idle layer has
    tilted `torso` - and `torso` is both the root and the lean_bone of the humanoid, so that angle rotates BOTH legs
    around the SAME root pivot (0,0); a straight leg (standing, thigh=0 deg) and a bent leg (sitting, thigh=-80 deg)
    react differently to the same tilt -> a small residue remains BEYOND the pure root_dy x height
    (no longer exactly 0 as before Task 5). Measured at t=0 (default char "a", fixed bphase):
    offset 274.5787563404938 px = 270.0 px (root_dy x height) + ~4.58 px of idle residue. Anchor it absolutely
    with the measured number (deterministic through crc32); the upper bound for the residue comes from a physical estimate: rotating a limb-tip
    radius of ~402 px (measured on the standard GEOM geometry) by sway_deg=2 deg -> ~14 px (radians x radius), take 15 px
    as a meaningful bound - far below any big error (e.g. a forgotten root_dy would be off by ~270 px).

    A1 (2026-09-24): re-measured after torso_sy (breathing) stopped propagating down to the legs - the residue now comes only from
    the idle torso tilt, no longer mixed with thigh stretching caused by breathing (before A1: 274.5787563404938; off by ~2e-3 px)."""
    stand = motion.plan_char(spec(pose="standing", vlen=2.0), HUM, RCFG, GEOM, flat_ground, CW, 1080.0)
    sit = motion.plan_char(spec(pose="sitting", vlen=2.0), HUM, RCFG, GEOM, flat_ground, CW, 1080.0)
    dy = HUM.poses["sitting"].root_dy * flat_ground(0.0)[1]
    assert sit[0].y - stand[0].y == pytest.approx(274.57853778381946, abs=1e-6)
    assert abs(sit[0].y - stand[0].y - dy) < 15.0  # the idle residue from the torso tilt, not a wrong root_dy


def test_frame_has_contact_y():
    """contact_y = the GROUND at the x column of that frame (Task 4: it does NOT add the `dy` of the hop/shake effects - the ground
    does not bounce with the character). The old test used `flat_ground` (independent of x) and no spec
    had motion "hop", so dropping `+ dy` in production earlier would still have stayed green, guarding nothing. Guard it for real with
    two parts: (1) a SLOPED floor (dependent on x) to check that contact_y follows the x column in every frame; (2) a spec
    with motion="hop" to check that contact_y stays still while f.y (the root) bounces with the effect.

    IMPORTANT for the shadow drawing in a later task: production computes `contact_y = ground_at(x)[0]` with `x` being the
    STROKE CENTRE (the column used to look up `ground_at`), while `f.x` is the PIVOT, offset by `centre_dx_rig * scale`
    (`f.x = x + dx - centre_dx_rig * scale`). `contact_y` follows the STROKE CENTRE, NOT the pivot. With `GEOM`
    (ext_left_rig == ext_right_rig) the two coincide because `centre_dx_rig == 0`, so comparing directly against
    `sloped_ground(f.x)` slipped through and guarded nothing - add a part using OFF-CENTRE geometry (like the
    wolf: `ext_left_rig=100, ext_right_rig=300`) to pin the invariant: compare against `sloped_ground` at the stroke
    centre recovered from `f.x + centre_dx_rig * f.scale` (not at `f.x`) - measured up to 56.25 px of difference
    if it is wrongly compared at `f.x`."""

    def sloped_ground(x):
        return (2000.0 - 0.5 * x, 900.0)  # sloped floor: the larger x is, the higher the ground (feet_y)

    frames = motion.plan_char(spec(motion="walk_in_right", vlen=6.0), HUM, RCFG, GEOM, sloped_ground, CW, 1080.0)
    # centre_dx_rig == 0 for GEOM (ext_left_rig == ext_right_rig) so the stroke centre == pivot == f.x here.
    assert all(f.contact_y == pytest.approx(sloped_ground(f.x)[0]) for f in frames)
    assert len({round(f.x, 1) for f in frames}) > 5  # really walks through many different x columns during the scene

    # OFF-CENTRE geometry (like the wolf): centre_dx_rig = (300 - 100) / 2 = 100 != 0, so f.x (the pivot) is offset
    # from the stroke centre - contact_y must follow the STROKE CENTRE (recovered with f.x + centre_dx_rig * f.scale), not
    # f.x.
    off_centre = replace(GEOM, ext_left_rig=100.0, ext_right_rig=300.0)
    centre_dx_rig = (off_centre.ext_right_rig - off_centre.ext_left_rig) / 2
    off_frames = motion.plan_char(spec(motion="walk_in_right", vlen=6.0), HUM, RCFG, off_centre, sloped_ground, CW, 1080.0)
    for f in off_frames:
        centre_x = f.x + centre_dx_rig * f.scale
        assert f.contact_y == pytest.approx(sloped_ground(centre_x)[0])
    # If it is wrongly compared at the pivot (f.x) instead of the stroke centre: it is clearly off, not a rounding error.
    assert any(abs(f.contact_y - sloped_ground(f.x)[0]) > 10 for f in off_frames)

    hop_frames = motion.plan_char(spec(motion="hop", vlen=2.0), HUM, RCFG, GEOM, flat_ground, CW)
    assert all(f.contact_y == pytest.approx(flat_ground(f.x)[0]) for f in hop_frames)  # the ground stays still...
    assert max(f.y for f in hop_frames) - min(f.y for f in hop_frames) > 10  # ...while the root bounces


def test_standing_idle_root_barely_bobs_with_idle_sway():
    """Task 1 (motion-grounding design, section 2.5): the "foot lock" reference uses the
    SAME torso_sy on both sides of the difference, so with a STATIC pose and `angles == base_angles` the foot-lock
    difference cancels to exactly 0 regardless of breathing (breathing does not change `angles`, only `torso_sy` - applied identically on both
    sides). But Task 5 added an idle layer that ONLY adds to `angles` (not to `base_angles`, which is captured before
    idle) when standing still (w_idle=1), so `angles != base_angles` and a small residue slips through the foot lock - the ROOT
    (`f.y`) is no longer perfectly still as before Task 5, but it is still VERY small compared with the original 13.5 px
    peak-to-peak error of Task 4 (motion-grounding design, section 2.5, before the support-foot lock existed). Measured (default char "a", deterministic through crc32): f.y in the first frame = 1549.216266517765
    (close to but no longer exactly 1550.0 = 2000 - 400x900/800); the peak-to-peak amplitude measured over one full sway
    cycle (vlen=10s, covering 2 cycles of 5.0s) saturates at ~1.287 px - take 2.0 px as a meaningful upper bound: clearly
    non-zero (no longer pretending to be "perfectly still") but still far below the 13.5 px of the old error.

    Idle review round 2026-09-23 (item 4): the previous version only pinned `fr[0].y` and left the rest of the
    scene open with `max - min < 2.0` (a SPREAD, not a value) - tripling `sway_period_s` (changing the cycle
    completely) does not change `fr[0].y` (t=0 does not depend on the period, only on `bphase`) and the spread over the
    same 4 s is still < 2.0, so the old test stayed green even though the period was entirely wrong. Pin BOTH `min(ys)` and `max(ys)` as well
    with real measurements at vlen=4.0 (re-measured after adding talk_env in task 1 - unchanged because spec() has no
    `talk`).

    A1 (2026-09-24): re-measured AFTER `rig.fk_matrices` stopped torso_sy (breathing) from propagating down to the legs
    (`no_scale_bones`) - the residue left here now comes ONLY from the idle sway ROTATING `torso` (the root), with no
    leg stretching from breathing mixed in any more (before A1: fr[0].y = 1549.216266517765; the new measurement is very close,
    off by ~7e-4 px - showing that breathing contributed very little compared with the rotation, but it has now been eliminated altogether, no longer
    "acceptable" but exactly 0 by design). min/max re-measured: 1548.7036706561892 /
    1549.990141283707."""
    fr = motion.plan_char(spec(), HUM, RCFG, GEOM, flat_ground, CW)
    assert len(fr) == math.ceil(4.0 * RCFG.fps)
    assert all(f.x == pytest.approx(388.8) for f in fr)
    assert all(f.scale == pytest.approx(900 / 800) for f in fr)
    ys = [f.y for f in fr]
    # Pin the ABSOLUTE values measured in the first frame AND at the min/max over the whole scene, not just the spread.
    assert fr[0].y == pytest.approx(1549.2169568468937, abs=1e-6)
    assert min(ys) == pytest.approx(1548.7036706561892, abs=1e-6)
    assert max(ys) == pytest.approx(1549.990141283707, abs=1e-6)
    assert max(ys) - min(ys) < 2.0  # a gentle bob from idle, far below the 13.5 px of the old Task 4 error
    sy = [f.torso_sy for f in fr]
    assert max(sy) > 1.0 > min(sy) and all(abs(f.angles.get("thigh_near", 0)) < 1e-9 for f in fr)
    assert {k for f in fr for k in f.angles} <= {"head", "torso", "upper_arm_near", "upper_arm_far"}  # breathing + idle


@pytest.mark.parametrize("body_name, geom", [
    ("humanoid", GEOM),
    ("humanoid_robe", ROBE_GEOM),
    ("quadruped", QUAD_GEOM),
    ("bird", BIRD_GEOM),
])
def test_idle_never_leaves_character_motionless(body_name, geom):
    """A 12 s scene with no movement: there may be no 1 s window in which every limb angle is 0, for ALL FOUR
    bodies - not just the humanoid. Before 2026-09-23 the character stood like a statue for 8.9 s out of 12.

    Idle review round 2026-09-23: the first version ran this test only for the humanoid, so a target was missed -
    `bird.idle` has no `arm_bones` (the plan assumed `flap` took care of the wings), but `flap` only runs when
    `env > 0` (flying); a PERCHED bird (`env = 0`, this scene) was perfectly motionless in 275/275 one-second windows.
    Parametrised over all four fake `PuppetGeom`s (`GEOM`/`ROBE_GEOM`/`QUAD_GEOM`/`BIRD_GEOM`) so a
    body without its own idle (like bird before) can no longer slip through."""
    body = RCFG.bodies[body_name]
    frames = motion.plan_char(spec(body=body_name, vlen=12.0), body, RCFG, geom, flat_ground, CW, 1080.0)
    limbs = [b for b in body.bones if b not in (body.root, body.head_bone)]
    n = RCFG.fps  # a 1 s window
    dead = [i for i in range(len(frames) - n)
            if all(abs(frames[j].angles.get(b, 0.0)) < 1e-6 for j in range(i, i + n) for b in limbs)]
    assert not dead


def test_idle_off_while_walking_and_phase_offset_between_two_characters():
    """env = 1 while walking means idle is 0; two chars with different names have different phases.

    Deviation from the original design: it chose
    `mid = walking[len(walking) // 6]` and asserted the lean_bone (torso) angle OF MID > 0 with the comment "the step
    cycle still runs". Measured: with the fixed parameters of this test set (CW=1296, view_w=1080, height=900,
    move_ramp_s=0.3, walk.stride_frac=0.45/cycle_s=0.7), the walk-in segment lasts exactly ~1.3298 s - and
    len(walking)//6 at vlen=8.0 falls exactly at t=1.32 s, ALMOST COINCIDING with the end of the walking segment (env is exactly
    1.0 in that frame, and in the next frame env has started to fall). This is an arithmetic coincidence between 1/6 of the total scene
    duration and the exact duration of the walking segment (8.0/6 ~ 1.333 s ~ 1.3298 s), not "the middle of the walk"
    as the comment described - and in exactly that frame torso == 0.0 (idle had not yet had time to switch on because env was still = 1.0), so the
    brief's `> 0` assert was red even though `plan_char` behaves as specified. A frame REALLY in the middle of the walk was chosen instead
    (t=0.56 s, far from both ends of the segment ~1.33 s) and the assert direction was FIXED to match the docstring "env = 1 while
    walking means idle is 0": torso must equal 0 (not > 0) while thigh_near (caused by the step cycle, not
    by idle) is still clearly non-zero - exactly the invariant the function name describes."""
    walking = motion.plan_char(spec(pose="walking", motion="enter_left", vlen=8.0), HUM, RCFG, GEOM, flat_ground, CW, 1080.0)
    mid = next(f for f in walking if 0.55 < f.t < 0.65)  # right in the middle of the walk (~1.33 s), env already saturated at 1
    assert abs(mid.angles.get("thigh_near", 0.0)) > 10  # the step cycle still runs
    assert mid.angles.get(HUM.lean_bone, 0.0) == 0.0  # env = 1 -> idle is fully off, the torso gets no extra offset
    a = motion.plan_char(spec(char="a", vlen=4.0), HUM, RCFG, GEOM, flat_ground, CW, 1080.0)
    b = motion.plan_char(spec(char="zzz", vlen=4.0), HUM, RCFG, GEOM, flat_ground, CW, 1080.0)
    assert any(abs(x.angles[HUM.head_bone] - y.angles[HUM.head_bone]) > 0.1 for x, y in zip(a, b))


def _breath_head(char: str, t: float, body=HUM) -> float:
    """Reproduce INDEPENDENTLY the contribution of breathing to head_bone (without calling motion.py's idle formula again)
    so it can be subtracted from f.angles["head"], isolating the part produced by idle alone. `body` defaults to
    HUM (all the old tests use the humanoid); pass `body=bird` when isolating the bird's idle head_turn - the breath
    of each body has its own head_deg/period_s (bird: 3 deg/1.8s; humanoid: 2 deg/3.0s), and using HUM's breath
    for the bird would subtract the wrong amount."""
    br = body.layers.breath
    bphase = motion._breath_phase(char)
    return br.head_deg * math.sin(2 * math.pi * (t / br.period_s + bphase))


def test_talk_damp_is_cosine_ramp_inside_talk_window():
    """Item 1 (idle review 2026-09-23): `w_idle` must be reduced along a COSINE RAMP (talk_env) around the edge of the
    talk window, not an instant step. In the middle of a long enough talk window (far from the edge by >= LISTEN_EASE_S at both ends),
    talk_env has already reached 1.0, so the idle amplitude (measured through head_bone - the cleanest channel, no other channel
    in (4)/(4b) touches head_bone in the middle of the window apart from the NOD_S at the start of the line) must equal EXACTLY `talk_damp` times the
    amplitude when completely silent (no `talk` window at all) at the SAME time t (same breath
    phase, same phase of the three idle channels). Measured (char "a", t=1.48, in the middle of the window (0.5, 3.0)):
    idle while talking = -1.3727646809772964 deg, idle while silent = -3.922184802792275 deg, ratio =
    0.35000000000000003 = talk_damp (0.35, config/rig.yaml). Required mutation: setting the damping factor
    to 1.0 (removing talk_damp altogether) makes the measured ratio 1.0 != 0.35 -> the assert below must go RED."""
    tw = [motion.TalkWindow(0.5, 3.0, 0)]
    fr_talk = motion.plan_char(spec(talk=tw), HUM, RCFG, GEOM, flat_ground, CW)
    fr_silent = motion.plan_char(spec(talk=[]), HUM, RCFG, GEOM, flat_ground, CW)
    idx = min(range(len(fr_talk)), key=lambda i: abs(fr_talk[i].t - 1.5))
    t = fr_talk[idx].t
    assert 0.5 + motion.LISTEN_EASE_S < t < 3.0 - motion.LISTEN_EASE_S  # in the middle of the window, far from both ramp edges
    b = _breath_head("a", t)
    idle_talk = fr_talk[idx].angles["head"] - b
    idle_silent = fr_silent[idx].angles["head"] - b
    assert abs(idle_silent) > 1.0  # sanity: the idle channel really is non-zero while silent, so this is not an empty test
    assert idle_talk == pytest.approx(HUM.layers.idle.talk_damp * idle_silent, rel=1e-6)


def test_talk_damp_has_no_instant_step_at_window_edge():
    """Item 1 (review round 2, idle 2026-09-23): the previous version measured the `max delta-torso` of the WHOLE layer stack -
    a quantity dominated by the ramp of `layers.talk.gestures` itself (torso_lean_deg=3 deg over
    rise_s=0.3s, ~0.63 deg/frame at 25 fps), NOT by the idle damping ramp (~0.27 deg/frame at its
    steepest). Measured: making the idle ramp 3x steeper (`LISTEN_EASE_S / 3`) only changed the measurement from 0.6555 to
    0.6552 (effectively unchanged, both < 0.7) - the old test was blind to exactly what it was supposed to guard; conversely setting
    `talk_damp: 1.0` (valid, produces NO step) made the old test RED because the talk gesture is
    just as steep - the old test went red for something harmless.

    Fix: isolate the idle channel ALONE by running `plan_char` twice on the SAME spec with dialogue -
    once with the real idle config, once with idle amplitudes of 0 (`sway_deg=arm_deg=
    head_turn_deg=0`, a deep `model_copy` through `layers`/`idle`) - then take the DIFFERENCE of the `torso` angle between the two
    runs at each frame. That difference is the contribution of idle ALONE (the part coming from `layers.talk.gestures`
    is identical in both runs and cancels in the subtraction). Guard the largest jump of that DIFFERENCE SERIES,
    not of the total.

    Measured (char "a", two talk windows 0.5-1.5s and 2.0-3.0s): max delta(idle-only torso) = 0.2687183602 deg
    (the fix, cosine ramp). Three mutation/inverse experiments re-measured on the DIFFERENCE SERIES (not the total):
    (a) a ramp 3x steeper (`ease = min(LISTEN_EASE_S / 3, ...)`): 0.7134561277 deg -> RED (> 0.35).
    (b) dropping the ramp altogether, back to an instant step (`w_idle = (1.0 - env) * (talk_damp if talking else
    1.0)`, no `talk_env`): 1.2705547569 deg -> RED (matches the ~1.25 deg the reviewer reported in the old total measurement).
    (c) INVERSE - `talk_damp: 1.0` (no step, just switching the damping off): 0.1005183976 deg -> GREEN.
    The 0.35 deg threshold cleanly separates the fix/inverse (< 0.35) from both mutations (> 0.35), close to the real measurements."""
    tw = [motion.TalkWindow(0.5, 1.5, 0), motion.TalkWindow(2.0, 3.0, 1)]
    s = spec(talk=tw, vlen=4.0)
    fr = motion.plan_char(s, HUM, RCFG, GEOM, flat_ground, CW)
    idle_zero = HUM.layers.idle.model_copy(update={"sway_deg": 0.0, "arm_deg": 0.0, "head_turn_deg": 0.0})
    hum_no_idle = HUM.model_copy(update={"layers": HUM.layers.model_copy(update={"idle": idle_zero})})
    fr_no_idle = motion.plan_char(s, hum_no_idle, RCFG, GEOM, flat_ground, CW)
    idle_only_torso = [a.angles.get("torso", 0.0) - b.angles.get("torso", 0.0) for a, b in zip(fr, fr_no_idle)]
    max_idle_jump = max(abs(y - x) for x, y in pairwise(idle_only_torso))
    assert max_idle_jump < 0.35


def test_idle_head_turn_amplitude_guarded_by_head_turn_deg():
    """Item 3 (idle review 2026-09-23): the reviewer doubled `head_turn_deg` and 42/42 old tests were still green
    because the phase-offset test (`test_idle_off_while_walking_and_phase_offset_between_two_characters`) only uses the threshold
    `> 0.1`, blind to amplitude. Measure the amplitude of head_bone produced by idle ALONE (subtracting breathing through
    `_breath_head`) over more than one full head_turn cycle (vlen = head_turn_period_s + 1s, no
    talk/no movement): the positive peak measured 3.999718293116859 deg, the negative peak -3.9999912270215177 deg,
    both close to the theoretical ceiling head_turn_deg=4.0 deg (the error comes from 25 fps discrete sampling). Pin the exact
    measurements - doubling head_turn_deg would push both peaks to ~+-8 deg and turn the assert below RED."""
    fr = motion.plan_char(spec(vlen=HUM.layers.idle.head_turn_period_s + 1.0), HUM, RCFG, GEOM, flat_ground, CW)
    idle_heads = [f.angles["head"] - _breath_head("a", f.t) for f in fr]
    assert max(idle_heads) == pytest.approx(3.999718293116859, abs=1e-6)
    assert min(idle_heads) == pytest.approx(-3.9999912270215177, abs=1e-6)


def test_idle_arm_bones_swing_in_opposite_phase():
    """Item 6 (cleanup, idle review 2026-09-23): `sgn = 1.0 if j % 2 == 0 else -1.0` (motion.py ~line
    453) has no guarding test - the mutation `sgn = 1.0` (both arms swinging the SAME way) still left 42/42 green because no
    test compared `upper_arm_near` with `upper_arm_far`. These two bones use the SAME idle cycle/phase and only
    differ in sign, so in every standing frame (not walking/not talking) they must be exact opposites."""
    fr = motion.plan_char(spec(), HUM, RCFG, GEOM, flat_ground, CW)
    assert abs(fr[0].angles["upper_arm_near"]) > 0.5  # sanity: clearly non-zero, not both ~0
    for f in fr:
        assert f.angles["upper_arm_near"] == pytest.approx(-f.angles["upper_arm_far"], abs=1e-9)


def test_idle_three_channels_do_not_share_a_peak():
    """Original item 6 (cleanup, idle review 2026-09-23): the two phase-offset constants 0.37/0.71 between the three idle channels
    (motion.py ~lines 454-455) have no guarding test - a mutation setting both to 0.0 stays green. The first test
    only sampled at t=0 (the ratio of angle/own-amplitude of the three channels), so it caught the mutation "to 0" and the
    mutation 0.37 -> 0.71 (the head_turn constant) BUT missed a mutation changing ONE constant to a DIFFERENT non-zero value that does not
    coincide (e.g. 0.37 -> 0.5): at any single t (including t=0), the three ratios still differ by more than 0.05 even though the
    invariant "no common peak" itself (meaning over the WHOLE SCENE, not one frame) has been broken.

    Review round 2 (item 4): rewritten to guard over the WHOLE SCENE using the PEAK position (the time when angle/own-
    amplitude reaches its max) of the three series instead of a one-frame snapshot - the three cycles differ
    (sway_period_s=5.0, arm_period_s=6.5, head_turn_period_s=9.0), so run for 3 full cycles of the longest
    (vlen=27s) so each series has at least one complete peak, then require the three peak times to be far enough
    apart - which is exactly the shape of "no common peak" described in the `plan_char` (4b) docstring.
    Measured (char "a"): sway peak t=1.72s, arm peak t=6.32s, head peak t=5.68s - apart by 4.60s / 0.64s / 3.96s
    respectively, with the closest pair being arm-head (0.64s). Required mutation: changing the arm offset constant
    0.37 -> 0.5 (non-zero, not the old mutation) shifts the arm peak to t=5.48s - the arm-head distance
    shrinks to 0.20s. The 0.3s threshold cleanly separates the real version (0.64s > 0.3) from the mutation
    (0.20s < 0.3), close to the measurements."""
    idl = HUM.layers.idle
    vlen = 3 * max(idl.sway_period_s, idl.arm_period_s, idl.head_turn_period_s)
    fr = motion.plan_char(spec(vlen=vlen), HUM, RCFG, GEOM, flat_ground, CW)
    r_sway = [f.angles.get("torso", 0.0) / idl.sway_deg for f in fr]
    r_arm = [f.angles.get("upper_arm_near", 0.0) / idl.arm_deg for f in fr]
    r_head = [(f.angles.get("head", 0.0) - _breath_head("a", f.t)) / idl.head_turn_deg for f in fr]

    def peak_t(series: list[float]) -> float:
        return fr[max(range(len(series)), key=lambda i: series[i])].t

    t_sway, t_arm, t_head = peak_t(r_sway), peak_t(r_arm), peak_t(r_head)
    MIN_PEAK_GAP_S = 0.3
    assert abs(t_sway - t_arm) > MIN_PEAK_GAP_S
    assert abs(t_arm - t_head) > MIN_PEAK_GAP_S
    assert abs(t_sway - t_head) > MIN_PEAK_GAP_S


def test_walk_in_phase_follows_distance_and_settles():
    fr = motion.plan_char(spec(motion="walk_in_right", vlen=6.0), HUM, RCFG, GEOM, flat_ground, CW)
    xs = [f.x for f in fr]
    assert xs[0] > CW and xs[-1] == pytest.approx(388.8)  # enters from beyond the right edge into the left column
    assert all(b <= a for a, b in pairwise(xs))  # moves steadily left, never backwards
    stride = HUM.cycles["walk"].stride_frac * 900
    v = stride / HUM.cycles["walk"].cycle_s
    # Since Task 3: both ends of a walk_in segment have a cosine ramp of move_ramp_s, so xs[0] -> xs[1] no longer reflects
    # the peak speed (that is the whole point of the ramp: no jump straight to v_max). Take a frame pair AFTER
    # the rising ramp has fully passed (segment_time gives the real ramp duration, clamped to half the segment) to check
    # the constant speed in the middle of the segment.
    d = abs(388.8 - xs[0])
    _, ramp = motion.segment_time(d, v, RCFG.move_ramp_s)
    i = math.ceil(ramp * RCFG.fps) + 1
    assert abs(xs[i] - xs[i + 1]) == pytest.approx(v / RCFG.fps, rel=0.05)  # constant velocity in the middle of the segment
    # walking: the thighs swing; stopped for >= move_ramp_s: back to the rest pose
    moving = [f for f in fr if f.t < 0.5]
    assert max(abs(f.angles["thigh_near"]) for f in moving) > 15
    assert abs(fr[-1].angles.get("thigh_near", 0.0)) < 1e-6
    # phase ~ distance: the two thighs are always in antiphase
    for f in moving:
        assert f.angles["thigh_near"] == pytest.approx(-f.angles["thigh_far"], abs=1e-6)


def test_walk_out_and_walk_to_from_action():
    fr = motion.plan_char(spec(motion="walk_out_left"), HUM, RCFG, GEOM, flat_ground, CW)
    assert fr[0].x == pytest.approx(388.8) and fr[-1].x < 0
    fr = motion.plan_char(spec(actions=[motion.ActionAt(1.0, "walk_to_right")]), HUM, RCFG, GEOM, flat_ground, CW)
    assert fr[0].x == pytest.approx(388.8) and fr[-1].x == pytest.approx(907.2)
    assert all(f.x == pytest.approx(388.8) for f in fr if f.t < 1.0)


def test_pose_action_tweens_and_sitting_lowers_root():
    """`before` (standing, not yet tweened, t=0) and `after` (fully seated, tween finished, t~1.52s) are both STATIC poses
    at the sampling moment - no cycle (not moving), no talk - so `angles` is identical to
    `base_angles` at both moments WHEN CYCLE/TALK ARE CONSIDERED ALONE. Since Task 1
    (motion-grounding design, section 2.5), the foot-lock base side uses the SAME
    torso_sy so the difference at EACH moment cancels to exactly 0 against THAT MOMENT'S OWN `base_angles`. But
    Task 5 added idle (standing still so w_idle=1) added to `angles` at BOTH moments - the two moments are ~1.52s apart
    so they fall in two different sway/arm/head phases AND two different leg geometries (straight at before, bent
    at after) - the effect of idle at the two moments does NOT cancel out, leaving a residue beyond
    root_dy x height. Measured (default char "a", deterministic through crc32): after.y - before.y =
    264.38570141063246 = 270.0 (root_dy x 900) - 5.61 of idle residue. Anchored absolutely with the measurement; the upper bound for the
    residue is 15 px (the same physical estimate as in the sit-vs-stand test above: sway_deg=2 deg around a limb-tip
    radius of ~402 px ~ 14 px).

    A1 (2026-09-24): re-measured after torso_sy (breathing) stopped propagating down to the legs (before A1:
    264.3877570367995; off by ~5e-3 px - breathing contributed very little and is now eliminated altogether)."""
    fr = motion.plan_char(spec(actions=[motion.ActionAt(1.0, "sitting")]), HUM, RCFG, GEOM, flat_ground, CW)
    before = next(f for f in fr if f.t < 1.0)
    mid = next(f for f in fr if 1.15 < f.t < 1.25)
    after = next(f for f in fr if f.t > 1.0 + RCFG.tween_s + 0.1)
    assert before.angles.get("thigh_near", 0) == 0 and after.angles["thigh_near"] == pytest.approx(-80)
    assert -80 < mid.angles["thigh_near"] < 0
    expected = HUM.poses["sitting"].root_dy * 900
    assert after.y - before.y == pytest.approx(264.38570141063246, abs=1e-6)
    assert abs(after.y - before.y - expected) < 15.0  # the idle residue at two different phases, not a wrong root_dy


def test_talk_layer_gestures_nods_and_listen():
    """`silent` (1.7 s < t < 1.95 s) lies between two talk windows (0.5-1.5 s and 2.0-3.0 s): no `talk.gestures`
    gesture acts on it. Before Task 5, a character standing still and not talking had completely motionless arms (< 1e-6).
    Since Task 5, idle still swings the arms gently when not talking (w_idle=1) - the two arm bones are in opposite phase
    (`sgn = +-1`) so the maximum total |angle| is mathematically 2 x arm_deg = 6.0 deg (arm_deg=3.0 so the theoretical
    ceiling is 6.0 deg, which cannot be exceeded because |sin| <= 1). Measured in the silent window: at most 2.6357 deg.
    The old upper bound was 6.5 deg (2.5x the measurement) - far too wide, hiding every change in the arm amplitude
    (doubling arm_deg to an effective 6.0 deg still slipped under 6.5 deg). Tightened to 3.0 deg (close to the measurement
    2.6357 deg while still a safe distance from the real `talking` branch (> 10 deg just above)) - the two states
    cannot be confused, and doubling arm_deg now surely exceeds the threshold."""
    tw = [motion.TalkWindow(0.5, 1.5, 0), motion.TalkWindow(2.0, 3.0, 1)]
    fr = motion.plan_char(spec(talk=tw, others_talk=[(3.2, 3.9)]), HUM, RCFG, GEOM, flat_ground, CW)
    talking = [f for f in fr if 0.9 < f.t < 1.2]
    silent = [f for f in fr if 1.7 < f.t < 1.95]
    assert any(abs(f.angles.get("upper_arm_near", 0)) + abs(f.angles.get("upper_arm_far", 0)) > 10 for f in talking)
    assert all(abs(f.angles.get("upper_arm_near", 0)) + abs(f.angles.get("upper_arm_far", 0)) < 3.0 for f in silent)
    # a nod at the start of the line: head offset negative right after 0.5 s, more than pure breathing
    nod = next(f for f in fr if 0.6 < f.t < 0.7)
    assert nod.angles["head"] < -1.0  # a 5 deg nod overrides the +-2 deg breathing
    # listen: the head turns when someone else speaks
    listen = next(f for f in fr if 3.5 < f.t < 3.6)
    assert listen.angles["head"] > 2.0


def test_gesture_choice_is_deterministic_and_varies_by_line():
    a = motion.plan_char(spec(talk=[motion.TalkWindow(0.5, 1.5, 0)]), HUM, RCFG, GEOM, flat_ground, CW)
    b = motion.plan_char(spec(talk=[motion.TalkWindow(0.5, 1.5, 0)]), HUM, RCFG, GEOM, flat_ground, CW)
    assert [f.angles for f in a] == [f.angles for f in b]
    picks = {motion.gesture_index("a", i, 3) for i in range(20)}
    assert len(picks) == 3 and motion.gesture_index("a", 0, 3) == motion.gesture_index("a", 0, 3)


def test_breath_phase_differs_between_characters():
    a = motion.plan_char(spec(char="a"), HUM, RCFG, GEOM, flat_ground, CW)
    b = motion.plan_char(spec(char="b"), HUM, RCFG, GEOM, flat_ground, CW)
    assert a[3].torso_sy != pytest.approx(b[3].torso_sy)


def test_visemes_half_open_windows():
    # Guard the half-open edge [start, end) exactly with the real dt of the rig - no tolerance,
    # because a +-0.1 s tolerance (~2.5 frames at 25 fps) can stay green even if the window
    # is off by a whole frame or most of the middle frames are assigned wrongly.
    dt = 1.0 / load_rig().fps
    windows = [(0.5, 1.0, "B"), (1.0, 1.5, "C")]
    fr = motion.plan_char(spec(visemes=windows), HUM, RCFG, GEOM, flat_ground, CW)
    assert dt < 0.5  # sanity: there is more than 1 frame in each 0.5 s window

    for start, end, viseme in windows:
        in_window = [f for f in fr if start <= f.t < end]
        assert in_window, f"There must be frames in [{start}, {end})"
        wrong = [(f.t, f.viseme) for f in in_window if f.viseme != viseme]
        assert not wrong, f"Every frame t in [{start}, {end}) must carry viseme {viseme}, wrong: {wrong}"

        after = next((f for f in fr if f.t >= end), None)
        assert after is not None and after.viseme != viseme, (
            f"The first frame with t >= {end} must not still carry viseme {viseme}, got {after}"
        )

    # Outside every window (before 0.5 or from 1.5 on) there must be no viseme
    outside = [f for f in fr if f.t < windows[0][0] or f.t >= windows[-1][1]]
    assert outside and all(f.viseme is None for f in outside), "Outside the windows, no frame may carry a viseme"


def test_bird_flies_with_flying_pose_and_time_phase():
    bird = RCFG.bodies["bird"]
    fr = motion.plan_char(spec(body="bird", motion="fly_in_left", x_rest=648.0, pos="center"), bird, RCFG, BIRD_GEOM, flat_ground, CW)
    flying = [f for f in fr if f.t < 0.3]
    assert max(abs(f.angles["wing"]) for f in flying) > 20
    assert flying[0].y < fr[-1].y  # flies higher while flying (negative root_dy)
    # the flying pose blends in gradually OVER TIME within tween_s: "legs" is influenced only by fly_w
    # (it is not in cycles.flap.keys - not mixed with the wing-flap rhythm), so it is a clean quantity to measure. Compare
    # several consecutive time marks instead of sticking to one specific angle: sticking to one angle as the previous version did would break whenever
    # off_canvas_frac/geometry changes (the fly-in duration gets shorter) even though the blending is still correct.
    # Since Task 3: the fly-in segment now has a cosine ramp so segment_time adds move_ramp_s to the duration
    # (T = d/v + ramp) - the fly-in segment is therefore LONGER than the previous version (dur = pure d/v), enough time for "legs" to
    # blend FULLY within tween_s instead of being cut off midway as before. Frames that are already full (within
    # 1e-6) are excluded from the "rising" segment so the per-frame rate of increase is measured without picking up saturated values from rounding.
    full_legs = bird.poses["flying"].angles["legs"]
    dt = 1.0 / RCFG.fps
    ramp = full_legs * dt / RCFG.tween_s  # each frame still flying & not yet fully blended, legs increases by exactly this much
    rising = [fr[0]]
    for f in fr[1:]:
        legs = f.angles.get("legs", 0.0)
        if legs >= full_legs - 1e-6 or legs <= rising[-1].angles.get("legs", 0.0):
            break  # already full, or the first rising segment ended (after that comes landing, the angle decreases again)
        rising.append(f)
    assert len(rising) >= 3, "need a few frames that are blending to measure a slope, not a single point"
    for prev, cur in pairwise(rising):
        assert cur.angles["legs"] - prev.angles["legs"] == pytest.approx(ramp)
    # the fly-in segment is long enough (Task 3) that "legs" saturates right around tween_s, no later than one frame
    saturated = next(f for f in fr if f.angles.get("legs", 0.0) >= full_legs - 1e-6)
    assert saturated.t <= RCFG.tween_s + dt
    # take-off/landing blend gradually: no frame jumps y by more than 15 % of the height
    assert max(abs(b.y - a.y) for a, b in pairwise(fr)) < 0.15 * 900
    # at the end of the scene it is fully back in the perched pose: flying angle = 0, the root returns to the ground close to the base formula - since Task 1
    # (motion-grounding design, section 2.5), the foot-lock base side uses the SAME
    # torso_sy so for a static perched pose (no cycle because it has stopped) the CYCLE/TALK difference cancels to exactly 0.
    # "legs" is not in the bird's layers.idle.arm_bones so it is still exactly 0. "wing" IS (review
    # task 2026-09-23: a perched bird has env=0 so `flap` does not run - without its own idle the wing would be absolutely
    # still in 275/275 windows; D-040/rig.yaml gives bird `arm_bones: [wing]`, with a small arm_deg=2.5 deg because the bird
    # is small). "body" (= lean_bone) has it too: idle still tilts the body when standing still (w_idle=1), amplitude
    # sway_deg=1.5 deg (bird, config/rig.yaml).
    #
    # Review round 2 (item 2): the old bound `abs(...) < arm_deg + 1e-6` / `< sway_deg + 1e-6` TOOK the bound directly
    # from the very config it is supposed to guard, so when the amplitude changes the bound changes with it and never goes red -
    # measured: changing `bird.idle.arm_deg` 2.5 -> 5.0 and `head_turn_deg` 5.0 -> 10.0 AT THE SAME TIME still gave
    # 442 passed. Pin the REAL MEASUREMENTS (not derived from the config) with `abs=1e-6`, like every other anchor in the file.
    # "head" also has idle head_turn ADDED to breath.head_deg=3 (bird) - subtract only the breathing part through
    # `_breath_head(..., body=bird)` (bird has its own breath.head_deg/period_s, unlike HUM) to isolate
    # exactly the head_turn channel before pinning, since before this no anchor guarded that channel.
    # Measured at the last frame: body 0.3586718103 deg, wing -1.6387285680 deg, idle-only head 4.9282229757 deg.
    last = fr[-1]
    assert abs(last.angles.get("legs", 0.0)) < 1e-9
    assert last.angles.get("wing", 0.0) == pytest.approx(-1.638728567990263, abs=1e-6)
    assert last.angles.get("body", 0.0) == pytest.approx(0.3586718103464105, abs=1e-6)
    idle_head = last.angles.get("head", 0.0) - _breath_head("a", last.t, body=bird)
    assert idle_head == pytest.approx(4.9282229757449905, abs=1e-6)
    # the "legs" pivot coincides with the root pivot of "body" (both from body_center) so the idle body-tilt angle still
    # rotates the legs around the SAME point - leaving a tiny residue against the pure base formula. Measured:
    # 1662.5066128944077 ~ 1662.5 (2000 - 150x900/400) + 0.0066 px of idle residue (bird sway_deg=1.5 deg is small).
    # A1 (2026-09-24): re-measured after torso_sy stopped propagating down to "legs" (before A1: 1662.5066952630043;
    # off by ~8e-5 px - the bird's height_mult/scale_y are small so the breathing part was already tiny, and it is now eliminated altogether).
    assert last.y == pytest.approx(1662.5066128944077, abs=1e-6)


def test_bird_base_angles_captured_after_flying_blend_not_before():
    """`base_angles` (the foot-lock reference) MUST be captured AFTER the `flying` pose has been blended in (`fly_w`), not
    before the `if is_bird:` block. If captured before, "legs" (35 deg, present only in `flying.angles`) would be treated
    as a cycle/idle angle that just LIFTED relative to the standing base (straight legs, legs=0) - the foot lock would pull the whole
    flying bird down so its "feet" reach the standing mark even though it is hovering in mid-air. 41/41 old tests
    (including test_bird_flies_with_flying_pose_and_time_phase above) stayed green with this bug because they only
    checked frames that have ALREADY landed (fly_w = 0, base = standing = flying = {}) - blind to exactly the flying segment. Guard separately
    the segment where `fly_w` has FULLY blended (angles["legs"] == flying.angles["legs"]): the root must sit at exactly the height set by
    `flying.root_dy`, off by no more than 1 px due to the foot lock pulling it down."""
    bird = RCFG.bodies["bird"]
    fr = motion.plan_char(spec(body="bird", motion="fly_in_left", x_rest=648.0, pos="center", vlen=6.0), bird, RCFG, BIRD_GEOM, flat_ground, CW)
    full_legs = bird.poses["flying"].angles["legs"]
    flying_full = [f for f in fr if abs(f.angles.get("legs", 0.0) - full_legs) < 1e-6]
    assert len(flying_full) >= 3, "need a few frames FULLY blended into flying to check that the foot lock does not pull the bird down"
    expected_y = flat_ground(0.0)[0] - BIRD_GEOM.feet_dy_rig * flying_full[0].scale + bird.poses["flying"].root_dy * flat_ground(0.0)[1]
    assert all(abs(f.y - expected_y) < 1.0 for f in flying_full), (
        "the foot lock pulled the flying bird off the flying root_dy reference - base_angles was probably captured"
        " before the flying pose blend"
    )


def test_humanoid_robe_walks_by_swaying_the_skirt():
    """A long skirt has no thigh/shin bones: the `walk` cycle sways `skirt` + the two feet in antiphase (D-040).
    `plan_char` does not need to know which body - it only uses `body.cycles[body.locomotion].keys`."""
    robe = RCFG.bodies["humanoid_robe"]
    fr = motion.plan_char(spec(body="humanoid_robe", motion="walk_in_right", vlen=6.0), robe, RCFG, ROBE_GEOM, flat_ground, CW)
    moving = [f for f in fr if f.t < 0.5]
    assert max(abs(f.angles["skirt"]) for f in moving) > 3
    assert max(abs(f.angles["foot_near"]) for f in moving) > 6
    for f in moving:
        assert f.angles["foot_near"] == pytest.approx(-f.angles["foot_far"], abs=1e-6)
    assert not any(k.startswith(("thigh", "shin")) for f in fr for k in f.angles)
    # talking still swings the arms like the humanoid (the talk layer is copied verbatim)
    talk = motion.plan_char(spec(body="humanoid_robe", talk=[motion.TalkWindow(0.5, 1.5, 0)]), robe, RCFG, ROBE_GEOM, flat_ground, CW)
    assert any(abs(f.angles.get("upper_arm_near", 0)) + abs(f.angles.get("upper_arm_far", 0)) > 10 for f in talk)


def test_shake_is_visible_at_rig_fps():
    fr = motion.plan_char(spec(motion="shake", talk=[motion.TalkWindow(0.5, 1.5, 0)]), HUM, RCFG, GEOM, flat_ground, CW)
    assert any(abs(f.x - 388.8) > 1 for f in fr if 0.5 <= f.t < 1.0)


def test_facing_left_for_follows_travel_then_centre():
    cols = {"left": 388.8, "center": 648.0, "right": 907.2}
    ch = SceneChar(id="a", pos="left")
    assert motion.facing_left_for(ch, "walk_in_right", 388.8, cols) is True  # enters from the right edge -> faces left
    assert motion.facing_left_for(ch, "fly_out_left", 388.8, cols) is True
    assert motion.facing_left_for(ch, "walk_in_left", 388.8, cols) is False
    assert motion.facing_left_for(ch, "walk_out_right", 388.8, cols) is False
    assert motion.facing_left_for(ch, "walk_to_right", 388.8, cols) is False  # the target is on the right
    assert motion.facing_left_for(SceneChar(id="a", pos="right"), "walk_to_left", 907.2, cols) is True
    # no motion (or a non-moving motion): faces the frame centre
    assert motion.facing_left_for(ch, None, 388.8, cols) is False
    assert motion.facing_left_for(SceneChar(id="a", pos="right"), "hop", 907.2, cols) is True
    # an explicit facing always wins
    assert motion.facing_left_for(SceneChar(id="a", pos="left", facing="left"), "walk_in_left", 388.8, cols) is True
    assert motion.facing_left_for(SceneChar(id="a", pos="right", facing="right"), "walk_in_right", 907.2, cols) is False


def test_legacy_motions_map_to_layers():
    fr = motion.plan_char(spec(motion="enter_left"), HUM, RCFG, GEOM, flat_ground, CW)
    assert fr[0].x < 0 and fr[-1].x == pytest.approx(388.8)
    fr = motion.plan_char(spec(motion="hop"), HUM, RCFG, GEOM, flat_ground, CW)
    ys = [f.y for f in fr]
    assert max(ys) - min(ys) > 10
    fr = motion.plan_char(spec(motion="lean"), HUM, RCFG, GEOM, flat_ground, CW)
    assert max(f.angles["torso"] for f in fr) > 2


def _world():
    """Scene 2 of gems-script (little-red points at line:2; exercises enter_right) on a small timeline."""
    from pathlib import Path

    from storyforge.core.config import load_animate, load_style
    from storyforge.ingest.script_parser import load_script
    from storyforge.produce import assemble
    from storyforge.produce.timeline import Cue, SceneSpan, SentenceClip, Timeline

    root = Path(__file__).resolve().parents[1]
    script = load_script(root / "tests" / "fixtures" / "gems-script.json")
    style = load_style().for_format("vertical")
    cues = [Cue(1, 0, "a.", 0.5, 1.5), Cue(2, 0, "c.", 3.65, 4.65), Cue(2, 1, "d?", 5.1, 6.1, "wolf"), Cue(2, 2, "e.", 6.5, 7.5, "little-red"), Cue(3, 0, "g.", 9.7, 11.7, "grandma")]
    clips = [SentenceClip(c.scene_idx, c.sent_idx, c.text, c.end_s - c.start_s, Path("x.wav"), c.speaker, c.sent_idx) for c in cues]
    tl = Timeline(cues=cues, scenes=[SceneSpan(1, 0, 3.25), SceneSpan(2, 3.25, 9.3), SceneSpan(3, 9.3, 12.7)], total_s=12.7)
    plans = assemble.plan_scenes(tl, style)
    return script, style, load_animate(), tl, clips, plans


def test_scene_specs_uses_passed_rig_config_not_disk():
    """rcfg is a parameter (a single source of truth with the pipeline): a different tween_s -> a different 'end' mark."""
    script, style, acfg, tl, clips, plans = _world()
    k, sc = 1, script.scenes[1]
    sc2 = sc.model_copy(update={"chars": [sc.chars[0].model_copy(update={"actions": [sc.chars[0].actions[0].model_copy(update={"at": "end"})]})]})
    a, _ = motion.scene_specs(k, sc2, plans[k], tl.scenes[k], tl, clips, [], script, acfg, style, RCFG)
    b, _ = motion.scene_specs(k, sc2, plans[k], tl.scenes[k], tl, clips, [], script, acfg, style, RCFG.model_copy(update={"tween_s": RCFG.tween_s + 1.0}))
    assert a[0].actions[0].at == pytest.approx(plans[k].video_len_s - RCFG.tween_s - motion.END_MARGIN_S)
    assert b[0].actions[0].at == pytest.approx(a[0].actions[0].at - 1.0)
    # line:2 (little-red speaks the third line) -> exactly the start of that line in the local time of the scene video
    specs, video_start = motion.scene_specs(k, sc, plans[k], tl.scenes[k], tl, clips, [], script, acfg, style, RCFG)
    cobe = next(s for s in specs if s.char == "little-red")
    assert cobe.actions[0].at == pytest.approx(6.5 - video_start) and cobe.body == "humanoid"
    soi = next(s for s in specs if s.char == "wolf")
    assert soi.facing_left is True and soi.talk and soi.body == "quadruped"


def test_x_is_visual_centre_and_puppet_is_kept_inside_canvas():
    """`x`/the column is the CENTRE of the drawn stroke, not the root pivot (wolf: the pivot is at the shoulder -> the body is offset by 2/3 to one side); and the rest centre/target column
    are clamped so the stroke does not spill past the canvas edge (a near wolf is ~1.5 x its height wide)."""
    off = replace(GEOM, ext_left_rig=100.0, ext_right_rig=300.0)  # pivot offset to the left: 100 px left, 300 px right (rig)
    s = 900 / 800
    fr = motion.plan_char(spec(), HUM, RCFG, off, flat_ground, CW)
    assert all(f.x == pytest.approx(388.8 - (300 - 100) / 2 * s) for f in fr)  # pivot = centre - offset
    # the rest centre is right at the right edge -> clamped: the right edge of the stroke = canvas - margin
    fr = motion.plan_char(spec(x_rest=1200.0, pos="right"), HUM, RCFG, off, flat_ground, CW)
    assert all(f.x + 300 * s == pytest.approx(CW - motion.EDGE_MARGIN_PX) for f in fr)
    # the target column of walk_to_right is clamped too; walk_in still starts outside the canvas
    cols = {"left": 388.8, "center": 648.0, "right": 1290.0}
    fr = motion.plan_char(spec(columns=cols, actions=[motion.ActionAt(0.5, "walk_to_right")], vlen=8.0), HUM, RCFG, off, flat_ground, CW)
    assert fr[-1].x + 300 * s == pytest.approx(CW - motion.EDGE_MARGIN_PX)
    fr = motion.plan_char(spec(motion="walk_in_right", vlen=6.0), HUM, RCFG, off, flat_ground, CW)
    assert fr[0].x - 100 * s == pytest.approx(CW + RCFG.off_canvas_frac * 900)  # the LEFT edge of the stroke (not the pivot) is outside the canvas by exactly off_canvas_frac x h
    fr = motion.plan_char(spec(motion="walk_out_left"), HUM, RCFG, off, flat_ground, CW)
    v = HUM.cycles["walk"].stride_frac * 900 / HUM.cycles["walk"].cycle_s
    assert fr[-1].x + 300 * s == pytest.approx(-RCFG.off_canvas_frac * 900, abs=v / RCFG.fps + 1)  # the right edge of the stroke is beyond the left edge of the canvas (the last frame is one step before vlen)
    # the centre is smaller than half the width -> clamped to the left edge
    fr = motion.plan_char(spec(x_rest=10.0), HUM, RCFG, off, flat_ground, CW)
    assert all(f.x - 100 * s == pytest.approx(motion.EDGE_MARGIN_PX) for f in fr)
    # view_w: clamped to the camera window at rest (1080 in the middle of the 1296 canvas -> [108, 1188]), not the whole canvas
    fr = motion.plan_char(spec(x_rest=1200.0, pos="right"), HUM, RCFG, off, flat_ground, CW, 1080.0)
    assert all(f.x + 300 * s == pytest.approx(1188 - motion.EDGE_MARGIN_PX) for f in fr)
    fr = motion.plan_char(spec(x_rest=10.0), HUM, RCFG, off, flat_ground, CW, 1080.0)
    assert all(f.x - 100 * s == pytest.approx(108 + motion.EDGE_MARGIN_PX) for f in fr)


def test_clamp_is_logged_at_info(caplog):
    import logging

    off = replace(GEOM, ext_left_rig=100.0, ext_right_rig=300.0)
    with caplog.at_level(logging.INFO, logger="storyforge.animate.motion"):
        motion.plan_char(spec(x_rest=1200.0, columns={"left": 388.8, "center": 648.0, "right": 1290.0}), HUM, RCFG, off, flat_ground, CW, 1080.0)
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert any(m.startswith("a: rest centre 1200 -> ") and "clamped to the camera window 1080 px, margin 16" in m for m in msgs)
    assert any(m.startswith("a: column right 1290 -> ") for m in msgs) and not any("column left" in m for m in msgs)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="storyforge.animate.motion"):
        motion.plan_char(spec(), HUM, RCFG, off, flat_ground, CW, 1080.0)  # not clamped -> no log
    assert not [r for r in caplog.records if r.levelno == logging.INFO]

"""Check the measurements from `blender/measure_stage.py` against the acceptance thresholds (spec §6.4).

Plain Python, separate from Blender, so the tests run on any machine. A missing measurement key
counts as a VIOLATION, not a "pass": a broken measuring instrument that reports a pass is exactly the
kind of bug that let the previous broken render through (characters that did not walk, arms stuck in
one pose, mouth shapes detached from the face) for four rounds of fixes with nobody noticing, because
a green test suite does not tell us what the video looks like.
"""

from __future__ import annotations

# (key, description, threshold, True = must be GREATER THAN OR EQUAL to the threshold, False = must be LESS THAN the threshold)
THRESHOLDS: tuple[tuple[str, str, float, bool], ...] = (
    ("foot_slide_px", "standing-foot slide", 2.0, False),
    ("stride_ratio", "stride / height", 0.35, True),
    # 0.015 is a MEASURED figure, not hand-typed - see `WRIST_CALIB` just below.
    ("wrist_std_ratio", "wrist standard deviation / height", 0.015, True),
    # 0.8 is MEASURED - see `WALK_TRACK_CALIB` below. None of the three metrics above notices a character
    # stomping in place and then teleporting (D-058); this one measures whether the root FOLLOWS the planned path during `walk`.
    ("walk_track_ratio", "deviation from the planned path / height", 0.8, False),
)

# Calibration data for `walk_track_ratio` (D-059), measured 2026-09-29 with `blender/walk_path.py`:
#
#   CORRECT (really walking) -> must PASS                  REAL BUG -> must FAIL
#     tier B scene 2 `little-red` mesh, piston legs  0.1959    tier B scene 2 `little-red` pendulum legs  2.4499
#     tier B scene 2 `soi` dummy                0.2587    (stomps in place for ~50 frames then jumps 0.27 m -
#     placeholder scene 2 `little-red`/`soi`    0.2587     exactly the state that was rendered in D-057)
#     every character without `walk`            0.0000
#
# Threshold = geometric mean of the two boundary cases (0.2587 and 2.4499) = 0.796 -> 0.8; safety margin
# ~3.1x on each side. The ~0.2-0.26 deviation of the CORRECT cases sits almost entirely at the START
# point outside the frame: `pin_stance_foot` pushes the difference between the distance the foot geometry
# covers and the planned distance back there (see that function's docstring).
#
# Known LIMIT: a stride that is off by about 30% from the plan only reads ~0.6 x distance / height - still
# a pass. That is intentional: the difference is pushed out of frame where nobody sees it; the metric targets the "no progress" bug.
WALK_TRACK_CALIB: dict[str, float] = {
    "tierB_scene2_little-red_piston": 0.1959,
    "tierB_scene2_soi_dummy": 0.2587,
    "placeholder_scene2_little-red": 0.2587,
    "placeholder_scene2_soi": 0.2587,
    "tierB_scene2_little-red_pendulum_stomp_in_place": 2.4499,
}

# Calibration data for `wrist_std_ratio`, measured 2026-09-27 on all three scenes of
# `examples/stage3d-placeholder.json` after the measurement was fixed (local frame + both wrists):
#
#   NO gesture -> must FAIL           WITH gesture -> must PASS
#     scene 1 `little-red` idle     0.0000   scene 2 `little-red` 2 gestures  0.0234
#     scene 2 `little-red` gestures removed 0.0094   scene 3 `little-red` 1 gesture  0.0265
#     (walking + turning, no gesture)       scene 3 `ba`    1 gesture  0.0279
#                                           scene 2 `soi`   3 gestures 0.0320
#
# Threshold = geometric mean of the two boundary cases (0.0094 and 0.0234) = 0.0148 -> 0.015. The margin
# is symmetric: 1.60x above the worst no-gesture case, 1.56x below the weakest with-gesture case.
#
# Why NOT keep 0.04: that figure was set when the measurement still subtracted the wrist-root vector in
# the WORLD frame, so it inflated everything - a character STANDING STILL with no gesture at all still
# read 0.0717 because of the torso turn. 0.04 was therefore never calibrated on a real measurement.
#
# Known LIMIT: this is a variance, so it depends on both the AMPLITUDE and the SHARE OF TIME the gestures
# occupy in the scene. A long scene with just one short gesture reads low even if the arm amplitude is
# right. This calibration holds for 13-19 s scenes with 1-3 gestures; if `TALK_GESTURES` (amplitude)
# or the script's pacing changes, re-measure the table above instead of adjusting the threshold by feel.
WRIST_CALIB: dict[str, float] = {
    "scene1_little-red_idle": 0.0000,
    "scene2_little-red_gestures_removed": 0.0094,
    "scene2_little-red_2_gestures": 0.0234,
    "scene3_little-red_1_gesture": 0.0265,
    "scene3_ba_1_gesture": 0.0279,
    "scene2_soi_3_gestures": 0.0320,
}


def check_thresholds(data: dict) -> list[str]:
    """List of violations; empty means everything passed.

    Empty `data` (no character measured) is itself a violation - an empty scene or a broken measuring
    instrument are equally suspicious, and there is no reason to default to "pass" when there is nothing to score.
    """
    import math

    if not data:
        return ["no character was measured - the measuring instrument is broken or the scene is empty"]
    viol: list[str] = []
    for char, m in sorted(data.items()):
        for key, label, limit, at_least in THRESHOLDS:
            if key not in m:
                viol.append(f"{char}: missing measurement {key} - the measuring instrument is broken")
                continue
            try:
                v = float(m[key])
            except (ValueError, TypeError):
                viol.append(f"{char}: {key} is not a number - the measuring instrument is broken")
                continue
            if not math.isfinite(v):
                viol.append(f"{char}: {key} = {v} (not a finite number) - the measuring instrument is broken")
                continue
            if (v < limit) if at_least else (v >= limit):
                op = "≥" if at_least else "<"
                viol.append(f"{char}: {label} ({key}) = {v:.3f}, need {op} {limit}")
    return viol

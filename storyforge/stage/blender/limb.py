"""Limb-motion amplitude, measured in the character's LOCAL frame. PURE: no `bpy` import.

`measure_stage.py` handles the Blender side (reading bone positions per frame); the arithmetic lives here.
Split out because `storyforge/stage/blender/` cannot import `storyforge` (see the docstring at the top of
`build_scene.py`).
"""

import math


def local_variance(points, origins, yaws):
    """3D variance of `points` relative to `origins`, after UNDOING the body rotation (yaw).

    Why undo it: subtracting `point - origin` directly in the WORLD frame means a body turn sweeps that
    vector around and produces variance that has nothing to do with limb motion. Measured on the Step 0-bis
    render run: `wrist_std_ratio` of `little-red` came out 0.0717 when it had 2 gestures and **exactly
    0.0717 again** with every gesture removed, so the metric did not react at all to the thing it exists
    to certify. Split by interval, the `idle` interval (every bone at 0 degrees, character motionless) had
    an amplitude of 0.0295, LARGER than during the walk (0.0265): that was the turn of the face towards the
    camera, not the arms.

    Same root cause as `foot_slide_px` counting a turn as foot sliding (D-045), only for limbs.

    Rotating about the Z axis by `-yaw` brings the vector into the character's local frame; Z is
    unchanged because yaw does not touch it.
    """
    if not points:
        return 0.0
    local_vars = []
    for p, o, yaw in zip(points, origins, yaws):
        dx, dy = p[0] - o[0], p[1] - o[1]
        c, s = math.cos(-yaw), math.sin(-yaw)
        local_vars.append((dx * c - dy * s, dx * s + dy * c, p[2] - o[2]))
    n = len(local_vars)
    mean = [sum(p[i] for p in local_vars) / n for i in range(3)]
    return sum(sum((p[i] - mean[i]) ** 2 for i in range(3)) for p in local_vars) / n


def max_variance(point_lists, origins, yaws):
    """The largest variance among the series in `point_lists` (each series is one wrist).

    Measures BOTH wrists and takes the larger: `TALK_GESTURES` has gestures that move only one side
    (`talk_c` rotates `upper_arm_l` alone), so tracking only the RIGHT wrist makes a character with a real
    gesture still read 0, indistinguishable from a motionless one. Measured on the Step 0-bis render run:
    `little-red` in scene 3 was assigned exactly one `talk_c` gesture and read 0.0000. And because
    `gesture_index` is a HASH function, whether a character lands on a one-sided or two-sided gesture is
    random by name and line count, so passing or failing the threshold would become a lottery that says
    nothing about animation quality.

    Takes the MAX rather than the sum: the section 6.4 threshold asks "does any wrist reach this
    amplitude", a question about the largest amplitude; adding both sides would double-reward a symmetric
    gesture without adding any information about amplitude.
    """
    return max(
        (local_variance(points, origins, yaws) for points in point_lists if points),
        default=0.0,
    )

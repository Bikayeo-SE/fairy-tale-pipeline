"""Does the character root FOLLOW the planned path during `walk`? PURE: no `bpy` import (D-059).

WHY. None of the three section 6.4 metrics (`foot_slide_px`, `stride_ratio`, `wrist_std_ratio`) measures
whether the character MOVES FORWARD. `stride_ratio` is the foot amplitude RELATIVE TO THE ROOT. In the
second tier-B render run (D-058), throughout the 50 frames of the entry walk, the root of `little-red`
oscillated around x = -0.25 instead of going from -2.58 to -0.66, then jumped 0.27 m in 2 frames: the
character marched on the spot and then teleported. All three thresholds still PASSED, so the D-054
conclusion "the feet still really step" was wrong for that reason.

HOW IT IS MEASURED. `plan.char_path` records the planned path (`CharPlan.path`); `key_path` puts the root
exactly on it, so a character with no foot pinning has deviation 0. `pin_stance_foot` overwrites the root
inside the `walk` window using the foot geometry: with a correct gait the root drifts a little off the
planned straight line in step with the stride; when marching on the spot the deviation is almost the WHOLE
distance. The metric is the LARGEST lateral deviation over all `walk` windows, in metres.
"""

from __future__ import annotations

import math
from itertools import pairwise


def planned_position(path: list[dict], t: float) -> tuple[float, float]:
    """(x, y) of the planned path at time `t` (seconds), linearly interpolated, clamped at both ends.

    `path` is `CharPlan.path` after JSON: `[{"t": ..., "xy": [x, y], ...}, ...]` in time order.
    """
    if not path:
        raise ValueError("empty path: the character has no planned path")
    if t <= path[0]["t"]:
        return tuple(path[0]["xy"])  # type: ignore[return-value]
    for a, b in pairwise(path):
        if t <= b["t"]:
            dt = b["t"] - a["t"]
            u = 0.0 if dt <= 0 else (t - a["t"]) / dt
            return (a["xy"][0] + u * (b["xy"][0] - a["xy"][0]), a["xy"][1] + u * (b["xy"][1] - a["xy"][1]))
    return tuple(path[-1]["xy"])  # type: ignore[return-value]


def max_deviation(
    anchor_xy: list[tuple[float, float]], path: list[dict], clips: list[dict], fps: float
) -> float:
    """Largest lateral deviation (metres) between the real root and the planned path, only inside `walk` windows.

    `anchor_xy[i]` is the root position at frame `i + 1` (Blender frames are numbered from 1). The frames
    of a clip are computed as in `apply_clips`/`pin_stance_foot`: `1 + round(start_s * fps)` to
    `1 + round(end_s * fps)`. With no `walk` clip the result is 0.0 (a motionless character has nothing to
    deviate).
    """
    deviation = 0.0
    for c in clips:
        if c["name"] != "walk":
            continue
        f0, f1 = 1 + round(c["start_s"] * fps), 1 + round(c["end_s"] * fps)
        for f in range(f0, min(f1, len(anchor_xy)) + 1):
            kx, ky = planned_position(path, (f - 1) / fps)
            gx, gy = anchor_xy[f - 1]
            deviation = max(deviation, math.hypot(gx - kx, gy - ky))
    return deviation

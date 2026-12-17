"""A "piston" gait for chibi characters with NO knees. PURE: no `bpy` import, testable outside Blender.

WHY (D-058). The Kenney Mini Characters `walk` clip is a PENDULUM: two rigid legs (no knee, no ankle; the
foot is one block with the shin) swing +-58 degrees about the hip, in antiphase. Two consequences, both
measured on scene 2 of `examples/stage3d-mesh-3scenes.json`:

1. When a leg tilts, the `head` point of the foot bone (the sole centre at rest, D-054) is RAISED by about
   8 cm (mesh) at both ends of the swing, while the real floor contact is the CORNER of the leg block. So
   "the lower foot" by `head` is the leg that is NEARLY VERTICAL, not the leg pushing backwards, and
   `pinning.root_positions` pins the wrong foot.
2. In a pure pendulum there is no fixed point on the leg block that both stays still on the floor and
   pushes the body forward. The real result: the root oscillates around x = -0.25 for all 50 frames
   (MARCHING ON THE SPOT), then jumps 0.27 m in 2 frames to reach the planned position. `foot_slide_px`
   is about 0 and `stride_ratio` still PASSES: no measurement sees the forward PROGRESS. This clip was made
   for a game, where it gets slid along the floor.

APPROACH. Replace the LEG part of the clip with a TRANSLATING motion: the leg bone does not rotate (the sole
stays flat) but slides forward and back under the body. For each leg, in one cycle:
    stance phase (first half): move back STEADILY from +A (front) to -A (rear), close to the floor;
    swing phase (second half): move forward from -A back to +A along a half-cycle cosine, lifted by H*sin.
The left leg is offset by half a cycle. The stance leg moves back at the constant speed 4A/T, so `pinning`
pushes the root forward steadily by exactly 4A per cycle: the stride is EXACT BY DEFINITION, with no need
to re-measure it (`stride_from`). The sole is flat, so `head` is the true floor contact point: `pinning`
and `measure_stage` are correct without changes. Arms, torso, head, and the bobbing of the original clip are
kept.

Units: `amplitude` and `lift` are RATIOS of the character height: Blender multiplies by the native mesh
height, Python multiplies by `height_m` to get `stride_m`. One single source for both sides.
"""

from __future__ import annotations

import math


def stride_from(amplitude: float, height_m: float) -> float:
    """Distance the root travels in ONE cycle, in metres: the stance leg moves back 2A in each half-cycle, so 4A."""
    return 4.0 * amplitude * height_m


def trajectory(n: int, amplitude: float, lift: float, phase_offset: float = 0.0) -> list[tuple[float, float]]:
    """`(forward, up)` of ONE foot at each frame 0..n (n+1 samples; the last equals the first so the clip loops).

    Positive `forward` is AHEAD of the body. `phase_offset` is 0 for the right foot, 0.5 for the left
    foot. Every value uses the same unit as `amplitude`/`lift` (the caller converts).
    """
    if n < 2:
        raise ValueError(f"a cycle needs at least 2 frames, got {n}")
    samples = []
    for i in range(n + 1):
        u = (i / n + phase_offset) % 1.0
        if u < 0.5:
            s = u / 0.5
            samples.append((amplitude * (1.0 - 2.0 * s), 0.0))
        else:
            s = (u - 0.5) / 0.5
            samples.append((-amplitude * math.cos(math.pi * s), lift * math.sin(math.pi * s)))
    return samples

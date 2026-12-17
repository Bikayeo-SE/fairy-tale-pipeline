"""Stance-foot pinning math. PURE: no `bpy` import, so it is testable outside Blender.

`build_scene.pin_stance_foot` handles the Blender side (reading the evaluated pose, writing keyframes);
all the arithmetic lives here. Split out because `storyforge/stage/blender/` cannot import `storyforge`
(see the docstring at the top of `build_scene.py`), so a sibling module that never touches `bpy` is the
only way for the test suite to reach this math without Blender.
"""


def root_positions(offsets):
    """Per-frame root positions such that the stance foot STAYS STILL and touches the floor at z = 0.

    `offsets`: a per-frame list, each element `[(x, y, z) right foot, (x, y, z) left foot]`, the foot
    positions RELATIVE to the root. The feet are rigidly attached to the root, so these offsets depend
    only on the pose, not on where the root is: that is why setting `root = target - offset` is enough
    in one pass, with no iteration.

    The stance foot is the LOWER one. When the feet swap, wherever the new foot lands it takes that spot
    as its new target, so the root does not jump, and the distance the root travels is decided by the leg
    geometry itself rather than by a hand-typed speed constant (exactly the `stride_m` trap noted in
    CLAUDE.md).

    Returns a list of `(x, y, z)` as long as `offsets`, with the root starting at (0, 0, .): the caller
    shifts the whole path to match the planned position.
    """
    positions, prev_stance, target = [], None, (0.0, 0.0)
    for pair in offsets:
        i = 0 if pair[0][2] <= pair[1][2] else 1
        off = pair[i]
        if prev_stance is None:
            target, prev_stance = (off[0], off[1]), i
        elif i != prev_stance:
            # Frame where the stance foot SWAPS: this frame's root is still decided by the OLD stance foot
            # (it had not left the floor in the previous frame), then the new foot takes the spot it is
            # standing on, measured against that SAME root, as its target (D-058). The earlier version took
            # the PREVIOUS FRAME's root plus this frame's offset: the root stalled for exactly one frame at
            # every swap, and the foot that had just left the stance was dragged back by one frame of
            # velocity. Measured on the tier-B scene 2: 1.8 cm.
            old = pair[prev_stance]
            anchor_xy = (target[0] - old[0], target[1] - old[1])
            target, prev_stance = (anchor_xy[0] + off[0], anchor_xy[1] + off[1]), i
        positions.append((target[0] - off[0], target[1] - off[1], -off[2]))
    return positions


def ground_contact_tip(logical_name: str, refine_bones: dict) -> str:
    """Which end of the foot bone is the FLOOR CONTACT POINT: "tail" or "head". That is the point to pin (D-054).

    Two conventions coexist in the project, and pinning the wrong end is real foot sliding:
    - Pre-built bones (the dummy figure, `figure.BONES`) run from the ANKLE (head, z = 0.05) to the TOE
      touching the floor (tail, z = 0), so pin `tail`. This is the convention `root_positions` was
      written for.
    - Bones CREATED by `refine_bones` (`rig_refine`, `at: min_z`) have their HEAD at the lowest point
      measured from the skin weights, i.e. the floor contact point, while the tail points UP along the
      parent bone (+Z on the Kenney rig), 0.25 x the parent length. Pinning `tail` here pins a point
      floating 7.4 cm above the floor (Kenney, 1.20 m tall), and the real floor contact point sweeps an arc
      around it whenever the shin rotates during the stance phase. Measured on scene 2 of
      `examples/stage3d-mesh-3scenes.json`: `foot_slide_px` 15.1 against a threshold of 2.0.

    `refine_bones` is `CharPlan.refine_bones` (logical name to spec); a logical bone present there is a
    created bone. Every existing `at` rule (`min_z`) puts the head at the contact point; an unknown rule
    raises instead of guessing, because a wrong guess is foot sliding with no error raised.
    """
    spec = (refine_bones or {}).get(logical_name)
    if spec is None:
        return "tail"
    if spec.get("at") == "min_z":
        return "head"
    raise ValueError(f"refine_bones.{logical_name}.at={spec.get('at')!r}: the floor contact point of this rule is not known")

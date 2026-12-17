"""Complete glTF actions into FULL POSES. PURE: no `bpy` import, so it is testable outside Blender.

WHY (D-056). D-044 recorded the rule: an NLA strip in REPLACE mode only overrides the CHANNELS its action
has, so a bone with a missing key keeps the pose of the PREVIOUS strip. That rule was applied to the
actions WE build (`figure_builder`, `build_talk_actions`), but nobody completes the actions that ship
inside a glTF file. The Kenney Mini Characters clips are missing a lot of channels (measured 2026-09-28):

    idle       keys only arm-left, arm-right, head, torso rotation: NO legs, NO root.location
    walk       keys arms, head, torso, BOTH LEGS, root.location (the bobbing)
    emote-yes  same as idle
    sit        arms, legs, root.location: NO head, NO torso

So after `walk`, throughout `idle` the character STANDS WITH ONE LEG BENT (the leg pose of the last
`walk` frame) and also keeps the root bob. Observed in the tier-B render run
(`examples/stage3d-mesh-3scenes.json`, scene 2, `little-red`): the leg stayed bent from t = 2.5 s to the
end of the 10.5 s idle phase; every section 6.4 measurement still PASSED, because `foot_slide_px` is only
measured inside the `walk` window and `wrist_std_ratio` only looks at the hands.

APPROACH. A missing channel is keyed CONSTANT at its REST value, which is exactly what the clip implicitly
assumes for bones it does not touch (a bone not keyed in a standalone action sits at rest). Once
completed, every strip is a full pose and strip order no longer leaks poses into each other.
"""

from __future__ import annotations

# Pose-bone channels and the rest value of each component. `scale` is included: the Kenney `static` clip
# keys scale, so a strip placed after it that lacks scale would inherit the scale of `static`.
REST_CHANNELS: dict[str, tuple[float, ...]] = {
    "location": (0.0, 0.0, 0.0),
    "rotation_quaternion": (1.0, 0.0, 0.0, 0.0),
    "scale": (1.0, 1.0, 1.0),
}


def fcurve_path(bone_name: str, channel: str) -> str:
    """`data_path` of one pose-bone channel, escaping quotes and backslashes the way Blender does."""
    escaped = bone_name.replace("\\", "\\\\").replace('"', '\\"')
    return f'pose.bones["{escaped}"].{channel}'


def missing_channels(bone_names: list[str], present: list[tuple[str, int]]) -> list[tuple[str, int, float]]:
    """The `(data_path, array_index, rest value)` triples the action has NOT keyed, for every bone in `bone_names`.

    `present` is the `(data_path, array_index)` of every fcurve the action already has. Computed per
    COMPONENT, not per channel: an action that keys `location[2]` (the bob) but lacks `location[0]` still
    leaks `location[0]`.
    """
    existing = {(p, int(i)) for p, i in present}
    missing = []
    for bone in bone_names:
        for channel, rest in REST_CHANNELS.items():
            p = fcurve_path(bone, channel)
            for i, v in enumerate(rest):
                if (p, i) not in existing:
                    missing.append((p, i, v))
    return missing

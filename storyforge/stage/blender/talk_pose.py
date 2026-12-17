"""Talking-gesture pose for glTF meshes: COMPOSE the gesture angles onto the `idle` pose, do not key back to identity.

Runs outside Blender (no `bpy`/`mathutils` import) so it can be locked down by tests; the `bpy` part is in
`build_scene.build_talk_actions`, the same pattern as `rig_refine.py`/`atlas.py`.

WHY NOT KEY BACK TO IDENTITY. With the dummy rig (`figure_builder`) identity IS the rest pose with the arms
hanging, so keying the non-gesture bones back to identity is harmless. With a CC0 mesh it is NOT: the rest
pose of `child_girl.glb` (Kenney) is an A-pose with BOTH ARMS RAISED SIDEWAYS, and it is the `idle` clip that
lowers the arms (measured 2026-09-28: the first `idle` frame rotates `arm-left` -45 degrees Z and `arm-right`
+45 degrees Z relative to rest). Keying identity means that every time a gesture plays, the character snaps
back to the A-pose: exactly the "NLA blend melts to T-pose" class of bug, seen at frame t=1.56 s of the
`stage3d-mesh` render run: both arms raised sideways during `talk_c`, though `talk_c` only rotates the LEFT arm.

APPROACH: base = the pose of the first `idle` frame; each bone keys `idle_quat @ gesture_quat` (the gesture
rotates in the LOCAL frame already rotated by idle). "-38 degrees" then means "38 degrees relative to where
the arm naturally hangs". A bone absent from the gesture receives exactly the idle pose; it still keys EVERY
bone (D-044), only the base changes.

Composing onto idle makes the BASE pose right but does not make the swing DIRECTION right by itself: the
swing axis belongs to each rig. The swing direction is decided by the archetype's `gesture_angles` table
(D-050), not by this module.
"""

from __future__ import annotations

import math
import re

Quat = tuple[float, float, float, float]  # (w, x, y, z), same order as `mathutils.Quaternion`
Vec3 = tuple[float, float, float]

QUAT_IDENTITY: Quat = (1.0, 0.0, 0.0, 0.0)
ORIGIN: Vec3 = (0.0, 0.0, 0.0)

_FCURVE_PATH = re.compile(r'^pose\.bones\["(?P<bone>(?:[^"\\]|\\.)*)"\]\.(?P<channel>rotation_quaternion|location)$')


class TalkPoseError(ValueError):
    pass


def quat_mul(a: Quat, b: Quat) -> Quat:
    """Hamilton product `a @ b`: applies `b` first and then `a`, like `mathutils.Quaternion.__matmul__`."""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def normalize(q: Quat) -> Quat:
    n = math.sqrt(sum(c * c for c in q))
    if n < 1e-9:
        raise TalkPoseError(f"degenerate quaternion {q!r}")
    return tuple(c / n for c in q)  # type: ignore[return-value]


def euler_xyz_deg(angles: Vec3) -> Quat:
    """Euler 'XYZ' (degrees) to quaternion, matching `mathutils.Euler(..., 'XYZ').to_quaternion()`.

    Blender 'XYZ' applies X first, then Y, then Z (matrix Rz.Ry.Rx), so the quaternion = qz @ qy @ qx.
    """
    rx, ry, rz = (math.radians(a) / 2.0 for a in angles)
    qx = (math.cos(rx), math.sin(rx), 0.0, 0.0)
    qy = (math.cos(ry), 0.0, math.sin(ry), 0.0)
    qz = (math.cos(rz), 0.0, 0.0, math.sin(rz))
    return quat_mul(qz, quat_mul(qy, qx))


def idle_base(sample: dict[str, dict[int | str, float]]) -> dict[str, tuple[Quat, Vec3]]:
    """The base pose from the fcurve sample of `idle` at the first frame: `{data_path: {array_index: value}}`.

    Returns `{bone name: (quat, location)}` only for bones that have a channel in `idle`; a missing channel
    takes the rest value (identity quaternion / origin 0). The `array_index` key is normalised to `int` RIGHT
    HERE: the sample may have gone through JSON (keys become strings), see the "JSON has no numeric keys" trap
    in the 2026-09-28 plan. A path that is not a rotation/translation channel of a pose bone is ignored (e.g.
    `scale`, object channels).
    """
    raw: dict[str, dict[str, dict[int, float]]] = {}
    for path, channel_vals in sample.items():
        m = _FCURVE_PATH.match(path)
        if not m:
            continue
        bone = m.group("bone").replace('\\"', '"').replace("\\\\", "\\")
        raw.setdefault(bone, {}).setdefault(m.group("channel"), {}).update(
            {int(i): float(v) for i, v in channel_vals.items()}
        )
    base: dict[str, tuple[Quat, Vec3]] = {}
    for bone, channels in raw.items():
        q = channels.get("rotation_quaternion", {})
        loc = channels.get("location", {})
        quat = normalize(tuple(q.get(i, QUAT_IDENTITY[i]) for i in range(4)))  # type: ignore[arg-type]
        base[bone] = (quat, tuple(loc.get(i, 0.0) for i in range(3)))  # type: ignore[misc]
    return base


def gesture_pose(
    bone_names: list[str] | tuple[str, ...],
    base: dict[str, tuple[Quat, Vec3]],
    angles: dict[str, Vec3],
) -> dict[str, tuple[Quat, Vec3]]:
    """The FULL pose of one gesture: EVERY bone in `bone_names` (D-044), quat = base @ gesture.

    A bone absent from `base` (idle does not key it) takes rest; a bone absent from `angles` keeps exactly
    the idle pose. `location` always comes from idle: it does NOT inherit the bobbing of `walk` (D-044).
    """
    unknown = sorted(set(angles) - set(bone_names))
    if unknown:
        raise TalkPoseError(f"the gesture points at bones {unknown} that are not in the armature")
    pose = {}
    for bone in bone_names:
        q0, loc0 = base.get(bone, (QUAT_IDENTITY, ORIGIN))
        g = angles.get(bone)
        q = q0 if g is None else normalize(quat_mul(q0, euler_xyz_deg(g)))
        pose[bone] = (q, loc0)
    return pose

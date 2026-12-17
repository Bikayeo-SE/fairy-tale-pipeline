"""Talking gestures composed onto the `idle` base (storyforge/stage/blender/talk_pose.py), runnable outside Blender."""

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import talk_pose

BONES = ["root", "leg-left", "leg-right", "torso", "arm-left", "arm-right", "head", "hand-left"]


def _close(a, b, tol=1e-9):
    # q and -q are the same rotation
    return all(abs(x - y) < tol for x, y in zip(a, b)) or all(abs(x + y) < tol for x, y in zip(a, b))


def _quat_z(deg):
    h = math.radians(deg) / 2
    return (math.cos(h), 0.0, 0.0, math.sin(h))


# The REAL first `idle` frame of child_girl.glb, measured 2026-09-28: both arms lowered +-45 degrees about Z from the A-pose.
IDLE_SAMPLE = {
    'pose.bones["arm-left"].rotation_quaternion': dict(enumerate(_quat_z(-45.0))),
    'pose.bones["arm-right"].rotation_quaternion': dict(enumerate(_quat_z(45.0))),
    'pose.bones["root"].location': {0: 0.0, 1: 0.0, 2: 0.01},
    'pose.bones["root"].scale': {0: 1.0, 1: 1.0, 2: 1.0},
}


def test_bones_outside_the_gesture_keep_the_idle_pose_and_do_not_snap_to_the_a_pose():
    """The original bug: `talk_c` only rotates the LEFT arm but the RIGHT arm snapped back to the A-pose (identity)."""
    base = talk_pose.idle_base(IDLE_SAMPLE)
    pose_by_bone = talk_pose.gesture_pose(BONES, base, {"arm-left": (-38.0, 0.0, 0.0)})
    assert _close(pose_by_bone["arm-right"][0], _quat_z(45.0))
    assert not _close(pose_by_bone["arm-right"][0], talk_pose.QUAT_IDENTITY)


def test_gesture_is_composed_onto_idle_not_substituted():
    base = talk_pose.idle_base(IDLE_SAMPLE)
    q = talk_pose.gesture_pose(BONES, base, {"arm-left": (-38.0, 0.0, 0.0)})["arm-left"][0]
    expected = talk_pose.quat_mul(_quat_z(-45.0), talk_pose.euler_xyz_deg((-38.0, 0.0, 0.0)))
    assert _close(q, expected)
    assert not _close(q, talk_pose.euler_xyz_deg((-38.0, 0.0, 0.0)))


def test_every_bone_is_keyed_and_location_comes_from_idle():
    """D-044: a FULL pose: bones that idle does not key take rest, and location does not inherit walk."""
    base = talk_pose.idle_base(IDLE_SAMPLE)
    pose_by_bone = talk_pose.gesture_pose(BONES, base, {})
    assert set(pose_by_bone) == set(BONES)
    assert pose_by_bone["head"] == (talk_pose.QUAT_IDENTITY, talk_pose.ORIGIN)
    assert pose_by_bone["root"][1] == (0.0, 0.0, 0.01)


def test_idle_base_normalises_string_keys_from_json():
    sample = {'pose.bones["arm-left"].rotation_quaternion': {str(i): v for i, v in enumerate(_quat_z(-45.0))}}
    assert _close(talk_pose.idle_base(sample)["arm-left"][0], _quat_z(-45.0))


def test_idle_base_ignores_channels_that_are_not_rotation_or_translation():
    base = talk_pose.idle_base({'pose.bones["root"].scale': {0: 2.0}, "location": {0: 1.0}})
    assert base == {}


def test_euler_matches_the_blender_xyz_convention():
    """'XYZ' applies X first, Z last: quaternion = qz @ qx (cross-checked against mathutils in a quick render run)."""
    q = talk_pose.euler_xyz_deg((90.0, 0.0, 90.0))
    expected = talk_pose.quat_mul(_quat_z(90.0), (math.cos(math.pi / 4), math.sin(math.pi / 4), 0.0, 0.0))
    assert _close(q, expected)


def test_gesture_pointing_at_an_unknown_bone_raises():
    with pytest.raises(talk_pose.TalkPoseError, match="not in the armature"):
        talk_pose.gesture_pose(BONES, {}, {"arm-lef": (1.0, 0.0, 0.0)})

"""Completing glTF actions into full poses (storyforge/stage/blender/channel_completeness.py), outside Blender."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import channel_completeness

BONES = ["root", "leg-left", "leg-right", "torso", "arm-left", "arm-right", "head"]


def _channel(bone, channel, n):
    return [(channel_completeness.fcurve_path(bone, channel), i) for i in range(n)]


# The REAL channels of `idle` in Kenney Mini Characters, measured 2026-09-28: it only rotates the arms, head and torso.
IDLE = [k for b in ("arm-left", "arm-right", "head", "torso") for k in _channel(b, "rotation_quaternion", 4)]


def test_kenney_idle_gets_legs_and_root_filled_in():
    """The original bug: after `walk`, throughout `idle` the character stood with one leg bent because idle does not key the legs."""
    missing = {(p, i) for p, i, _ in channel_completeness.missing_channels(BONES, IDLE)}
    for leg in ("leg-left", "leg-right"):
        assert all((channel_completeness.fcurve_path(leg, "rotation_quaternion"), i) in missing for i in range(4))
    assert all((channel_completeness.fcurve_path("root", "location"), i) in missing for i in range(3))
    assert (channel_completeness.fcurve_path("head", "rotation_quaternion"), 0) not in missing


def test_filled_values_are_rest():
    filled = {(p, i): v for p, i, v in channel_completeness.missing_channels(["leg-left"], [])}
    q = [filled[(channel_completeness.fcurve_path("leg-left", "rotation_quaternion"), i)] for i in range(4)]
    assert q == [1.0, 0.0, 0.0, 0.0]
    assert [filled[(channel_completeness.fcurve_path("leg-left", "scale"), i)] for i in range(3)] == [1.0, 1.0, 1.0]
    assert [filled[(channel_completeness.fcurve_path("leg-left", "location"), i)] for i in range(3)] == [0.0, 0.0, 0.0]


def test_computed_per_component():
    """An action that keys `location[2]` (the bob) but lacks `location[0]` must still have `location[0]` filled in."""
    missing = {(p, i) for p, i, _ in channel_completeness.missing_channels(["root"], [(channel_completeness.fcurve_path("root", "location"), 2)])}
    assert (channel_completeness.fcurve_path("root", "location"), 0) in missing
    assert (channel_completeness.fcurve_path("root", "location"), 2) not in missing


def test_complete_action_needs_nothing_filled():
    complete = [k for b in BONES for channel, n in (("location", 3), ("rotation_quaternion", 4), ("scale", 3))
                for k in _channel(b, channel, n)]
    assert channel_completeness.missing_channels(BONES, complete) == []


def test_fcurve_path_escapes_double_quotes():
    assert channel_completeness.fcurve_path('a"b', "location") == 'pose.bones["a\\"b"].location'

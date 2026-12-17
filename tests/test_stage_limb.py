"""Limb-motion amplitude (storyforge/stage/blender/limb.py), runnable outside Blender."""

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import limb


def _rotate(v, yaw):
    """Rotate a vector about Z, simulating the character's body turning while the limb does NOT move."""
    c, s = math.cos(yaw), math.sin(yaw)
    return (v[0] * c - v[1] * s, v[0] * s + v[1] * c, v[2])


def test_body_turn_is_not_limb_motion():
    """HARD BLOCK: the body turns while the hand keeps its pose, so the variance must be 0.

    The earlier version subtracted `wrist - origin` in the WORLD frame, so a body turn swept that vector
    around and produced variance unrelated to the hand. Measured on the Step 0-bis render run:
    `wrist_std_ratio` of `little-red` came out 0.0717 with 2 gestures and ALSO exactly 0.0717 with every
    gesture removed: the metric did not react at all to the thing it exists to certify.
    """
    local_vars = (0.18, -0.05, 1.0)                  # the hand stays still in the character's own frame
    yaws = [i * math.pi / 8 for i in range(9)]       # the body turns 180 degrees
    origins = [(0.0, 0.0, 0.0)] * len(yaws)
    points = [_rotate(local_vars, y) for y in yaws]
    assert limb.local_variance(points, origins, yaws) == pytest.approx(0.0, abs=1e-18)


def test_real_hand_motion_still_shows():
    """Tightening the measurement must NOT blind it: if the hand really changes pose the variance must be > 0."""
    origins = [(0.0, 0.0, 0.0)] * 4
    points = [(0.18, 0.0, 1.0), (0.18, 0.0, 1.0), (0.10, 0.0, 1.12), (0.10, 0.0, 1.12)]
    assert limb.local_variance(points, origins, [0.0] * 4) > 1e-4


def test_result_is_the_same_whether_or_not_the_body_turns():
    """The same hand motion measures the same number whether the body stands still or turns."""
    origins = [(0.0, 0.0, 0.0)] * 4
    local_vars = [(0.18, 0.0, 1.0), (0.18, 0.0, 1.0), (0.10, 0.0, 1.12), (0.10, 0.0, 1.12)]
    standing_still = limb.local_variance(local_vars, origins, [0.0] * 4)
    yaws = [0.0, 0.5, 1.0, 1.5]
    rotating = limb.local_variance([_rotate(v, y) for v, y in zip(local_vars, yaws)], origins, yaws)
    assert rotating == pytest.approx(standing_still)


def test_moving_root_does_not_count_as_hand_motion():
    """A character walking with the hand keeping its pose: the variance is still 0, relative to the root since the old version."""
    origins = [(x, 0.0, 0.0) for x in (0.0, 0.5, 1.0, 1.5)]
    points = [(g[0] + 0.18, 0.0, 1.0) for g in origins]
    assert limb.local_variance(points, origins, [0.0] * 4) == pytest.approx(0.0, abs=1e-18)


def test_empty_returns_zero():
    assert limb.local_variance([], [], []) == 0.0

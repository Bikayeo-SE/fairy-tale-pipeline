"""Piston gait for knee-less chibi characters (storyforge/stage/blender/piston_walk.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import piston_walk

N, A, H = 16, 0.19, 0.08


def test_stance_phase_moves_back_steadily_close_to_the_floor():
    """First half of the cycle: the leg moves back at a CONSTANT speed and stays on the floor: that is what pushes the root forward steadily."""
    track = piston_walk.trajectory(N, A, H)
    stance = track[: N // 2 + 1]
    assert all(z == 0.0 for _, z in stance)
    steps = [stance[i + 1][0] - stance[i][0] for i in range(len(stance) - 1)]
    assert steps == pytest.approx([-4 * A / N] * len(steps))


def test_swing_phase_lifts_and_returns_forward():
    track = piston_walk.trajectory(N, A, H)
    swing = track[N // 2 + 1 : N]
    assert all(z > 0 for _, z in swing)
    assert track[3 * N // 4][1] == pytest.approx(H)  # the apex of the arc in the middle of the swing phase
    assert track[N] == pytest.approx(track[0])  # the clip loops seamlessly


def test_two_legs_in_antiphase_always_have_one_stance_leg():
    right, left = piston_walk.trajectory(N, A, H, 0.0), piston_walk.trajectory(N, A, H, 0.5)
    assert all(zr == 0.0 or zl == 0.0 for (_, zr), (_, zl) in zip(right, left))


def test_stride_is_exactly_the_definition():
    """The stance leg moves back 2A in each half-cycle, so the root travels 4A per cycle. The same formula as cast.py."""
    assert piston_walk.stride_from(A, 1.0) == pytest.approx(0.76)
    assert piston_walk.stride_from(A, 1.25) == pytest.approx(0.95)


def test_too_short_a_cycle_raises():
    with pytest.raises(ValueError, match="at least 2 frames"):
        piston_walk.trajectory(1, A, H)

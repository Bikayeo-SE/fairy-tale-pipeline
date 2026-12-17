"""Splitting ground-contact runs (storyforge/stage/blender/stance.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import stance


def _slide(runs):
    """The largest slide along the X axis within a run: exactly the quantity measure_stage takes."""
    return max((max(p[0] for p in r) - min(p[0] for p in r) for r in runs if len(r) > 1), default=0.0)


def _on_floor(xs, z=0.0):
    return [(x, 0.0, z) for x in xs]


def test_still_catches_a_real_slide_during_stance():
    """HARD BLOCK: tightening the recognition must NOT blind the measurement.

    Every rule in `contact_runs` is derived from geometry/pose, not from the quantity being measured, on
    purpose. A condition like "small horizontal velocity" would remove exactly the hard frames, but it would
    also remove a stance foot that SLIDES FAST, i.e. the metric would be blind to precisely what it exists to
    catch. Measured for real on the Step 0-bis render run: with `pin_stance_foot` off the metric reports 17.07
    px, with it on 1.45 px, still a 12x difference, so it is still sensitive.
    """
    feet = _on_floor([0.0, 0.1, 0.2, 0.3, 0.4, 0.5])
    runs = stance.contact_runs(feet, [0.0] * 6)
    assert _slide(runs) == pytest.approx(0.4), "a real slide was swallowed"


def test_drops_the_landing_frame():
    """The FIRST frame of each run is the landing frame, not a stance frame.

    Measured on the Step 0-bis render run, the right ankle of `little-red`: frames 20 to 23 fly from x = -2.584
    to -2.201 and from frame 24 it stands still at -2.11 (8 mm of oscillation). The single step 23 to 24 is
    already 0.089 m, exactly the whole residue of `foot_slide_px` at the time.
    """
    feet = _on_floor([0.0, 0.0, 0.0], z=0.5) + _on_floor([1.0, 1.008, 1.006, 1.007])
    runs = stance.contact_runs(feet, [0.0] * 7)
    assert _slide(runs) == pytest.approx(0.002), "the landing frame is still counted"


def test_lower_other_foot_means_this_is_not_the_stance_foot():
    """The weight-bearing foot is the LOWER one: the same rule `build_scene.pin_stance_foot` uses."""
    feet = _on_floor([0.0, 0.2, 0.4, 0.6])
    other = [(0.0, 0.0, -0.10)] * 4          # the other foot is clearly lower throughout
    assert _slide(stance.contact_runs(feet, [0.0] * 4, other)) == 0.0
    # the same data with the other foot up high: now THIS is the stance foot and the slide must show
    high = [(0.0, 0.0, 0.30)] * 4
    assert _slide(stance.contact_runs(feet, [0.0] * 4, high)) == pytest.approx(0.4)


def test_turning_on_the_spot_must_not_count_as_sliding():
    """Turning the body on the spot sweeps the foot through world space, but it is NOT a foot sliding on the floor.

    The foot is 0.169 m off the axis of rotation on the dummy figure, so a 90 degree turn sweeps it up to 0.24 m
    even though the root stands still: measured on the Step 0-bis render run, the root stood still at x = -1.300
    while `foot_r` still drifted 0.21 m during the turn of the face towards the camera (D-045).
    """
    feet = _on_floor([0.0, 0.07, 0.14, 0.21, 0.28])
    assert _slide(stance.contact_runs(feet, [0.0, 0.4, 0.8, 1.2, 1.6])) == 0.0
    # the same foot data with the facing direction still: a real slide, which must show (except the landing frame)
    assert _slide(stance.contact_runs(feet, [0.0] * 5)) == pytest.approx(0.21)


def test_splits_the_run_when_the_foot_leaves_the_floor():
    """A foot that leaves the floor and touches down again at a very different X must be TWO runs, not merged into one big slide."""
    feet = _on_floor([0.0, 0.0, 0.0]) + _on_floor([0.5], z=0.30) + _on_floor([1.0, 1.0, 1.0])
    runs = stance.contact_runs(feet, [0.0] * 7)
    assert len(runs) == 2
    assert _slide(runs) == 0.0


def test_rotation_threshold_does_not_cut_on_floating_point_error():
    """A facing direction that is still but off by a few millionths of a radian must NOT count as rotating."""
    feet = _on_floor([0.0, 0.04, 0.09])
    yaws = [1.5708, 1.5708 + 1e-7, 1.5708 - 2e-7]
    assert _slide(stance.contact_runs(feet, yaws)) == pytest.approx(0.05)


def test_empty_returns_empty():
    assert stance.contact_runs([], []) == []


# --- stride_length: the stride from the IN-PLACE walk clip ----------------------------------------------

def test_stride_equals_twice_the_largest_separation():
    """A full cycle contains two steps, so stride = 2 x step."""
    a = [(0, +0.10, 0), (0, 0.0, 0), (0, -0.10, 0), (0, 0.0, 0)]
    b = [(0, -0.10, 0), (0, 0.0, 0), (0, +0.10, 0), (0, 0.0, 0)]
    stride, step = stance.stride_length(a, b)
    assert step == pytest.approx(0.20)
    assert stride == pytest.approx(0.40)


def test_stride_does_not_depend_on_how_high_the_foot_lifts():
    """Exactly where it differs from `contact_runs`: however high the foot lifts, the separation does not change.

    The Kenney `walk` clip lifts the foot 0.17 m on a leg only 0.176 m long, so every measurement based on
    "touching the floor" is blind. The separation of the two feet is not.
    """
    a = [(0, +0.10, 0.00), (0, -0.10, 0.90)]
    b = [(0, -0.10, 0.90), (0, +0.10, 0.00)]
    assert stance.stride_length(a, b)[0] == pytest.approx(0.40)


def test_stride_axis_can_be_changed():
    a = [(+0.3, 0, 0)]
    b = [(-0.3, 0, 0)]
    assert stance.stride_length(a, b, axis=0)[0] == pytest.approx(1.2)
    assert stance.stride_length(a, b, axis=1)[0] == pytest.approx(0.0)


def test_stride_with_mismatched_frame_counts_raises():
    with pytest.raises(ValueError, match="same, non-zero"):
        stance.stride_length([(0, 0, 0)], [(0, 0, 0), (0, 0, 0)])


def test_stride_with_empty_input_raises():
    with pytest.raises(ValueError, match="non-zero number of frames"):
        stance.stride_length([], [])

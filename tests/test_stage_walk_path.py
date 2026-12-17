"""The root follows the planned path (storyforge/stage/blender/walk_path.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import walk_path

FPS = 25
# Walks in from x = -2.5 to -0.5 in 2 s (frames 1..51), then stands still.
PATH = [{"t": 0.0, "xy": [-2.5, 3.2]}, {"t": 2.0, "xy": [-0.5, 3.2]}, {"t": 8.0, "xy": [-0.5, 3.2]}]
CLIPS = [{"name": "walk", "start_s": 0.0, "end_s": 2.0}, {"name": "idle", "start_s": 2.0, "end_s": 8.0}]


def _planned(n):
    return [walk_path.planned_position(PATH, (f - 1) / FPS) for f in range(1, n + 1)]


def test_interpolates_and_clamps_both_ends():
    assert walk_path.planned_position(PATH, -1.0) == (-2.5, 3.2)
    assert walk_path.planned_position(PATH, 1.0) == pytest.approx((-1.5, 3.2))
    assert walk_path.planned_position(PATH, 99.0) == (-0.5, 3.2)


def test_following_the_planned_path_exactly_gives_zero_deviation():
    assert walk_path.max_deviation(_planned(200), PATH, CLIPS, FPS) == pytest.approx(0.0)


def test_marching_on_the_spot_then_jumping_deviates_almost_the_whole_distance():
    """The REAL case of D-058: the root stuck near the destination throughout the walk-in, then jumping to the right place at the end."""
    anchors = [(-0.5, 3.2)] * 200
    assert walk_path.max_deviation(anchors, PATH, CLIPS, FPS) == pytest.approx(2.0)


def test_only_measures_inside_the_walk_window():
    """A deviation OUTSIDE the walk window (e.g. while standing to speak) does not count: that is not this metric's job."""
    anchors = _planned(200)
    anchors[150] = (9.0, 9.0)
    assert walk_path.max_deviation(anchors, PATH, CLIPS, FPS) == pytest.approx(0.0)


def test_no_walk_gives_zero():
    assert walk_path.max_deviation([(0.0, 0.0)] * 10, PATH, [CLIPS[1]], FPS) == 0.0


def test_empty_path_raises():
    with pytest.raises(ValueError, match="empty path"):
        walk_path.planned_position([], 0.0)

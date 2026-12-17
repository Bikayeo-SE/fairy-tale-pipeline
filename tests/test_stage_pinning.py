"""Stance-foot pinning math (storyforge/stage/blender/pinning.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import pinning


def _world(positions, offsets):
    """Foot positions in world space = root + offset, for each frame."""
    return [
        [(v[0] + c[0], v[1] + c[1], v[2] + c[2]) for c in pair]
        for v, pair in zip(positions, offsets)
    ]


def test_stance_foot_stands_still_and_touches_the_floor():
    """The LOWER foot must stand still in world space and have z = 0 at every frame of a stance.

    This is the invariant the whole function exists to keep. Before it existed, matching `cycles` to the
    distance only made the AVERAGE right: within a stance the root translates steadily over time while the
    foot follows `L*sin(theta)`; measured on the Step 0-bis render run, every stance already slid about 0.10 m
    even though `cycles` was exact.
    """
    # right foot in stance (z=0, moving back), left foot swinging (z>0)
    offsets = [
        [(0.20, 0.0, 0.00), (-0.20, 0.0, 0.10)],
        [(0.10, 0.0, 0.00), (-0.05, 0.0, 0.12)],
        [(0.00, 0.0, 0.00), (0.10, 0.0, 0.08)],
        [(-0.10, 0.0, 0.00), (0.20, 0.0, 0.01)],
    ]
    positions = pinning.root_positions(offsets)
    world = _world(positions, offsets)
    right_x = [frame[0][0] for frame in world]
    assert max(right_x) - min(right_x) < 1e-12, f"the stance foot slides: {right_x}"
    assert all(abs(frame[0][2]) < 1e-12 for frame in world), "the stance foot does not touch the floor z=0"


def test_root_does_not_jump_when_the_feet_swap():
    """When the stance foot swaps, the root must be CONTINUOUS: wherever the new foot lands it takes as its target."""
    offsets = [
        [(0.00, 0.0, 0.00), (0.30, 0.0, 0.05)],
        [(-0.15, 0.0, 0.00), (0.15, 0.0, 0.01)],
        [(-0.30, 0.0, 0.02), (0.00, 0.0, 0.00)],   # swap to the left foot
        [(-0.15, 0.0, 0.06), (-0.15, 0.0, 0.00)],
    ]
    positions = pinning.root_positions(offsets)
    steps = [
        abs(positions[i + 1][0] - positions[i][0]) for i in range(len(positions) - 1)
    ]
    assert max(steps) < 0.2, f"the root jumps at the swap: {steps}"
    # and the left foot stands still during its own stance
    world = _world(positions, offsets)
    assert abs(world[2][1][0] - world[3][1][0]) < 1e-12


def test_root_bobs_down_when_the_foot_lifts_away_from_the_root():
    """The root must BOB with it: the rig has no spare knee bend so the foot MUST lift at both ends of the stride.

    In the rest pose the hip is exactly thigh + shin away from the ankle (the leg is fully straight), so to place
    the ankle ahead while still touching the floor the leg would have to be LONGER than itself. The root sinking
    is the only way to keep the foot on the floor; measured on the real rig: amplitude 0.0585 m, 4.9 % of the height.
    """
    offsets = [[(0.0, 0.0, 0.00), (0.0, 0.0, 0.5)], [(0.0, 0.0, 0.06), (0.0, 0.0, 0.5)]]
    positions = pinning.root_positions(offsets)
    assert positions[0][2] == pytest.approx(0.0)
    assert positions[1][2] == pytest.approx(-0.06), "the root does not bob when the foot lifts away from it"


def test_empty_list_returns_empty():
    assert pinning.root_positions([]) == []


# ---------------------------------------------------------------- floor contact point (D-054)


def test_pre_built_bone_pins_the_tail_which_is_the_toe():
    """The dummy figure: the foot runs from the ankle (z 0.05) to the toe touching the floor (z 0), so pin the tail as before."""
    assert pinning.ground_contact_tip("foot_r", {}) == "tail"


def test_bone_created_by_refine_bones_pins_the_head():
    """Kenney: the head of foot-right sits EXACTLY at the floor contact point measured from the skin; the tail floats 7.4 cm above.
    Pinning the tail makes the contact point sweep an arc as the shin rotates: foot_slide_px 15.1 on the real scene."""
    refine = {"foot_r": {"parent": "leg-right", "at": "min_z"}, "hand_r": {"parent": "arm-right", "at": "min_z"}}
    assert pinning.ground_contact_tip("foot_r", refine) == "head"
    assert pinning.ground_contact_tip("foot_l", refine) == "tail"  # not created, so it follows the pre-built convention


def test_unknown_at_rule_raises_instead_of_guessing():
    with pytest.raises(ValueError, match="floor contact point of this rule is not known"):
        pinning.ground_contact_tip("foot_r", {"foot_r": {"parent": "leg-right", "at": "max_y"}})


def test_on_the_swap_frame_the_root_still_advances_with_no_stall():
    """D-058: on the swap frame the root is decided by the OLD stance foot, which is still on the floor. The old version took the root of the
    PREVIOUS frame, so the root stalled for one frame and the old foot was dragged back (1.8 cm on tier-B scene 2)."""
    v = 0.1  # the stance foot moves back 0.1 m per frame relative to the root, so the root must advance a steady 0.1 m per frame
    offsets = [
        [(0.2, 0.0, 0.00), (-0.2, 0.0, 0.05)],
        [(0.1, 0.0, 0.00), (-0.1, 0.0, 0.05)],
        [(0.0, 0.0, 0.00), (0.0, 0.0, 0.05)],
        [(-0.1, 0.0, 0.01), (0.2, 0.0, 0.00)],   # swap to the left foot: the right foot starts to lift
        [(-0.1, 0.0, 0.05), (0.1, 0.0, 0.00)],
    ]
    positions = pinning.root_positions(offsets)
    steps = [positions[i + 1][0] - positions[i][0] for i in range(len(positions) - 1)]
    assert steps == pytest.approx([v] * 4), f"the root does not advance steadily across the swap frame: {steps}"
    world = _world(positions, offsets)
    # the right foot stands still throughout its own stance, INCLUDING the swap frame (frame 3, where it has lifted 1 cm)
    assert world[0][0][0] == pytest.approx(world[3][0][0])

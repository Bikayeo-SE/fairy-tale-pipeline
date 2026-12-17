"""Split the GROUND CONTACT runs of a foot. PURE: no `bpy` import, so it is testable outside Blender.

`measure_stage.py` handles the Blender side (reading bone positions per frame); the run-splitting rules
live here. Split out because `storyforge/stage/blender/` cannot import `storyforge` (see the docstring at the
top of `build_scene.py`), so a sibling module that never touches `bpy` is the only way for the test suite to
reach this part.
"""

# Tolerance for counting as "on the ground": Z within this of the lowest observed point, in metres.
GROUND_CONTACT_TOL_M = 0.02

# Threshold for counting as "rotating", radians per frame. 0.001 rad ~ 0.06 degrees: small enough not to
# miss a real turn (the `plan.FACE_CAMERA_RAMP_S` ramp of 0.4 s for 90 degrees gives about 0.063 rad/frame,
# 63 times the threshold), large enough not to cut wrongly because of floating-point error while the facing
# direction is still.
ROTATION_THRESHOLD_RAD = 0.001


def contact_runs(feet, yaws, other_feet=None):
    """The unbroken ground-contact runs, each run being a list of foot positions `(x, y, z)`.

    Three cutting rules, each excluding something that is NOT "a stance foot sliding on the floor":

    1. **Off the floor** (Z outside `GROUND_CONTACT_TOL_M` of the lowest point). A foot between two steps
       leaves the floor and touches down again at a very different X, which still satisfies the Z condition
       both times, so merging them would produce exactly the distance the character WALKED instead of the
       slide of one stance.

    2. **Rotating** (`yaw` changes by more than `ROTATION_THRESHOLD_RAD`). The foot is offset from the axis
       of rotation (measured on the dummy figure: 0.169 m), so an in-place 90 degree turn sweeps it as far as
       0.24 m in world space EVEN WHEN THE ROOT STANDS STILL. Measured on the Step 0-bis render run: the root
       stood still at x = -1.300 while `foot_r` still drifted 0.21 m during the turn of the face towards
       the camera. Rotating a rigid body displaces every point off the axis; a real person turning on the
       spot ALSO moves their feet, unless they lift and replant them (D-045).

    3. **The OTHER foot is lower** (`other_feet`, optional). The weight-bearing foot is the LOWER one,
       exactly the rule `build_scene.pin_stance_foot` uses to pin the foot, so the measurement and the
       pinning are consistent by construction. Without `other_feet` (the archetype does not declare
       `bones.foot_l`) this rule is skipped.

    And **the FIRST frame of each run is dropped**: that is the LANDING frame, not a stance frame. Measured
    on the Step 0-bis render run, the right ankle of `little-red`: frames 20 to 23 fly from x = -2.584 to
    -2.201, then from frame 24 it stands still at -2.11 (8 mm of oscillation): the single step 23 to 24 is
    already 0.089 m, equal to the entire measured residue. Dropping one frame loses 1/N of the slide of a
    stance run of N frames (N ~ 12 at a normal walking pace), negligible next to counting the whole
    touch-down as sliding.

    Do NOT use a "small horizontal velocity" condition to recognise the stance phase, even though it would
    exclude exactly these frames: a stance foot that SLIDES FAST would be excluded too, so the metric would
    be blind to precisely what it exists to catch. The three rules above are all derived from geometry/pose,
    not from the quantity being measured.
    """
    if not feet:
        return []
    lowest = min(p[2] for p in feet)
    rotating = [False] + [
        abs(yaws[i] - yaws[i - 1]) > ROTATION_THRESHOLD_RAD for i in range(1, len(yaws))
    ]
    runs, cur = [], []
    for i, (p, is_turning) in enumerate(zip(feet, rotating)):
        grounded = p[2] <= lowest + GROUND_CONTACT_TOL_M and not is_turning
        if grounded and other_feet is not None:
            grounded = p[2] <= other_feet[i][2] + GROUND_CONTACT_TOL_M
        if grounded:
            cur.append(p)
        else:
            if len(cur) > 1:
                runs.append(cur[1:])   # drop the landing frame
            cur = []
    if len(cur) > 1:
        runs.append(cur[1:])
    return runs


# The WALK axis of the 3D rig is Y (the forward axis is -Y, see D-043). Declared as a constant so
# `stride_length` does not have to guess, and so that wherever the axis convention changes it changes in
# exactly one place.
WALK_AXIS = 1


def stride_length(feet_a, feet_b, axis=WALK_AXIS):
    """Stride of one cycle of the IN-PLACE `walk` clip, measured on the clip's own geometry.

    `feet_a`/`feet_b`: the `(x, y, z)` positions of the two feet per frame, RELATIVE to the character root,
    covering exactly one full cycle. Returns `(stride, step)` in the unit of the input.

    HOW IT IS MEASURED: step = the LARGEST separation between the two feet along the walk axis over the
    whole cycle (when the legs are spread widest). A full cycle contains two steps, so stride = 2 x step.

    WHY NOT `pinning.root_positions`: that function picks the LOWER foot as the stance foot, which is right
    for PINNING the foot while rendering but wrong for MEASURING. The Kenney Mini Characters `walk` clip has
    a phase where both feet are off the floor: at frame 4 the right foot is at z = 0.085 while its own lowest
    point is 0.045, so it is only "lower", not touching the ground. Pinning to a foot that is swinging
    FORWARD pulls the root back and cancels the real distance travelled: it measured 0.017 m for one cycle,
    i.e. almost standing still.

    WHY NOT `contact_runs` above: it cuts at `GROUND_CONTACT_TOL_M` = 2 cm, which suits a normal gait but
    not a clip with high foot lift. In the same clip the foot rises to 0.17 m on a leg only 0.176 m long, so
    the longest "ground contact" run is only 2 frames and the total measured distance is 0.069 m, also almost
    standing still. The separation of the two feet does not depend on how high the foot is lifted.

    BUILT-IN CROSS-CHECK: `stride / cycle_duration` must be roughly `plan.WALK_SPEED_MPS`. The two numbers
    are independent (one chosen by whoever made the clip, one chosen by the project), so their agreement is
    strong evidence. Measured on child_girl.glb: 1.009 m/s against 1.1 m/s, 8.3% off.
    """
    if not feet_a or len(feet_a) != len(feet_b):
        raise ValueError(f"the two feet must have the same, non-zero number of frames: {len(feet_a)} vs {len(feet_b)}")
    step = max(abs(a[axis] - b[axis]) for a, b in zip(feet_a, feet_b))
    return 2.0 * step, step

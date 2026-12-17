"""A placeholder character described as PURE DATA - no `bpy` here.

Why this character exists: `--stage3d` could not run even once until someone had downloaded a CC0 mesh
file with exactly the required set of actions, so the whole pipeline was blocked behind a manual task. This
character has bone names, stride and actions KNOWN IN ADVANCE, so it removes that blocker, serves as a jig
for measuring the acceptance criteria, and is the control group that separates "pipeline bugs" from "CC0 asset bugs".

The shapes are deliberately crude: this is a mannequin for testing the pipeline, NOT a character for release.

The axis convention matches the rest of the stage: z is height, feet at z = 0. The camera sits at the origin
looking along +y (`storyforge/stage/geometry.py`), so to turn the FACE towards the camera the character must
look along -y (face towards the origin) - body depth lies on the y axis, body width on the x axis.
"""

from __future__ import annotations

import math

# All coordinates in BONES are at this reference height; `build_figure` scales them linearly.
REFERENCE_HEIGHT_M = 1.0

# (name, parent, head, tail) - head is the bone's pivot, tail is its end point.
# Child proportions on an adult: big head, short legs - fits the story's "round face, dot eyes" style.
BONES: tuple[tuple[str, str | None, tuple[float, float, float], tuple[float, float, float]], ...] = (
    ("root",       None,      (0.000, 0.0, 0.520), (0.000, 0.0, 0.640)),
    ("torso",      "root",    (0.000, 0.0, 0.640), (0.000, 0.0, 0.790)),
    ("head",       "torso",   (0.000, 0.0, 0.790), (0.000, 0.0, 1.000)),
    ("upper_arm_r", "torso",  (-0.090, 0.0, 0.770), (-0.150, 0.0, 0.660)),
    ("hand_r",     "upper_arm_r", (-0.150, 0.0, 0.660), (-0.190, 0.0, 0.560)),
    ("upper_arm_l", "torso",  (0.090, 0.0, 0.770), (0.150, 0.0, 0.660)),
    ("hand_l",     "upper_arm_l", (0.150, 0.0, 0.660), (0.190, 0.0, 0.560)),
    # The leg has THREE SEGMENTS thigh -> shin -> foot, with a real ankle (the old rigid thigh-to-ground
    # segment got both the stride radius and the ankle measurement point wrong - see walk_stride_m and
    # measure_stage.py). Knee at z = 0.285; ankle at z = 0.050 (within the 0.04-0.06 range a real Mixamo
    # rig also has). The foot is almost level, toe pointing towards -y - the SAME direction as the rig's face
    # (mouth at negative y, `back` anchor at positive y), sole on the ground at z = 0. Before D-043 the toe
    # pointed to +x following the "rig faces right" convention of the 2D cutout rig
    # (`storyforge/animate/`), an IMAGE-SPACE convention that does not apply to the 3D stage: it made the
    # foot point SIDEWAYS relative to the walking direction and put the FK model in the wrong plane.
    ("thigh_r",    "root",    (-0.055, 0.0, 0.520), (-0.055, 0.0, 0.285)),
    ("shin_r",     "thigh_r", (-0.055, 0.0, 0.285), (-0.055, 0.0, 0.050)),
    ("foot_r",     "shin_r",  (-0.055, 0.0, 0.050), (-0.055, -0.130, 0.000)),
    ("thigh_l",    "root",    (0.055, 0.0, 0.520), (0.055, 0.0, 0.285)),
    ("shin_l",     "thigh_l", (0.055, 0.0, 0.285), (0.055, 0.0, 0.050)),
    ("foot_l",     "shin_l",  (0.055, 0.0, 0.050), (0.055, -0.130, 0.000)),
    # Anchor bone for back-worn accessories - no sizeable shape of its own, only for attaching things.
    ("back",       "torso",   (0.000, 0.045, 0.720), (0.000, 0.085, 0.720)),
)

BONE_NAMES = frozenset(b[0] for b in BONES)

# Box enclosing each bone: (width x, depth y, height z) at REFERENCE_HEIGHT_M.
PARTS: dict[str, tuple[float, float, float]] = {
    "root":        (0.150, 0.090, 0.120),
    "torso":       (0.170, 0.100, 0.150),
    "head":        (0.180, 0.170, 0.210),
    "upper_arm_r": (0.055, 0.055, 0.130),
    "hand_r":      (0.050, 0.050, 0.110),
    "upper_arm_l": (0.055, 0.055, 0.130),
    "hand_l":      (0.050, 0.050, 0.110),
    "thigh_r":     (0.070, 0.070, 0.235),
    "shin_r":      (0.060, 0.060, 0.235),
    "foot_r":      (0.065, 0.130, 0.045),
    "thigh_l":     (0.070, 0.070, 0.235),
    "shin_l":      (0.060, 0.060, 0.235),
    "foot_l":      (0.065, 0.130, 0.045),
    "back":        (0.010, 0.010, 0.010),  # almost invisible: just an anchor point
}

MATERIAL_OF: dict[str, str] = {
    "root": "garment_main", "torso": "garment_main", "head": "skin",
    "upper_arm_r": "skin", "hand_r": "skin", "upper_arm_l": "skin", "hand_l": "skin",
    "thigh_r": "garment_accent", "thigh_l": "garment_accent",
    "shin_r": "shoes", "shin_l": "shoes",
    "foot_r": "shoes", "foot_l": "shoes",
    "back": "garment_main",
}

# Mouth anchor at REFERENCE_HEIGHT_M: centre and width. The face turns towards the camera along -y (see
# the file's first docstring), so the mouth sticks out of the front of the head at NEGATIVE y; for the same
# reason the accessory bone `back` in PARTS/BONES above sits at POSITIVE y (behind the back, hidden from the camera).
MOUTH_CENTER = (0.0, -0.088, 0.855)
MOUTH_WIDTH = 0.060

# Six mouth shapes, matching MOUTH_SPRITE_KEYS in core/config.py and viseme_map in config/animate.yaml.
# (width, height) as ratios of MOUTH_WIDTH - do not invent another key set, viseme_map already maps
# Rhubarb A..H,X onto exactly these six keys (Task 5, read by storyforge/stage/blender/mouth.py).
MOUTH_SHAPES: dict[str, tuple[float, float]] = {
    "A": (1.00, 0.10),   # closed
    "B": (0.95, 0.28),   # slightly open
    "C": (0.90, 0.52),   # half open
    "D": (0.62, 0.62),   # round
    "E": (1.05, 0.80),   # wide open
    "F": (1.00, 0.16),   # pressed
}


def build_mouth(height_m: float) -> dict:
    """The anchor and six mouth shapes, already scaled, JSON-serialisable."""
    k = height_m / REFERENCE_HEIGHT_M
    w = MOUTH_WIDTH * k
    return {
        "center": [c * k for c in MOUTH_CENTER],
        "parent": "head",
        "width": w,  # kept: Task 1 already has a test reading this key, and it is the nominal width
        "shapes": {name: [w * fw, w * fh] for name, (fw, fh) in MOUTH_SHAPES.items()},
    }


def build_figure(height_m: float) -> dict:
    """Description of the figure scaled to `height_m`, JSON-serialisable, to embed directly in `scene_plan.json`.

    Returns absolute coordinates (not relative to the parent) because the Blender side builds the armature
    from `edit_bones`, which also uses absolute coordinates - one less error-prone coordinate change at the boundary between the two languages.
    """
    if height_m <= 0:
        raise ValueError(f"height_m must be positive, got {height_m}")
    k = height_m / REFERENCE_HEIGHT_M
    return {
        "bones": [
            {
                "name": name,
                "parent": parent,
                "head": [c * k for c in head],
                "tail": [c * k for c in tail],
                "part": [d * k for d in PARTS[name]],
                "material": MATERIAL_OF[name],
            }
            for name, parent, head, tail in BONES
        ],
        "mouth": build_mouth(height_m),
    }


# ---------------------------------------------------------------------------
# Poses, talk gestures, walk cycle - Task 2.
# ---------------------------------------------------------------------------

# Thigh swing amplitude while walking, degrees. This number decides the stride - changing it changes `stride_m`.
WALK_THIGH_DEG = 26.0
WALK_ARM_DEG = 18.0
# Knee bend amplitude while the leg swings through mid-step, degrees. Without a bent knee the leg is a rigid
# stick pivoting at the hip - there is no stance phase (the foot never truly "stands still" compared with the swing), so
# `measure_stage.py` cannot get any meaningful `foot_slide_px`.
WALK_KNEE_SWING_DEG = 55.0
WALK_CYCLE_FRAMES = 25  # one cycle (two steps) in 1 s at 25 fps

# Pose name -> {bone name -> Euler XYZ angle, degrees}. A bone not listed counts as 0 degrees (no rotation).
POSES: dict[str, dict[str, tuple[float, float, float]]] = {
    # The standing pose = every bone at rest. Since D-044 `_pose_keys` fills 0 degrees for every bone not
    # named, so `{}` would also generate this very full action; `root` is kept explicit only so the `idle` entry
    # reads at once as "deliberately empty", not as an omission.
    "idle": {"root": (0.0, 0.0, 0.0)},
    "listen": {"head": (0.0, 0.0, 8.0)},
    "point": {"upper_arm_r": (-75.0, 0.0, 0.0), "hand_r": (-10.0, 0.0, 0.0)},
    "surprised": {
        "upper_arm_r": (-115.0, 0.0, 0.0),
        "upper_arm_l": (-115.0, 0.0, 0.0),
        "head": (-8.0, 0.0, 0.0),
    },
    "sitting": {
        "thigh_r": (-85.0, 0.0, 0.0),
        "thigh_l": (-85.0, 0.0, 0.0),
        "foot_r": (85.0, 0.0, 0.0),
        "foot_l": (85.0, 0.0, 0.0),
    },
}

# Four talk gestures, matching GESTURE_CLIPS = ("talk_a", "talk_b", "talk_c", "talk_d") in plan.py.
# They must be CLEARLY DISTINCT: spec §6.4 counts distinct gestures, and "arms in one pose" is exactly the complaint
# that gave rise to this whole direction.
TALK_GESTURES: tuple[dict[str, tuple[float, float, float]], ...] = (
    {"upper_arm_r": (-42.0, 0.0, 0.0), "hand_r": (-28.0, 0.0, 0.0)},
    {"upper_arm_r": (-28.0, 0.0, -20.0), "hand_r": (-55.0, 0.0, 0.0)},
    {"upper_arm_l": (-38.0, 0.0, 0.0), "hand_l": (-32.0, 0.0, 0.0)},
    {
        "upper_arm_r": (-30.0, 0.0, 0.0),
        "upper_arm_l": (-30.0, 0.0, 0.0),
        "torso": (-5.0, 0.0, 0.0),
    },
)

_GESTURE_CLIP_NAMES = ("talk_a", "talk_b", "talk_c", "talk_d")

# The module's contract: exactly these clips are generated. `config/cast/placeholder.yaml` must declare
# exactly the same, and Task 3 has a test comparing the two - a mismatch makes `apply_clips` SystemExit midway.
CLIP_NAMES = ("idle", "walk", "point", "sit_down", "sitting", "surprised", "listen") + _GESTURE_CLIP_NAMES


def _rotate_yz(v: tuple[float, float], deg: float) -> tuple[float, float]:
    """Rotate the vector `(y, z)` by `deg` about the X axis - the walking plane of the 3D rig (D-043).

    This is the standard planar rotation; used to build the leg FK (see `_leg_rest_vectors`/`_leg_toe_y`).
    The sign matches Blender: leg bones rotate about the LOCAL X axis and local X coincides with world X, so a
    POSITIVE angle swings the toe to +y (BACKWARDS, since the face turns to -y) - measured on Blender 4.5.14, see D-043.
    """
    th = math.radians(deg)
    c, s = math.cos(th), math.sin(th)
    y, z = v
    return (y * c - z * s, y * s + z * c)


def _leg_rest_vectors(side: str) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """Vector `(y, z)` from head to tail of the thigh/shin/foot on side `side` ("r"/"l"), at
    `REFERENCE_HEIGHT_M` - taken straight from `BONES`, not retyped by hand, so the geometry never drifts
    away from the real bone table."""
    by = {name: (head, tail) for name, _p, head, tail in BONES}

    def vec(name: str) -> tuple[float, float]:
        head, tail = by[name]
        return (tail[1] - head[1], tail[2] - head[2])

    return vec(f"thigh_{side}"), vec(f"shin_{side}"), vec(f"foot_{side}")


def _leg_toe_y(side: str, thigh_deg: float, shin_deg: float, foot_deg: float) -> float:
    """The y coordinate of the toe (tail of the `foot_*` bone) relative to the hip, at `REFERENCE_HEIGHT_M`.

    Three-segment planar FK, exactly how a child bone inherits its parent's rotation (Blender pose bone):
    the knee carries the thigh angle; the ankle carries the thigh angle PLUS the local shin angle (`shin_deg` is
    the `shin_*` bone's own angle, not an absolute one); the toe carries all three accumulated.
    """
    thigh_rest, shin_rest, foot_rest = _leg_rest_vectors(side)
    knee_y, knee_z = _rotate_yz(thigh_rest, thigh_deg)
    world_shin_deg = thigh_deg + shin_deg
    d_ankle_y, d_ankle_z = _rotate_yz(shin_rest, world_shin_deg)
    ankle_y, _ankle_z = knee_y + d_ankle_y, knee_z + d_ankle_z
    world_foot_deg = world_shin_deg + foot_deg
    d_toe_y, _d_toe_z = _rotate_yz(foot_rest, world_foot_deg)
    return ankle_y + d_toe_y


def _walk_leg_schedule() -> dict[str, tuple[float, float, float, float]]:
    """Four angle keys (degrees) for ONE leg in the standard half-cycle - the other leg is half a cycle out
    of phase, derived with `_shift_half_cycle`, not from a separate angle table.

    Key 0: heel strike, thigh swung forward `+A`, knee straight (stance). Key 1: mid-stance, thigh vertical,
    knee still straight. Key 2: toe-off, thigh back `-A`, knee still straight. Key 3: mid-swing, thigh
    vertical again but the knee bent `B` so the toe leaves the ground - without this bend the leg is a rigid
    stick pivoting at the hip, with no stance phase in which to measure `foot_slide_px`.

    The `foot` column: the local ACCUMULATED angle of the `foot_*` bone. At the three stance keys (0, 1, 2 -
    where `shin` is always 0) it is chosen as exactly `-(thigh + shin)` so the foot's ABSOLUTE angle is 0, i.e. the
    sole stays LEVEL throughout the stance phase however much the thigh tilts - this is the only mechanism that
    lets `foot_slide_px` yield a meaningful number (with the old rigid-stick leg there is no "foot flat" moment at all).
    Key 3 is mid-swing and need not stay flat; it is 0 so the foot lifts naturally with the knee bend.
    """
    # SIGN per D-043: the face turns to -y, and a POSITIVE thigh angle swings the toe to +y (BACKWARDS) -
    # measured on Blender 4.5.14. So key 0 "heel strike, thigh swung FORWARD" is `-a`, and key 2 "toe-off,
    # thigh BACK" is `+a`. Throughout the stance phase (key 0 -> 1 -> 2) the foot therefore slides back towards +y by exactly the
    # distance the root advances towards -y, i.e. stays still in world space - which is what `foot_slide_px` measures.
    a, b = WALK_THIGH_DEG, WALK_KNEE_SWING_DEG
    thigh = (-a, 0.0, a, 0.0)
    shin = (0.0, 0.0, 0.0, b)
    foot = tuple(-(t + s) for t, s in zip(thigh, shin))  # (a, 0.0, -a, 0.0)
    return {"thigh": thigh, "shin": shin, "foot": foot}


def _shift_half_cycle(vals: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """Shift the phase by exactly half a cycle (2 of 4 keys) - the left leg always stands/swings half a beat apart from the right."""
    return vals[2:] + vals[:2]


def walk_stride_m(height_m: float) -> float:
    """The distance covered in one CYCLE (two steps), derived from the leg geometry as built (FK), not
    a hand-typed constant.

    One STEP is half a cycle: from key 0 (heel strike, thigh `+A`) to key 2 (toe-off, thigh `-A`).
    At BOTH keys the foot is FLAT (see `_walk_leg_schedule`), so the toe and the ankle are offset by a
    FIXED amount throughout the stance phase - the distance the toe travels between those two keys, computed by
    FK (`_leg_toe_y`), is the length of one step. A cycle has two steps (right then left, symmetric
    via `_shift_half_cycle`), hence the doubling.

    This number MUST match the geometry: another system (Task 4, outside this file) uses it to translate the
    root at constant velocity so the planted foot stays still in the world frame - any deviation from the real
    geometry is a sliding foot, exactly the bug `foot_slide_px` was created to catch.
    """
    k = height_m / REFERENCE_HEIGHT_M
    sched = _walk_leg_schedule()
    thigh, shin, foot = sched["thigh"], sched["shin"], sched["foot"]
    toe_heel_strike = _leg_toe_y("r", thigh[0], shin[0], foot[0])
    toe_toe_off = _leg_toe_y("r", thigh[2], shin[2], foot[2])
    step_m = abs(toe_heel_strike - toe_toe_off) * k
    return 2.0 * step_m


def _pose_keys(angles: dict[str, tuple[float, float, float]], frame: int) -> list[dict]:
    """Keys for EVERY bone at `frame`, filling 0 degrees for bones not in `angles` - D-044.

    `angles` is the SOURCE form, naming only bones that differ from rest for readability; the GENERATED
    form must be a COMPLETE pose. Reason: an NLA strip in `REPLACE` mode only overrides the CHANNELS its action
    has, so an action missing a bone lets that bone fall through to the track below - where the PREVIOUS strip
    still `HOLD_FORWARD`s its final pose. Measured on the Step 0-bis render pass: `idle` (keying only `root`) left `soi`
    holding `upper_arm_r/l = -30` and `torso = -5` from `talk_d` for the rest of the scene; even the
    +-4.5 degrees at the start of the scene was left over from `walk`, so from the end of the walk on the character
    did not have a single frame in a true rest pose.

    This is the ONLY CHOKE POINT generating keyframes for `_walk_keys`, static poses and talk gestures alike, so forcing
    all bones here is enough for every path - nowhere else can produce an action missing bones.
    """
    return [
        {"bone": b, "frame": frame, "rot_deg": list(angles.get(b, (0.0, 0.0, 0.0)))}
        for b in sorted(BONE_NAMES)
    ]


def _walk_keys(n: int) -> list[dict]:
    """Five keys: right heel strike -> right mid-stance -> right toe-off (= left heel strike) ->
    left mid-stance -> closing back to the first key.

    The last key (frame `1 + n`) repeats the first key (frame `1`) VERBATIM so the cycle closes - without
    this every NLA loop would jerk at the join.
    """
    sched = _walk_leg_schedule()
    thigh_r, shin_r, foot_r = sched["thigh"], sched["shin"], sched["foot"]
    thigh_l = _shift_half_cycle(thigh_r)
    shin_l = _shift_half_cycle(shin_r)
    foot_l = _shift_half_cycle(foot_r)
    # The arms flip sign together with the thighs (D-043) to stay in OPPOSITE PHASE: at key 0 the right leg
    # swings forward so the right arm goes back. Keeping the old sign while the thighs changed would produce a gait with "arm and leg on the same side".
    arm = WALK_ARM_DEG
    arm_r = (arm, 0.0, -arm, 0.0)
    arm_l = (-arm, 0.0, arm, 0.0)

    def angles_at(i: int) -> dict[str, tuple[float, float, float]]:
        return {
            "thigh_r": (thigh_r[i], 0.0, 0.0), "shin_r": (shin_r[i], 0.0, 0.0), "foot_r": (foot_r[i], 0.0, 0.0),
            "thigh_l": (thigh_l[i], 0.0, 0.0), "shin_l": (shin_l[i], 0.0, 0.0), "foot_l": (foot_l[i], 0.0, 0.0),
            "upper_arm_r": (arm_r[i], 0.0, 0.0), "upper_arm_l": (arm_l[i], 0.0, 0.0),
        }

    frames = (1, 1 + n // 4, 1 + n // 2, 1 + 3 * n // 4)
    out: list[dict] = []
    for i, f in enumerate(frames):
        out += _pose_keys(angles_at(i), f)
    out += _pose_keys(angles_at(0), 1 + n)  # close the cycle: the last key repeats the first VERBATIM
    return out


def build_actions(height_m: float, fps: int) -> dict:
    """Every action of the placeholder character, JSON-serialisable, to embed in `scene_plan.json`.

    A static pose still generates a two-frame action with identical frames, so every clip takes the same path in
    `apply_clips` (a clip with no action is a `SystemExit` there).
    """
    n = max(4, round(WALK_CYCLE_FRAMES * fps / 25))
    acts: dict[str, dict] = {
        "walk": {
            "loop": True,
            "frames": 1 + n,
            "stride_m": walk_stride_m(height_m),
            "keys": _walk_keys(n),
        },
    }
    static_poses = {
        "idle": POSES["idle"],
        "listen": POSES["listen"],
        "point": POSES["point"],
        "surprised": POSES["surprised"],
        "sitting": POSES["sitting"],
        "sit_down": POSES["sitting"],
    }
    for clip, angles in static_poses.items():
        acts[clip] = {
            "loop": False,
            "frames": 2,
            "stride_m": None,
            "keys": _pose_keys(angles, 1) + _pose_keys(angles, 2),
        }
    for clip, angles in zip(_GESTURE_CLIP_NAMES, TALK_GESTURES):
        acts[clip] = {
            "loop": False,
            "frames": 2,
            "stride_m": None,
            "keys": _pose_keys(angles, 1) + _pose_keys(angles, 2),
        }
    return acts

"""`scene_plan.json` - every decision for one scene, computed in plain Python.

Blender only reads this file. No decision lives in the Blender script, so the tests run without
installing Blender, and the build is deterministic at the decision layer (spec §2, §6.2).

Units: metres in Blender space; `t` is seconds from the start of the scene; angles in `facing_deg` are degrees,
in `CameraKey.rot_rad` they are radians (Blender takes radians).
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass, field, replace
from itertools import pairwise
from pathlib import Path

from storyforge.animate.motion import TalkWindow, gesture_index, segment_time
from storyforge.core import vocab
from storyforge.core.config import StageConfig
from storyforge.stage.cast import resolve_cast
from storyforge.stage.geometry import (
    StageCamera,
    camera_height_for_foot,
    camera_pose,
    project,
    solve_camera,
)

log = logging.getLogger(__name__)

# v2: added sensor_mm (hand-matched with build_scene.py, see the "SENSOR_MM hard-coded" fix). The old
# plan (v1) lacks this key - bump the version so a leftover v1 plan fails with a clear ValueError in
# from_json instead of dying with an obscure KeyError on "sensor_mm".
# v3: added CharPlan.bones (Task 11) - measure_stage.py needs the REAL leg/wrist bone names of the mesh to
# measure the §6.4 acceptance criteria, and must not guess ("RightFoot"/"RightHand") like the first draft of the
# brief: those names are right only by coincidence for child_girl.yaml and wrong for any other
# archetype. `ArchetypeConfig.bones` is passed down to CharPlan along the same path `clip_actions` took, so
# measure_stage.py (which runs inside Blender and cannot import storyforge) reads it straight from the JSON.
# v4: added ScenePlan3D.device (CPU|GPU, from StageConfig) and release_width (width of the RELEASE frame,
# not the canvas - measure_stage.py needs this number to convert metres to pixels as spec §6.4 says; see the
# "pixel conversion" fix in the last round of fixes before the GPU handover: `output` in the plan is the
# CANVAS size (frame x canvas_scale, see build_scene_plan), so dividing by it directly gives a pixel count that is WRONG by about
# canvas_scale times, and build_scene.py cannot import storyforge to recompute canvas_scale itself).
# v8 (2026-09-28): added CharPlan.gestures - the CC0 clip library has no talking animation, so the gestures
# `talk_a`..`talk_d` are BUILT from keyframes; this list is the archetype's `gesture_angles` (or
# `figure.TALK_GESTURES`) mapped to the mesh's real bone names (build_scene.py cannot import storyforge).
# v7 (2026-09-28): added CharPlan.atlas_grid/atlas_columns - CC0 meshes use ONE texture atlas named
# `colormap`, so match-by-name covers a whole single-colour character; slots are split by atlas COLUMN. See
# storyforge/stage/blender/atlas.py.
# v6 (2026-09-28, Step 1 of the GPU checklist): added CharPlan.refine_bones - a real CC0 mesh (Kenney Mini
# Characters) has only 7 bones, one per limb, so hand/foot bones must be generated before
# measuring. See storyforge/stage/blender/rig_refine.py.
# v5 (Phase 2, Tasks 1-3): added CharPlan.figure/actions/stride_m/mouth_slot/prop_meshes and
# ClipRef.cycles - the path that builds the PLACEHOLDER character in code (storyforge/stage/figure.py) instead of importing a
# glTF file, plus room for Task 4 (number of step cycles) and Task 6 (bone-attached props) to fill in later. ONE
# single bump for all of Phase 2:
# no scene_plan.json has been written outside a test temp directory yet, so intermediate version
# numbers are not needed - every extra bump is another chance for PLAN_VERSION and build_scene.py.EXPECTED_PLAN_VERSION
# to drift apart.
# v9 (2026-09-28): added CharPlan.mouth_decal - a glTF mesh with a PRE-DRAWN mouth (Kenney) rendered mute because
# `mouth.apply` only knows `figure["mouth"]` of the builtin character. Blender measures the smile in the mesh, repaints
# it in skin colour, and builds the mouth shapes at exactly that spot. See storyforge/stage/blender/mouth_decal.py.
# v10 (2026-09-28): added CharPlan.atlas_cells; atlas_grid may be [columns, rows] - the real Kenney atlas is
# 16 x 4 and an 8-column grid merges two differently coloured bands under one label (D-052). See storyforge/stage/blender/atlas.py.
# v11 (2026-09-28): added CharPlan.walk_piston - the Kenney `walk` clip is a kneeless pendulum; the character stomps
# in place when the feet are locked. It replaces the leg part with a piston gait (D-058, blender/piston_walk.py).
# v12 (2026-09-29): added CharPlan.object_rig - a loose-block rig (Cube Pets) built into an armature at import (D-060).
PLAN_VERSION = 12


@dataclass
class PathKey:
    t: float
    xy: tuple[float, float]
    facing_deg: float


@dataclass
class ClipRef:
    name: str
    start_s: float
    end_s: float
    blend_s: float
    speed: float
    # Number of clip cycles that MUST play within [start_s, end_s) - filled only by Task 4 (the "walk" clip, derived from
    # the distance walked / CastSpec.stride_m); None = keep the old behaviour (apply_clips derives it from total/src_len).
    cycles: float | None = None


@dataclass
class MouthKey:
    start_s: float
    end_s: float
    viseme: str


@dataclass
class CharPlan:
    char: str
    archetype: str
    mesh: str
    height_m: float
    materials: dict[str, str]
    accessories: list[tuple[str, str]]
    clip_actions: dict[str, str]  # our clip name -> action name in the mesh file
    bones: dict[str, str]  # our bone name -> real bone name in the mesh file (see CastSpec.bones)
    path: list[PathKey]
    clips: list[ClipRef]
    mouth: list[MouthKey] = field(default_factory=list)
    # The four fields below (v5) differ from None/empty only when the archetype is a `builtin:` mesh (see CastSpec) -
    # for a real CC0 mesh figure/actions/stride_m/mouth_slot are None and prop_meshes is empty (Task 6 fills it).
    figure: dict | None = None  # figure.build_figure(height_m); build_scene.py reads this instead of a glTF
    actions: dict | None = None  # figure.build_actions(height_m, fps)
    stride_m: float | None = None  # distance covered by one walk clip cycle, metres
    mouth_slot: str | None = None  # name of the bone the mouth block attaches to
    prop_meshes: list[dict] = field(default_factory=list)  # geometry of bone-attached props (Task 6)
    # v6: logical name -> {parent, at} for the bones to generate, placed at a point measured from skin weights (a raw rig missing
    # hands/feet). Empty = the rig is already fine-grained enough. See blender/rig_refine.py.
    refine_bones: dict[str, dict[str, str]] = field(default_factory=dict)
    # v7: split material slots by texture atlas COLUMN (a single-material mesh). None/empty = match by the original
    # material name as before. See blender/atlas.py.
    atlas_grid: int | list[int] | None = None
    atlas_columns: dict[int, str] = field(default_factory=dict)
    # v8: talk gestures mapped to REAL bone names; empty = the mesh has its own talk actions. Each element is
    # {real bone name: (rx, ry, rz) degrees}. See blender/build_scene.build_talk_actions.
    gestures: list[dict] = field(default_factory=list)
    # v9: pre-drawn mouth of a glTF mesh - {mesh, grid, cell, shapes}; None = none. See CastSpec.mouth_decal.
    mouth_decal: dict | None = None
    # v10: "column,row" -> slot, used when atlas_grid is [columns, rows]. See CastSpec.atlas_cells.
    atlas_cells: dict[str, str] = field(default_factory=dict)
    # v11: {amplitude, lift} as a ratio of height - a piston gait replacing the legs of the walk clip; None = keep the clip.
    walk_piston: dict | None = None
    # v12: {root, feet} - a loose-block rig without an armature; None = the mesh has an armature. See blender/object_rig.py.
    object_rig: dict | None = None


@dataclass
class CameraKey:
    t: float
    loc: tuple[float, float, float]
    rot_rad: tuple[float, float, float]


@dataclass
class ScenePlan3D:
    plan_version: int
    story_id: str
    lang: str
    fmt: str
    scene_idx: int
    fps: int
    duration_s: float
    output: tuple[int, int]
    camera_move: str
    focal_mm: float
    # The three fields below come straight from `StageConfig` (config/stage.yaml) - previously build_scene.py
    # read `PLAN.get("engine", ...)` itself although the plan carried no such keys, so the config was always ignored and
    # Blender always fell back to the defaults hard-coded in the script. Wrapping them in the plan lets the Blender script read only
    # JSON, following the principle "every decision lives in the JSON" (see the file's first docstring).
    engine: str
    samples: int
    outline_m: float
    # `sensor_mm` has the same reason as engine/samples/outline_m above: build_scene.py used to hard-code
    # SENSOR_MM = 36.0 matched by hand with config/stage.yaml, and nothing would raise an alarm if someone changed
    # `sensor_mm` in the config and forgot the other constant - the Blender camera's focal length would deviate from the floor
    # geometry geometry.solve_camera solved, every frame would zoom wrongly and characters would drift out of position,
    # with no error appearing (see fix 4 of the task 8 report).
    sensor_mm: float
    # `device` (v4): "CPU" | "GPU", from StageConfig - build_scene.py used to hard-code CPU, so
    # changing the device in the config had no effect on a real machine with a GPU.
    device: str
    # `release_width` (v4): the RELEASE width (style.render.output[0]), unlike `output[0]` above (that is the
    # CANVAS width = release x canvas_scale, see build_scene_plan). measure_stage.py cannot import
    # storyforge so it cannot recompute canvas_scale itself - this RELEASE number must travel with the plan to convert
    # metres to pixels in the unit spec §6.4 means (the "pixel conversion" fix).
    release_width: int
    camera: list[CameraKey]
    backdrop: list[dict]
    cast: list[CharPlan]
    provenance: dict

    def to_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def from_json(path: Path) -> ScenePlan3D:
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("plan_version") != PLAN_VERSION:
            raise ValueError(f"unknown plan_version {d.get('plan_version')!r}, this code reads {PLAN_VERSION}")
        return ScenePlan3D(
            plan_version=d["plan_version"], story_id=d["story_id"], lang=d["lang"], fmt=d["fmt"],
            scene_idx=d["scene_idx"], fps=d["fps"], duration_s=d["duration_s"],
            output=tuple(d["output"]), camera_move=d["camera_move"], focal_mm=d["focal_mm"],
            engine=d["engine"], samples=d["samples"], outline_m=d["outline_m"],
            sensor_mm=d["sensor_mm"], device=d["device"], release_width=d["release_width"],
            camera=[CameraKey(k["t"], tuple(k["loc"]), tuple(k["rot_rad"])) for k in d["camera"]],
            backdrop=list(d["backdrop"]),
            cast=[
                CharPlan(
                    char=c["char"], archetype=c["archetype"], mesh=c["mesh"], height_m=c["height_m"],
                    materials=dict(c["materials"]),
                    accessories=[(a[0], a[1]) for a in c["accessories"]],
                    clip_actions=dict(c["clip_actions"]),
                    bones=dict(c["bones"]),
                    path=[PathKey(k["t"], tuple(k["xy"]), k["facing_deg"]) for k in c["path"]],
                    clips=[ClipRef(**k) for k in c["clips"]],
                    mouth=[MouthKey(**k) for k in c["mouth"]],
                    figure=c["figure"], actions=c["actions"], stride_m=c["stride_m"],
                    mouth_slot=c["mouth_slot"], prop_meshes=list(c["prop_meshes"]),
                    refine_bones=dict(c.get("refine_bones") or {}),
                    atlas_grid=c.get("atlas_grid"),
                    # JSON turns int keys into strings - convert them back, otherwise `atlas.assign_slots` looks up
                    # `column_slots[5]` in a dict with the key "5" and matches no column.
                    atlas_columns={int(k): v for k, v in (c.get("atlas_columns") or {}).items()},
                    gestures=[dict(g) for g in (c.get("gestures") or [])],
                    mouth_decal=c.get("mouth_decal"),
                    atlas_cells=dict(c.get("atlas_cells") or {}),
                    walk_piston=c.get("walk_piston"),
                    object_rig=c.get("object_rig"),
                )
                for c in d["cast"]
            ],
            provenance=dict(d["provenance"]),
        )


# The minimum HOLD of a gesture, seconds - the time the arm pose stays still, NOT counting the two blend segments.
# 0.5 s = about 12 frames at 25 fps, enough for the eye to read a pose at the pace of children's storytelling.
MIN_GESTURE_HOLD_S = 0.5


def min_gesture_s(blend_s: float) -> float:
    """A speaking window shorter than this (AFTER clamping to [0, vlen]) is not worth inserting a gesture into.

    Derived from `blend_s` rather than a hand-typed constant: a gesture needs to blend IN, HOLD, then blend OUT, so
    the right threshold is `2*blend_s + MIN_GESTURE_HOLD_S`. Shorter than that, the gesture cannot rise and fall
    in time and inserting it only produces jerkiness - in the same spirit as `LISTEN_EASE_S` in motion.py.

    This used to be a fixed `MIN_GESTURE_S = 1.5`, and that number was TOO LARGE for real text. Measured
    on `examples/stage3d-placeholder.json` (grouping mouth cues into sentences by silences > 0.3 s): 8 sentences,
    0.75-1.92 s long, MEDIAN 1.20 s. A 1.5 threshold sits ABOVE the median so it dropped 5/8 sentences - and dropped two
    of the three characters entirely: only `soi` in the whole set had gestures, and `soi` was being cropped out of the frame. The result
    was that no visible character ever changed its arm pose, exactly the complaint "arms in one pose"
    that gave rise to this whole 3D rewrite. With the real plan's `blend_s` = 0.1, the new threshold is 0.7 s and
    covers all 8 sentences; with `blend_s` = 0.3 it is 1.1 s.
    """
    return 2.0 * blend_s + MIN_GESTURE_HOLD_S

# Pose in the script -> base clip. A pose not listed here uses "idle": a character always has a base clip
# and never stands in the mesh's default T-pose.
POSE_CLIP: dict[str, str] = {
    "standing": "idle", "walking": "idle", "leaning": "idle",
    "sitting": "sitting", "lying": "sitting", "pointing": "point", "surprised": "surprised",
    # "flying" is valid only for body=bird (vocab.POSES_BY_BODY) but NO standard clip library
    # (config/cast/*.yaml) has a dedicated wing-flap clip - the current CC0 set suffices for humanoids and has not been surveyed
    # for birds (spec §4.1: "wolf"/"bird" are still on the starter list, source not settled). Temporarily points to "idle"
    # (standing still, no flapping) so a bird still gets a valid base clip instead of a T-pose - Phase 2 DEBT: add a real "fly" clip
    # to config/cast/bird.yaml and then change this key.
    "flying": "idle",
}


def clip_track(
    char: str, pose: str, talk: list[TalkWindow], walk_end_s: float, vlen: float,
    blend_s: float, gestures: tuple[str, ...],
) -> list[ClipRef]:
    """A sequence of consecutive clips covering [0, vlen] fully, with no gap and no overlap - a character falls into the mesh's
    default T-pose in any gap, so this invariant is the most important one.

    The base is `walk` from 0 to `walk_end_s` (if it walks) and then the clip of `pose` (looked up in `POSE_CLIP`, `idle`
    if absent) until the end of the scene. Every speaking window longer than `min_gesture_s(blend_s)` (after clamping to
    [0, vlen] - the window is computed from the real timeline so it can spill outside) lays a gesture clip over the base;
    which gesture is suggested by `gesture_index`, then forced to differ from the previous gesture of the same character (see the comment
    in the loop below) so two consecutive lines never repeat the same gesture.

    An empty `gestures` inserts no gesture at all (nothing to choose from) - the base track still covers the scene fully
    just as when every speaking window is too short, instead of dividing by 0 in `gesture_index`.

    Cut by TIME MARKS across the whole scene (not by cutting the `walk`/`pose` base segments separately and then joining),
    and merge adjacent segments: BASE segments merge by NAME (a gesture spanning exactly the walk/stand boundary
    still yields a SINGLE ClipRef, not two same-named clips restarted midway);
    GESTURE segments merge only with themselves (split in two by the walk/stand boundary), never with another
    gesture even of the same name - two consecutive lines yielding the same gesture name (rare, but gestures may be
    fewer than the possible gestures) must still be two ClipRefs so the second gesture plays again from the start.
    """
    base = POSE_CLIP.get(pose, "idle")
    walk_end = min(walk_end_s, vlen) if walk_end_s > 0.0 else 0.0

    # Normalise the gesture windows: clamp to [0, vlen] THEN filter by `min_gesture_s` (the raw length may
    # reach the threshold but after clamping only a few tenths of a second remain at the scene edge), sort by start
    # time, and trim any window overlapping the previous one (should not happen since one person does not speak
    # two lines at once, but it must not break the no-overlap invariant if it does).
    cuts: list[tuple[float, float, str]] = []
    last_gidx: int | None = None  # gesture index (in `gestures`) of the previous speaking window
    if gestures:
        for w in sorted(talk, key=lambda w: w.start):
            s, e = max(0.0, w.start), min(vlen, w.end)
            if cuts and s < cuts[-1][1]:
                s = cuts[-1][1]
            if e - s < min_gesture_s(blend_s):
                continue
            gidx = gesture_index(char, w.line_idx, len(gestures))
            # gesture_index is crc32(char:line_idx) % n - a pure hash that does NOT guarantee two consecutive
            # lines get different indices (measured for real: "little-red" lines 0 and 1 both gave 0 with n=3). A gesture
            # repeated on two adjacent sentences is exactly the "arms in one pose" bug this rewrite
            # must prevent, so if the index equals that of the previous gesture OF THE SAME CHARACTER in the
            # same scene, shift to the next index cyclically - still deterministic (depends only on the previous
            # index), still following the hash distribution, only breaking the adjacent duplicate pair.
            if last_gidx is not None and gidx == last_gidx:
                gidx = (gidx + 1) % len(gestures)
            last_gidx = gidx
            cuts.append((s, e, gestures[gidx]))

    # Segment boundaries across the scene: both ends of the scene, the walk/stand boundary, and both ends of each gesture.
    bounds = {0.0, vlen}
    if walk_end > 0.0:
        bounds.add(walk_end)
    for s, e, _ in cuts:
        bounds.add(s)
        bounds.add(e)
    points = sorted(b for b in bounds if 0.0 <= b <= vlen)

    def seg_at(mid: float) -> tuple[str, tuple]:
        """(clip name, merge key) at time mid. The merge key tells apart "one gesture split in two by the
        walk/stand boundary" (to be merged back) from "two different gestures that happen to share a name" (not to be
        merged): a gesture segment merges by the ORIGINAL speaking window (index in `cuts`), a base segment merges by name."""
        for idx, (s, e, name) in enumerate(cuts):
            if s <= mid < e:
                return name, ("gesture", idx)
        name = "walk" if mid < walk_end else base
        return name, ("bg", name)

    merged: list[list] = []  # [start, end, name, merge key], edited in place when merging
    for p0, p1 in pairwise(points):
        if p1 <= p0:
            continue
        name, key = seg_at((p0 + p1) / 2)
        if merged and merged[-1][3] == key and merged[-1][1] == p0:
            merged[-1][1] = p1
        else:
            merged.append([p0, p1, name, key])

    return [ClipRef(name, round(s, 4), round(e, 4), blend_s, 1.0) for s, e, name, _ in merged]


def walk_cycles(distance_m: float, stride_m: float | None) -> float | None:
    """The number of `walk` clip cycles to play to cover `distance_m` without the feet sliding.

    This is the ONLY constraint tying the root speed to the foot rhythm. Without it, the root slides sideways at the fixed
    `WALK_SPEED_MPS` while the clip plays at its own tempo, and the feet slide on the floor -
    exactly what the `foot_slide_px < 2` criterion (spec §6.4) was created to catch.

    Returns `None` when it cannot be computed (the mesh has no measured stride, or the character stands still): Blender then
    keeps the old behaviour instead of being forced to take an invented number.
    """
    if not stride_m or stride_m <= 0 or distance_m <= 0:
        return None
    return distance_m / stride_m


def path_x_at(path: list[PathKey], t: float) -> float:
    """The X coordinate (metres) on the path at time `t`, LINEARLY interpolated between the two surrounding `PathKey`s.

    `build_scene.py::key_path` forces Blender's interpolation to LINEAR (not Bezier), so the root position is a PIECEWISE
    linear function of t between the `path` keys - this function computes exactly that value in plain Python,
    without running Blender. Used to split a `walk` track that `clip_track` cut into several segments (a gesture
    inserted in the middle) into the distance each segment really covers, instead of assigning the whole
    journey's distance to every segment (see walk_cycles above, and the bug in build_scene_plan before the fix).

    A `t` outside `[path[0].t, path[-1].t]` is clamped to the ends (standing still outside the defined path -
    path always covers `[0, vlen]` by the invariant of char_path/clip_track).
    """
    if len(path) == 1 or t <= path[0].t:
        return path[0].xy[0]
    if t >= path[-1].t:
        return path[-1].xy[0]
    for a, b in pairwise(path):
        if a.t <= t <= b.t:
            if b.t == a.t:
                return a.xy[0]
            frac = (t - a.t) / (b.t - a.t)
            return a.xy[0] + frac * (b.xy[0] - a.xy[0])
    return path[-1].xy[0]  # unreachable if path is valid (t is clamped above) - kept for the type checker


# ---------------------------------------------------------------- paths on the floor

# Step back this many extra metres beyond the frame edge so a character starts/ends COMPLETELY hidden, even the widest
# part (outstretched arms, props). In 2D this had to be computed from off_canvas_frac + half_w +
# pan_margin (D-042); in 3D it is just a real distance on the floor.
OFF_STAGE_M = 0.6

ENTER: dict[str, int] = {"enter_left": -1, "walk_in_left": -1, "enter_right": 1, "walk_in_right": 1}
EXIT: dict[str, int] = {"exit_left": -1, "walk_out_left": -1, "exit_right": 1, "walk_out_right": 1}

# "In place" motions: no translation on the floor, just shake/lean/bounce variants of idle (see
# the 2D path in motion.py - shake/hop/lean only add a small dx/dy to the drawn strokes and leave the origin alone). Phase 1
# of 3D does not build these in-place wobbles yet (the "idle" clip stands in, see POSE_CLIP), but STANDING STILL is
# the right behaviour, not an "unimplemented" motion to be blocked - unlike `walk_to_*`/`fly_*` below,
# which demand real TRANSLATION that char_path (Phase 1) cannot build.
STATIONARY_MOTIONS = frozenset({"idle", "bob", "lean", "shake", "hop"})

# Canonical facing convention: 90 deg = facing +X (exactly "walking to the right"), 270 deg = facing
# -X ("walking to the left"). ONE table is shared by an explicit `ch.facing` and by the
# direction derived from motion, so the two sources never drift apart in convention.
FACING_DEG: dict[str, float] = {"left": 270.0, "right": 90.0}

# Time to turn the face towards the camera (0 deg) after the walk ends, seconds. `facing_deg` used to stay at
# 90/270 deg (side-on to the camera) from the end of the walk to the end of the scene - the mouth plane (mouth.py) was side-on to the
# camera so past 90 deg the backfacing branch of `ink_material` made it transparent: any character
# that had walked in a scene rendered MUTE for the rest of that scene, not only while "walking and talking"
# as the old limitation said. 0.4 s is a quick turn without jerking - the same order as `WALK_RAMP_S`
# (the ramp up/down of speed while walking).
FACE_CAMERA_RAMP_S = 0.4


# The `left`/`right` columns in `config/stage.yaml` are declared in METRES, and the metres are understood at this REFERENCE
# DEPTH. The frame widens with depth, so a fixed offset in metres yields a different SCREEN position at each
# depth - `pos: left` at `far` sits near the middle of the frame, while at `near` it falls WELL outside. Measured on 2026-09-25 on the
# Step 0-bis render pass itself: the half-width of the release frame is +-1.200 m at
# `near` (3.20 m), +-1.725 m at `mid` (4.60 m), +-2.550 m at `far` (6.80 m) - `soi` standing at column +1.30 m
# with `depth: near` was cut off by 0.30 m, plainly visible in the frame (only a strip of the character left at the right edge).
# Multiplying by `Y / reference depth` keeps the on-screen PROPORTION the same at every depth (1.30/1.725 = 0.754
# at all three), so `pos` finally means a position in the frame and not a number of metres.
COLUMN_REF_DEPTH = "mid"


# Safety margin between the character's farthest reach and the frame edge (metres, at the character's depth) - D-057.
FRAME_MARGIN_M = 0.05


def x_within_frame(
    x: float, cam: StageCamera, Y: float, half_width_m: float | None, visible_ratio: float = 1.0
) -> float:
    """Clamp X so the WHOLE body stays in the frame: |x| <= VISIBLE edge at depth Y - half-width - margin (D-057).

    `visible_ratio`: the share of the CANVAS half-width still visible on the video. The Blender camera frames the canvas
    (= release frame x `canvas_scale`), then `compose` crops to the release frame and the scene's dynamic camera
    (`push_in`/`pull_out`) zooms in further up to `zoom_max` - so what is visible is 1/(canvas_scale x zoom). Clamping
    to the canvas edge is not enough: that is exactly why `little-red` was cropped although `_edge_x` said it was inside the frame.

    `columns` (+-0.90 at `mid`, D-048) were calibrated for a mannequin with a half-width of 0.34 m. The Kenney
    chibi mesh is nearly twice as wide (0.64-0.74 m, arms stretched sideways), so at the `left` column it was cut by the frame edge - measured
    on the tier B render pass: `little-red` lost nearly half her face in scene 3. A `half_width_m` of None (archetype not yet measured)
    is not clamped - keeping the calibrated behaviour. The frame edge is solved from `_edge_x` (without adding OFF_STAGE_M).
    A frame narrower than the character puts it in the middle (0) instead of pushing it out.
    """
    if half_width_m is None:
        return x
    edge = abs(_edge_x(cam, Y, +1) - OFF_STAGE_M) * visible_ratio
    lim = max(0.0, edge - half_width_m - FRAME_MARGIN_M)
    return max(-lim, min(lim, x))


# D-066. The feet at depth `mid` must lie within this band of the floor region (0 = far edge, 1 = near edge). Outside the band,
# adjust the camera height JUST ENOUGH to reach the nearest edge of the band - do not force every scene to one ratio (the tier C
# indoor scene was already right at 46 %, changing it would break it). Below 0.30 is "floating at the far edge" (tier C scene 1: 13 %); above 0.80 the feet hug the bottom
# of the frame, covered by the subtitles.
FEET_WITHIN_GROUND = (0.30, 0.80)
# Camera height kept around eye level: higher than 2.8 m is a steep look-down, showing the top of the head more than the face (tried
# 3.69 m on tier C scene 1); lower than 1.2 m looks up from below.
NICE_CAMERA_HEIGHT = (1.2, 2.8)


def camera_height_for_ground(cam: StageCamera, ground, depth_m: float, canvas_h: int, scene_idx: int) -> float:
    """Camera height so the feet at `depth_m` fall within `FEET_WITHIN_GROUND` of the floor region - minimal intervention."""
    ymin, ymax = ground.floor_span(0.5)
    span = max(1e-6, ymax - ymin)
    y_now = project(cam, 0.0, depth_m)[1] / canvas_h
    frac = (y_now - ymin) / span
    lo, hi = FEET_WITHIN_GROUND
    if lo <= frac <= hi:
        return cam.height_m
    target = lo if frac < lo else hi
    h, _ = camera_height_for_foot(cam, depth_m, (ymin + target * span) * canvas_h)
    h_clamped = min(max(h, NICE_CAMERA_HEIGHT[0]), NICE_CAMERA_HEIGHT[1])
    if h_clamped != h:
        log.warning("scene %d: feet at %.0f%% of the floor region, camera %.2f m needed - clamped to %.2f m (viewing angle)", scene_idx, frac * 100, h, h_clamped)
    else:
        log.info("scene %d: feet at %.0f%% of the floor region -> camera %.2f m (D-066)", scene_idx, frac * 100, h_clamped)
    return h_clamped


def column_x(cfg: StageConfig, pos: str, Y: float) -> float:
    """X (metres) of column `pos` at depth `Y`, scaled with depth - see `COLUMN_REF_DEPTH`."""
    return cfg.columns[pos] * (Y / cfg.depth_m[COLUMN_REF_DEPTH])


def _edge_x(cam: StageCamera, Y: float, side: int) -> float:
    """X (metres) of the left (side=-1) or right (side=+1) frame edge at DEPTH Y, stepped back by a further OFF_STAGE_M.

    Solved straight from `project_point` (Z = 0): `project(cam, X, Y).x = cx + X / fwd * focal_px`, with
    `fwd = Y*cos(pitch) + height_m*sin(pitch)`. The left edge is x_px = 0, the right edge is x_px = width = 2*cx
    (since cx = width / 2). Solving X at each edge:
        left:  0     = cx + X / fwd * focal_px  ->  X = -cx * fwd / focal_px
        right: 2*cx  = cx + X / fwd * focal_px  ->  X = +cx * fwd / focal_px
    Both combine into `X = side * cx * fwd / focal_px` (side = -1 left, +1 right) - no pixel sampling,
    no `unproject` needed. (The old draft in the task brief took the X/Y ratio by unprojecting an arbitrary
    image point on the edge and treating that ratio as right for every Y - wrong, because that ratio depends on the image ROW
    chosen, not just on the COLUMN; the formula above is solved straight from `project` so it does not have that error.)
    """
    fwd = Y * math.cos(cam.pitch_rad) + cam.height_m * math.sin(cam.pitch_rad)
    edge = side * cam.cx * fwd / cam.focal_px
    return edge + side * OFF_STAGE_M


# The phase of the `walk` cycle at which an ENTERING walk segment should end, in terms of the four keys of `figure._walk_keys`
# (key 0 heel strike, 1 mid-stance, 2 toe-off, 3 mid-swing). 0.25 = KEY 1, where `thigh_r`, `shin_r`
# and `foot_r` are all 0 - i.e. the right leg is already in EXACTLY the rest pose of `idle`, while the left leg is bending the knee
# and lifting. Ending there means that when blending `walk` -> `idle` the stance foot does NOT have to shift at all; only the
# lifted foot comes down, and since it is up in the air `measure_stage` does not count it as the stance foot.
#
# Before this fix the walk ended at an arbitrary phase (little-red: 1.4349 cycles) so the final pose sat mid-
# stride, and the blend to `idle` (both feet together) DRAGGED the foot still touching the ground: the root was measured as fully stopped
# at t = 1.64 s but `foot_r` kept drifting on the floor (z = 0) until t = 2.04 s, travelling 0.21 m - times 225 px/m that is
# 47 px, exactly the `foot_slide_px` that was measured.
WALK_END_PHASE = 0.25


def _snap_walk_distance(d: float, stride_m: float) -> float:
    """The walking distance WIDENED to the nearest multiple of `stride_m` that ends exactly at `WALK_END_PHASE`.

    Only WIDENED, never shortened: the start point sits outside the frame by exactly `OFF_STAGE_M` (0.6 m) while one adjustment
    step can reach nearly a full stride (~0.99 m), so shortening could pull the character into the frame on the very
    first frame. Widening only costs a little extra walking time and the character starts farther away - harmless.
    """
    return stride_m * (math.ceil(d / stride_m - WALK_END_PHASE) + WALK_END_PHASE)


def char_path(
    motion_name: str | None, pos: str, depth: str, vlen: float, cam: StageCamera,
    cfg: StageConfig, speed_mps: float, ramp_s: float, facing: str | None = None,
    stride_m: float | None = None, half_width_m: float | None = None, visible_ratio: float = 1.0,
) -> tuple[list[PathKey], float]:
    """The path on the floor (metres) + the time the walk ends (0.0 if standing still).

    Rest position: X = cfg.columns[pos], Y = cfg.depth_m[depth]. `enter_*`/`walk_in_*` start outside the
    frame (the frame edge at depth Y, stepped back by a further OFF_STAGE_M) and walk to the rest position; `exit_*`/`walk_out_*`
    do the reverse. `None` or one of `STATIONARY_MOTIONS` -> stand still at the rest position, face
    `facing` (by default towards the camera, 0 deg) if given, otherwise the walking direction.

    Every OTHER value (e.g. `walk_to_center`, `fly_in_left`) is a REAL motion in `vocab.MOTIONS`
    but Phase 1 has not built a path for it - these values used to fall silently into the standing
    branch identical to `None`, so a scene declaring `pose: walking, motion: walk_to_center` rendered a
    character that did not move at all with no alarm (the old 2D rig bug all over again: the character slid
    sideways without stepping - here even worse, the BODY did not move either). The `ValueError` names the motion
    outright so nobody mistakes it for a bug: the script must be fixed (change the motion) or wait for Phase 2.
    """
    Y = cfg.depth_m[depth]
    x_rest = x_within_frame(column_x(cfg, pos, Y), cam, Y, half_width_m, visible_ratio)
    if motion_name in ENTER:
        side = ENTER[motion_name]
        x0, x1 = _edge_x(cam, Y, side), x_rest
    elif motion_name in EXIT:
        side = EXIT[motion_name]
        x0, x1 = x_rest, _edge_x(cam, Y, side)
    elif motion_name is None or motion_name in STATIONARY_MOTIONS:
        facing_deg = FACING_DEG.get(facing, 0.0)
        return ([PathKey(0.0, (x_rest, Y), facing_deg)], 0.0)
    else:
        raise ValueError(
            f"{motion_name!r}: not implemented in Phase 1 of the 3D path - char_path currently only builds "
            f"enter/exit/walk_in/walk_out and the in-place motions {sorted(STATIONARY_MOTIONS)}"
        )

    d = abs(x1 - x0)
    # Align the ENTERING distance so the `walk` cycle stops at the mid-stance key (see `WALK_END_PHASE`). Applied only to
    # `enter_*`/`walk_in_*`: `exit_*` ends OUTSIDE the frame so nobody sees its final pose,
    # and widening the distance there only costs scene time. If the widened distance does not fit the duration, keep
    # the old distance - better a slightly sliding transition than a `ValueError` blocking the whole scene over an
    # alignment whose only purpose is to make the stopping point prettier.
    if stride_m and stride_m > 0.0 and motion_name in ENTER:
        d_scene = _snap_walk_distance(d, stride_m)
        if segment_time(d_scene, speed_mps, ramp_s)[0] <= vlen:
            x0 = x1 - (1.0 if x1 > x0 else -1.0) * d_scene
            d = d_scene
    dur, _ = segment_time(d, speed_mps, ramp_s)
    if dur > vlen:
        raise ValueError(
            f"{motion_name!r}: walking {d:.2f} m at {speed_mps} m/s needs {dur:.2f} s but the scene "
            f"is only {vlen:.2f} s long - it does not fit; shorten the walk or lengthen the scene"
        )
    # Walking ALWAYS faces the walking direction - an explicit `facing` (if any) applies only while STANDING STILL
    # in the branch above; overwriting the variable name here is DELIBERATE (the `facing` parameter has no role from this point on).
    facing_deg = 90.0 if x1 > x0 else 270.0
    path = [PathKey(0.0, (x0, Y), facing_deg), PathKey(round(dur, 4), (x1, Y), facing_deg)]
    if dur < vlen:
        # Time remains after the walk ends: turn the face towards the camera (0 deg) over FACE_CAMERA_RAMP_S seconds instead of
        # keeping the walking facing_deg (90/270 deg, side-on to the camera) to the end of the scene - see
        # FACE_CAMERA_RAMP_S for why. The `dur` key above MUST keep the walking facing (linear interpolation
        # between two `path` keys, see `build_scene.key_path`/`path_x_at`, so the start of the ramp segment must
        # begin exactly from that value, with no jump); the ramp key ending at `min(dur + RAMP_S, vlen)` (clamped
        # into the scene, not spilling out) is the one that switches to 0 deg.
        ramp_end = min(dur + FACE_CAMERA_RAMP_S, vlen)
        if ramp_end > dur:
            path.append(PathKey(round(ramp_end, 4), (x1, Y), 0.0))
        if ramp_end < vlen:
            path.append(PathKey(round(vlen, 4), (x1, Y), 0.0))
    return (path, round(dur, 4))


# ---------------------------------------------------------------- build_scene_plan

# Walking speed and the ramp up/down. In 2D these two numbers lived in rig.yaml as ratios of height; in 3D
# they are real metres/second, so they do not depend on whether the character is tall or short.
WALK_SPEED_MPS = 1.1
WALK_RAMP_S = 0.3
# Spec §6.4 demands ">= 4 distinct gesture clips" - 3 clips (talk_a/b/c) are not enough. The clip names are still ASSUMPTIONS
# not verified on a real CC0 mesh (like all of config/cast/*.yaml, see child_girl.yaml); only the COUNT has been raised
# to what the spec requires; compare with the ACTIONS printed in Step 1 of the GPU checklist before trusting them.
GESTURE_CLIPS = ("talk_a", "talk_b", "talk_c", "talk_d")
BLEND_S = 0.3


def build_scene_plan(
    k, scene, span, video_len_s, timeline, clips, mouth_cues, script, ground, cfg, style, acfg, lang, provenance,
) -> ScenePlan3D:
    """A complete `ScenePlan3D` for the scene `scene`. Phase 1: a still camera, a single-panel backdrop.

    `video_len_s`: the length PADDED for the crossfade for this scene - `assemble.plan_scenes(...)[k].video_len_s`,
    not the bare `span.duration_s`. `compose.build_scene_job` receives that PADDED plan for both paths
    (2D and 3D - see `pipeline.py`), so the Blender frame sequence must be exactly as long as it; otherwise the last
    frame repeats (`eof_action=repeat` in compose.py) right in the crossfade window and the character freezes at
    every scene transition (task 10, "Fix 1"). This plan's `duration_s` therefore MUST match
    `video_len_s`, not `span.duration_s`.

    `k` is used to compute the video start relative to the scene on the audio axis, EXACTLY the convention of
    `motion.scene_specs` in the 2D path: middle/last scenes are padded by half of `xfade_s` at the START (compensating the crossfade with the
    previous scene) - the first scene (k=0) has no previous scene so no start padding. With a wrong mark the gestures/
    mouth shapes go out of phase with the voice even though the total length is right.

    Time marks: every `t` in the plan is measured from the VIDEO START of the scene (which may be earlier than the scene start on the
    audio axis, see above) - the Blender script builds each scene separately so it knows nothing about the other scenes.
    """
    # Render at the CANVAS size, not the frame size: Phase 1 still lets `compose.py` do the camera
    # (pan/zoom) on a canvas wider than the frame, just like the 2D path. The 3D camera therefore must frame exactly the canvas.
    from storyforge.animate import layout as layout2d

    output = tuple(style.render.output)
    canvas = layout2d.canvas_size(output, acfg.canvas_scale)
    fps = style.render.fps
    vlen = video_len_s
    xfade = style.ken_burns.xfade_s if len(timeline.scenes) > 1 else 0.0
    video_start = span.start_s - (xfade / 2 if k > 0 else 0.0)
    cam = solve_camera(ground, canvas, cfg)
    # The character's feet at depth `mid` must fall INSIDE the floor region the artist painted, not at the far edge (D-066) - adjust the
    # camera height minimally; the character size and the horizon stay unchanged.
    cam = replace(cam, height_m=camera_height_for_ground(cam, ground, cfg.depth_m["mid"], canvas[1], scene.idx))
    loc, rot = camera_pose(cam)
    # The part of the canvas still VISIBLE on the video: compose crops to the release frame, the dynamic camera zooms in further (D-057).
    zoom = style.ken_burns.zoom_max if scene.camera not in (None, "hold") else 1.0
    visible_ratio = 1.0 / (acfg.canvas_scale * zoom)

    talk_by_char: dict[str, list[TalkWindow]] = {}
    for cue, clip in zip(timeline.cues, clips):
        if cue.scene_idx != scene.idx or cue.speaker == vocab.NARRATOR:
            continue
        talk_by_char.setdefault(cue.speaker, []).append(
            TalkWindow(cue.start_s - video_start, cue.end_s - video_start, clip.line_idx)
        )

    # The story palette: style.gems(<style_key>).palette(<palette_key>) - there is no other helper.
    palette = style.gems(script.style_key).palette(script.palette_key)

    cast_plans: list[CharPlan] = []
    for ch in scene.chars:
        cdef = script.characters[ch.id]
        if cdef.archetype is None:
            # Without this check resolve_cast -> load_archetype(None) blows up with an obscure ConfigError
            # ("archetype None: there is no config/cast/None.yaml") - it does not say outright that the script
            # lacks an `archetype`, and does not name the character (task 10, "Three things to do").
            raise ValueError(
                f"scene {scene.idx}, character {ch.id!r}: missing `archetype` - declare "
                f"characters.{ch.id}.archetype (one of vocab.ARCHETYPES) to use the 3D path (--stage3d)"
            )
        spec = resolve_cast(ch.id, cdef.archetype, dict(cdef.palette), list(cdef.accessories), palette)
        try:
            if ch.x is not None:
                # `x` overrides the `pos` column with a normalised coordinate (character centre / canvas width, see
                # SceneChar) - char_path (Phase 1) only knows how to read `pos` through `cfg.columns`, so `ch.x` used to be
                # SILENTLY ignored: a script that deliberately offsets a character from its column (to avoid occlusion, to stand
                # near the edge) rendered at the default column with no alarm. Block it explicitly instead of
                # silently using the wrong position.
                raise ValueError(
                    f"x={ch.x!r}: overriding the position with a normalised coordinate is not implemented in Phase 1 of "
                    f"the 3D path (char_path only reads `pos` through cfg.columns) - drop the `x` field or use `pos`"
                )
            path, walk_end = char_path(
                ch.motion, ch.pos, ch.depth, vlen, cam, cfg, WALK_SPEED_MPS, WALK_RAMP_S, ch.facing,
                stride_m=spec.stride_m, half_width_m=spec.half_width_m, visible_ratio=visible_ratio,
            )
        except ValueError as e:
            # char_path only knows the motion name, not which character or scene calls it - wrap the error
            # here with both, otherwise whoever hits it has to dig through the whole script to know where to fix.
            raise ValueError(f"scene {scene.idx}, character {ch.id!r}: {e}") from e
        track = clip_track(ch.id, ch.pose, talk_by_char.get(ch.id, []), walk_end, vlen, BLEND_S, GESTURE_CLIPS)
        # The distance really covered WITHIN THE TIME SPAN OF EACH SEGMENT (the X axis, see char_path - Phase
        # 1 only walks sideways) divided by the stride gives the number of "walk" clip cycles that segment must play - walk_cycles returns
        # None if standing still or the mesh has no measured stride, and that segment keeps the old behaviour (apply_clips
        # derives it from total/src_len). Only clips NAMED "walk" are forced; every other clip keeps cycles=None.
        #
        # It is MANDATORY to compute each segment separately, NOT to use the whole journey's distance (path[-1] - path[0]):
        # a valid clip_track may cut "walk" into TWO segments when a speaking window long enough in the middle of the
        # walk triggers a gesture laid over the middle (the gesture takes the middle span, the "walk" base splits on both sides). Assigning the whole
        # journey distance to EACH segment makes the cycle counts of the two segments add up to nearly double the right
        # count - the feet step at twice the root's travel speed, exactly the foot-sliding bug
        # walk_cycles was created to prevent. `path_x_at` interpolates linearly exactly the way Blender does
        # (key_path forces LINEAR) so the distance over [r.start_s, r.end_s] is exact, not approximate.
        track = [
            replace(r, cycles=walk_cycles(
                abs(path_x_at(path, r.end_s) - path_x_at(path, r.start_s)), spec.stride_m,
            )) if r.name == "walk" else r
            for r in track
        ]
        mouth = [
            MouthKey(round(m.start_s - video_start, 4), round(m.end_s - video_start, 4), m.viseme)
            for m in mouth_cues
            if m.scene_idx == scene.idx and m.char == ch.id
        ]
        cast_plans.append(CharPlan(
            char=spec.char, archetype=spec.archetype, mesh=spec.mesh, height_m=spec.height_m,
            materials=spec.materials, accessories=spec.accessories, clip_actions=spec.clip_actions,
            bones=spec.bones, path=path, clips=track, mouth=mouth,
            figure=spec.figure, actions=spec.actions, stride_m=spec.stride_m,
            mouth_slot=spec.mouth_slot, prop_meshes=spec.prop_meshes,
            refine_bones=spec.refine_bones,
            atlas_grid=spec.atlas_grid, atlas_columns=spec.atlas_columns,
            gestures=spec.gestures,
            mouth_decal=spec.mouth_decal,
            atlas_cells=spec.atlas_cells, walk_piston=spec.walk_piston, object_rig=spec.object_rig,
        ))

    return ScenePlan3D(
        plan_version=PLAN_VERSION, story_id=script.story_id, lang=lang, fmt=style.render.format,
        scene_idx=scene.idx, fps=fps, duration_s=round(vlen, 4), output=canvas,
        camera_move="hold", focal_mm=cfg.focal_mm,
        engine=cfg.engine, samples=cfg.samples, outline_m=cfg.outline_m, sensor_mm=cfg.sensor_mm,
        device=cfg.device, release_width=output[0],
        camera=[CameraKey(0.0, loc, rot)], backdrop=[], cast=cast_plans,
        provenance=dict(provenance),
    )

"""Sample bone positions per frame to JSON: the measurements for the three section 6.4 acceptance criteria.
RUNS INSIDE BLENDER, renders nothing.

    blender -b --factory-startup -P measure_stage.py -- <scene_plan.json> <assets_dir> <out_dir>

Reuses the build function of `build_scene.py` as it is (`build(render=False)`, Task 8) so that it measures
exactly what will be rendered, not a parallel build that could drift. Imports nothing from `storyforge` (see
the docstring of `build_scene.py`): Blender's interpreter does not have the project's sys.path.

Acceptance thresholds (checked in the pure Python layer, see `storyforge/stage/measure.py`, NOT here):
`foot_slide_px < 2.0` · `stride_ratio >= 0.35` · `wrist_std_ratio >= 0.04` (spec section 6.4).
"""

import json
import math
import sys
from pathlib import Path

import bpy

# Same reason as build_scene.py: a Windows console may not be in the UTF-8 codepage, and messages printed
# here may contain non-ASCII text, so force the encoding to keep a print() from crashing the whole
# measurement run.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))

# SAME argument shape as build_scene.py (<plan> <assets> <out_dir>): measure_stage.py does not read
# assets_dir itself (build_scene.py re-reads exactly these three arguments from sys.argv when it is imported
# below); the shape is kept so that `import build_scene` can reuse that very module without changing how
# it is called.
_argv = sys.argv[sys.argv.index("--") + 1:]
PLAN_PATH, OUT_JSON = Path(_argv[0]), Path(_argv[2]) / "measure.json"

# A ray nearly parallel to the floor (fwd ~ 0) makes the metre-to-pixel conversion run to infinity: the same
# idea as _EPS in geometry.py, redeclared here because that module cannot be imported.
_EPS = 1e-9


def _find_armature(root):
    """Walk the WHOLE subtree of `root` to find the ARMATURE object, not only its direct children.

    Task 8 creates `char_<id>` as an Empty (the motion root), separate from everything the glTF import
    brings in, so the root itself is never the armature. Depending on the structure of the CC0 mesh file, the
    glTF may nest the armature more than one level under the root (e.g. a wrapping node), so the whole tree
    must be walked instead of looking only at direct children as the first draft of the brief did: looking
    one level short would SILENTLY skip that character (`arm` ends up `None`, the loop `continue`s without
    saying why), exactly the wrong-output-instead-of-an-error kind of bug this measuring tool exists to
    prevent.
    """
    stack = list(root.children)
    while stack:
        obj = stack.pop()
        if obj.type == "ARMATURE":
            return obj
        stack.extend(obj.children)
    return None


def _camera_from_plan(plan):
    """(height_m, pitch_rad, focal_px) derived backwards from `camera[0]` in the plan.

    `geometry.camera_pose` (storyforge/stage/geometry.py, which cannot be imported here: this script runs
    inside Blender) sets the Blender camera with:
        loc = (0, 0, height_m)
        rot_rad = (pi/2 - pitch_rad, 0, 0)
    so the inverse is: height_m = loc[2], pitch_rad = pi/2 - rot_rad[0]. `solve_camera` (same file)
    computes focal_px = focal_mm / sensor_mm * WIDTH (the WIDTH, `output[0]`, see the sensor_fit comment at
    the top of build_scene.py).
    """
    ck = plan["camera"][0]
    height_m = ck["loc"][2]
    pitch_rad = math.pi / 2 - ck["rot_rad"][0]
    focal_px = plan["focal_mm"] / plan["sensor_mm"] * plan["output"][0]
    return height_m, pitch_rad, focal_px


def _px_per_m_at_depth(depth_y, height_m, pitch_rad, focal_px):
    """Pixels per metre at depth `depth_y` (metres) and height Z ~ 0 (the floor).

    Derived from `geometry.project_point` (Z = 0): `fwd = Y*cos(pitch) - (0 - height_m)*sin(pitch)
    = Y*cos(pitch) + height_m*sin(pitch)`; the pixels per metre at that depth is `focal_px / fwd` (the
    derivative of `project_point` with respect to X, which is the X multiplier in the projection formula).
    Z ~ 0 is used for both the foot (exact: the foot always touches the floor in stance) and the wrist
    (approximate: the wrist is a little above the floor, an error small next to the 2 px threshold under
    consideration). It does NOT invent a ratio such as "a character of height h fills half the frame" as the
    first draft of the brief did, because that has no geometric basis and gets one of the three acceptance
    criteria wrong.
    """
    fwd = depth_y * math.cos(pitch_rad) + height_m * math.sin(pitch_rad)
    if abs(fwd) < _EPS:
        fwd = math.copysign(_EPS, fwd or 1.0)
    return focal_px / fwd


def main():
    import build_scene  # must be imported AFTER the sys.path insert above
    import limb
    import stance
    import walk_path

    # build_scene.build(render=False) builds exactly what will be rendered, without the cost of rendering.
    # It returns the n_frames computed from the plan: use that value to measure exactly what will be
    # rendered, rather than recomputing it with an identical formula (that would be a parallel build that
    # could drift if the formula changes).
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    n_frames = build_scene.build(render=False)
    height_m, pitch_rad, focal_px = _camera_from_plan(plan)

    out = {}
    for cp in plan["cast"]:
        root = bpy.data.objects.get(f"char_{cp['char']}")
        if root is None:
            raise SystemExit(
                f"measure_stage: motion root object char_{cp['char']!r} not found: "
                f"did build_scene.build() build this character?"
            )
        arm = _find_armature(root)
        if arm is None:
            raise SystemExit(
                f"measure_stage: char_{cp['char']!r} has no armature anywhere in its subtree: "
                f"cannot measure, and not skipping silently"
            )

        bones = cp["bones"]
        for key in ("foot_r", "hand_r"):
            if key not in bones:
                raise SystemExit(
                    f"measure_stage: character {cp['char']!r} is missing bones.{key} in the plan: "
                    f"check config/cast/{cp['archetype']}.yaml"
                )
        bone_foot, bone_wrist = bones["foot_r"], bones["hand_r"]
        # `foot_l` tells which foot is bearing weight (the lower one): see rule 3 in `stance.contact_runs`.
        # If the archetype does not declare it, that rule is skipped instead of raising: it only tightens
        # the measurement, it is not mandatory.
        bone_foot_l = bones.get("foot_l")
        # Same for `hand_l`: measure BOTH wrists and take the one that moves more; see
        # `limb.max_variance` for why tracking only the right hand is a lottery measurement.
        bone_wrist_l = bones.get("hand_l")

        pb = arm.pose.bones
        if bone_foot not in pb:
            raise SystemExit(
                f"measure_stage: the armature of {cp['char']!r} has no bone {bone_foot!r} "
                f"(bones.foot_r); actual bones: {[b.name for b in pb]}"
            )
        if bone_wrist not in pb:
            raise SystemExit(
                f"measure_stage: the armature of {cp['char']!r} has no bone {bone_wrist!r} "
                f"(bones.hand_r); actual bones: {[b.name for b in pb]}"
            )

        feet: list[tuple[float, float, float]] = []
        wrists: list[tuple[float, float, float]] = []
        roots: list[tuple[float, float, float]] = []
        yaws: list[float] = []
        other_feet: list[tuple[float, float, float]] = []
        other_wrists: list[tuple[float, float, float]] = []
        for f in range(1, n_frames + 1):
            bpy.context.scene.frame_set(f)
            bpy.context.view_layer.update()
            v = arm.matrix_world @ pb[bone_foot].head
            feet.append((v.x, v.y, v.z))
            v = arm.matrix_world @ pb[bone_wrist].head
            wrists.append((v.x, v.y, v.z))
            rt = root.matrix_world.translation
            roots.append((rt.x, rt.y, rt.z))
            yaws.append(root.matrix_world.to_euler().z)
            if bone_foot_l and bone_foot_l in pb:
                v = arm.matrix_world @ pb[bone_foot_l].head
                other_feet.append((v.x, v.y, v.z))
            if bone_wrist_l and bone_wrist_l in pb:
                v = arm.matrix_world @ pb[bone_wrist_l].head
                other_wrists.append((v.x, v.y, v.z))

        h = cp["height_m"]

        # Stance-foot sliding: the largest horizontal displacement of the foot, measured WITHIN EACH
        # unbroken ground-contact run (Z near the lowest observed point, +- 2 cm of animation tolerance), not
        # over all the "grounded" frames pooled across the whole scene. A foot between two steps leaves the
        # floor (kicks up) and TOUCHES DOWN AGAIN at a very different X, which still satisfies the
        # near-bottom Z condition both times, so pooling would produce exactly the distance the character
        # WALKED (stride x number of steps), not the slide of one stance: a number always far above the 2 px
        # threshold, even when the stance foot does not slide at all. Measured in WORLD SPACE (not relative to
        # the root): a proper stance means the foot STANDS STILL on the floor while the body passes over it;
        # making it relative to the root would hide the very slide to be measured.
        # The splitting into ground-contact runs (and the exclusion of rotating frames) is in
        # `stance.contact_runs`, a PURE module with its own tests that run outside Blender. See the docstring
        # there for why a body turn does not count.
        runs = stance.contact_runs(feet, yaws, other_feet or None)

        foot_slide_px = 0.0
        for run in runs:
            if len(run) < 2:
                continue
            slide_m = max(p[0] for p in run) - min(p[0] for p in run)
            depth_y = sum(p[1] for p in run) / len(run)  # the floor is not tilted so Y changes very little
            px_per_m = _px_per_m_at_depth(depth_y, height_m, pitch_rad, focal_px)
            foot_slide_px = max(foot_slide_px, slide_m * px_per_m)

        # `px_per_m`/`focal_px` above are computed from `plan["output"]`, the size of the CANVAS Blender really
        # renders (frame x canvas_scale, see plan.py build_scene_plan), not the RELEASE frame that spec
        # section 6.4 refers to (compose.py still crops/zooms down to the release frame afterwards). Without
        # dividing again, `foot_slide_px` would be computed stricter than reality by exactly canvas_scale
        # times (~1.2x). `release_width` (plan v4) carries the RELEASE width so we can divide by the right
        # `canvas_scale = output[0] / release_width` without importing storyforge (this script cannot
        # import it, see the docstring at the top of the file).
        canvas_scale = plan["output"][0] / plan["release_width"]
        foot_slide_px /= canvas_scale

        # Stride: the HORIZONTAL position RELATIVE to the ROOT (subtracting the root position of the same
        # frame). Measured in world space, as the old version did, it came out as exactly the distance the
        # character WALKED (the root drifts along too), not the real amplitude of the step relative to the
        # body. Making it relative to the root measures "how far the foot swings in front of/behind the
        # body", which is the meaning of "stride" in spec section 6.4.
        #
        # Takes BOTH horizontal axes and combines them, not just X: the character's walking direction is set
        # by `facing_deg`, so the swing axis in world space changes from scene to scene (facing the camera,
        # the feet swing along Y; walking across the stage, along X). The old version read only `p[0]`, so it
        # was right by coincidence in scenes where the character walks across (which is why it went unnoticed
        # until now) and would read about 0 in a scene where the character walks towards the camera,
        # reporting a failed threshold for a perfectly normal gait. The foot swings along ONE horizontal
        # line, so the real amplitude = the combination of the amplitudes of the two axes (D-043 item 5).
        feet_rel = [(p[0] - r[0], p[1] - r[1]) for p, r in zip(feet, roots)]
        if feet_rel:
            range_x = max(q[0] for q in feet_rel) - min(q[0] for q in feet_rel)
            range_y = max(q[1] for q in feet_rel) - min(q[1] for q in feet_rel)
            stride_m = math.hypot(range_x, range_y)
        else:
            stride_m = 0.0

        # Standard deviation of the wrist: the FULL 3D position, relative to the root AND with the body
        # rotation undone. The old version looked only at the world Z axis, which is right when the
        # character faces the camera but misses almost all the amplitude when it stands sideways; the version
        # after that used full 3D but still subtracted in the WORLD frame, so a body turn swept the
        # wrist-to-root vector and produced variance unrelated to arm motion. See `limb.local_variance` for
        # the A/B measurement that proves this point.
        var3 = limb.max_variance((wrists, other_wrists), roots, yaws)

        # Does the root FOLLOW the planned path during `walk` (D-059)? None of the other three metrics sees a
        # character that marches on the spot and then teleports: see `walk_path.py`.
        deviation_m = walk_path.max_deviation([(r[0], r[1]) for r in roots], cp["path"], cp["clips"], plan["fps"])

        out[cp["char"]] = {
            "walk_track_ratio": round(deviation_m / h, 4),
            "foot_slide_px": round(foot_slide_px, 4),
            "stride_ratio": round(stride_m / h, 4),
            "wrist_std_ratio": round((var3**0.5) / h, 4),
        }

    if not out:
        print("measure_stage: WARNING the plan has no characters: measure.json will be empty")

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("MEASURE_OK")


main()

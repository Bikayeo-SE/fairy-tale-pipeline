"""Mouth shapes: six flat blocks attached to the head bone, exactly one shown per frame. RUNS IN BLENDER.

Why blocks rather than a sprite stuck on top: the "detached mouth" bug of the old 2D version came from
pasting a mouth sprite onto a face that ALREADY HAD a mouth painted on. Here the mouth is geometry of the
head itself, so it can no longer detach: it turns, tilts, and gets occluded together with the head.

REST-STATE CONTRACT: `A` (closed) IS the default mouth shape, not "hide everything". `config/animate.yaml
viseme_map` deliberately maps Rhubarb `A` (lip-to-lip sounds p/b/m) and `X` (rest) to `null`, and
`storyforge/animate/lipsync.py` DROPS every cue with `sprite is None`, which means `CharPlan.mouth` has no
cue that selects block `A`, and no cue covering those silent gaps either. In the old 2D version "no overlay"
was harmless because the closed mouth was already PAINTED on the pose face; the 3D box here paints nothing
on the face, so if everything were hidden during those gaps the character would have A FACE WITH NO MOUTH
and then the other block would pop back abruptly: every word with a lip-to-lip consonant (Vietnamese "mẹ",
"bà", "bố") would lose its mouth mid-word. So `apply()` shows `A` at frame 1 and whenever no other cue is
active (including before/between/after the whole cue list), and only HIDES `A` during the exact span of
another cue being shown. Do not "optimise" away showing `A` at frame 1: it is not redundant code, it is the
rest state.

The bone anchor is computed exactly as `figure_builder._add_part` does for the other body blocks: the TAIL
matrix of the bone in ARMATURE SPACE (without multiplying by `armature.matrix_world`), from
`armature.data.bones[...]` (Bone, REST pose, not `armature.pose.bones[...]`, which may still be stuck at a
leftover rotation from baking the action, see `_rest_tail_matrix`). Since it does not read
`armature.matrix_world`, this computation does NOT depend on how far `motion_root` has been moved/rotated:
calling `apply()` before or after `key_path()` (build_scene.py) gives the same `matrix_parent_inverse`,
exactly like the other body blocks.

MATERIAL: `mouth_material` must be a FLAT ink material (two-sided Emission), NOT
`build_scene.ink_material`. The two have opposite purposes: the outline shell material is deliberately
transparent on the FRONT face (to reveal the character body inside the shell) and only inks the back face,
while the mouth plane turns STRAIGHT towards the camera (rotated 90 degrees about X, normal -y, measured
(0,-1,0) in world) so it is always the FRONT face. Using the outline shell material here by mistake makes
the mouth INVISIBLE: the character comes out with a blank face even though the mouth block is correctly
shown, and no error is raised.

FIXED (formerly a KNOWN LIMITATION): a character that had just finished walking used to be locked at
`facing_deg = 90 degrees`/`270 degrees` (turned SIDEWAYS to the camera) until the end of the scene, so any
character that ever walked in a scene rendered MUTE for the rest of it, not only while "walking and
talking" as the old note said. `storyforge/stage/plan.py::char_path` now turns the face to the camera (0
degrees) within `FACE_CAMERA_RAMP_S` seconds right after the walk ends; this module needs no change,
because its bone anchor never depended on `facing_deg`/`motion_root` (see the paragraph above).

Imports nothing from `storyforge`.
"""

import bpy
from mathutils import Matrix, Vector


def _rest_tail_matrix(armature, bone_name):
    """Matrix of the TIP (tail) of a bone, in the REST pose, in the armature's space.

    `parent_type = "BONE"` anchors to the TAIL of the bone, not the HEAD (Blender docs, Relations > Parent >
    Bone): the same trap `figure_builder._bone_tail_matrix` already recorded. Here we use
    `armature.data.bones[...]` (Bone, rest pose, fixed by the geometry at edit-bone build time) instead of
    `armature.pose.bones[...]` (PoseBone, the CURRENT pose, which may still carry a leftover rotation from
    baking the action, see the docstring at the top of the file) so the result does not depend on when it is
    called.

    Does NOT multiply by `armature.matrix_world`: Blender itself multiplies `matrix_parent_inverse` by the
    CURRENT `armature.matrix_world` (per frame, dynamically) when it computes `child.matrix_world` through
    bone parenting, so baking `matrix_world` (static, at call time) in here would apply it TWICE.
    `figure_builder._add_part` does not have this bug because its `_bone_tail_matrix` also only returns
    `pose_bone.matrix` (armature space, not world) times the translation to the tail: this function keeps
    exactly the same invariant for the mouth block.
    """
    bone = armature.data.bones[bone_name]
    return bone.matrix_local @ Matrix.Translation((0.0, bone.length, 0.0))


def apply(armature, cp, fps, mouth_material):
    """Build the six mouth blocks and key show/hide according to `cp["mouth"]`.

    CONTRACT: whenever there is both a `figure` AND a `mouth_slot`, the six blocks are built and `A` (rest)
    is keyed at frame 1, EVEN with no cue at all. This function used to return early when `cues` was empty,
    so a character that says nothing in a scene (e.g. a scene with only the narrator) rendered with NO MOUTH
    AT ALL. Unlike "mute because closed" (block `A` is still there, just not open), that is a face with no
    mouth geometry whatsoever. It is exactly the spirit of "A is the rest state, not something to optimise
    away" in the REST-STATE CONTRACT at the top of the file: rest must still be BUILT, even if the whole
    scene has not one cue.

    `A` is the rest state: shown at frame 1 and whenever no other cue is running; the remaining blocks are
    shown only during the `[start_s, end_s)` of the cue that selects them.

    Without `figure`/`mouth_slot` (the archetype does not declare them) or without an armature NOTHING can
    be built: a warning is printed only when a cue is actually MISSED (with no cue, staying silent is still
    correct, not an error).
    """
    cues = cp.get("mouth") or []
    fig = cp.get("figure")
    slot = cp.get("mouth_slot")
    if not fig or not slot:
        if cues:
            print(f"build_scene: WARNING character {cp['char']!r} has {len(cues)} mouth cues "
                  f"but the archetype declares no mouth_slot/figure: it will render MUTE")
        return []
    if armature is None:
        if cues:
            print(f"build_scene: WARNING character {cp['char']!r} has {len(cues)} mouth cues "
                  f"but there is no armature: it will render MUTE")
        return []
    if slot not in armature.data.bones:
        raise SystemExit(
            f"build_scene: character {cp['char']!r} declares mouth_slot={slot!r} but the armature has no "
            f"such bone; found: {sorted(b.name for b in armature.data.bones)}"
        )

    m = fig["mouth"]
    tail_matrix = _rest_tail_matrix(armature, slot)
    objs = {}
    for name, (w, h) in m["shapes"].items():
        bpy.ops.mesh.primitive_plane_add(size=1.0)
        ob = bpy.context.active_object
        ob.name = f"{cp['char']}_mouth_{name}"
        # The default plane lies in local X-Y (Z=0 at every vertex); after rotating 90 degrees about X, the
        # local Y axis becomes the world Z axis (the displayed height) while the local X axis stays the world
        # X axis (the width). Scaling along local Z (which is always 0 on a flat plane) does nothing: it
        # must scale along local Y to change the displayed height.
        ob.scale = Vector((w, h, 1.0))
        ob.rotation_euler = (1.5708, 0.0, 0.0)  # stand upright, facing front (-y)
        ob.location = Vector(m["center"])
        ob.data.materials.append(mouth_material)
        ob.parent = armature
        ob.parent_type = "BONE"
        ob.parent_bone = slot
        ob.matrix_parent_inverse = tail_matrix.inverted()
        objs[name] = ob

    rest = objs.get("A")
    # Default: A (rest) shown at frame 1, every other block hidden.
    if rest is not None:
        _key_visible(rest, 1, True)
    for name, ob in objs.items():
        if name != "A":
            _key_visible(ob, 1, False)

    if not cues:
        # No line in the scene: A is still built and keyed at frame 1 (exactly the CONTRACT above); there is
        # nothing to open/close over time, so stop here instead of running an empty loop.
        return list(objs.values())

    cues_sorted = sorted(cues, key=lambda c: c["start_s"])
    for i, c in enumerate(cues_sorted):
        ob = objs.get(c["viseme"])
        if ob is None:
            print(f"build_scene: WARNING character {cp['char']!r} has a mouth cue with viseme="
                  f"{c['viseme']!r} that matches no mouth block (found: {sorted(objs)}): skipping this cue")
            continue
        f0 = 1 + round(c["start_s"] * fps)
        f1 = 1 + round(c["end_s"] * fps)
        # Hide `A` at EXACTLY `f0`, not `f0 - 1`. Show/hide is keyed with CONSTANT interpolation (see
        # `_key_visible`), so a "hidden" key at `f0 - 1` takes effect RIGHT FROM that frame, while the new
        # viseme block only shows from `f0`. Frame `f0 - 1` would then have no mouth block at all: the
        # character loses its mouth for exactly one frame and then the other block pops back, the very
        # "face with no mouth" the REST-STATE CONTRACT at the top of the file forbids. Counted on the Step
        # 0-bis render run of 2026-09-25 (scene 02): 6 such frames for `little-red`, 13 for `soi`: exactly
        # the `f0 - 1` frames of every cue that follows a gap.
        if rest is not None:
            _key_visible(rest, f0, False)
        # No "hidden" key beforehand for `ob`: every block other than `A` was already hidden at frame 1
        # above, and every show has a hidden key at the `f1` of its own cue, so before `f0` this block is
        # CERTAINLY hidden. That redundant key would even be harmful: two ADJACENT cues sharing one viseme
        # (the `f1` of the earlier cue equals the `f0` of the later one) would make it land on `f1 - 1`, i.e.
        # IN THE MIDDLE of the earlier cue, punching an empty frame while the block should be shown.
        _key_visible(ob, f0, True)
        _key_visible(ob, f1, False)
        # Only return A to rest if the NEXT cue does not start right at the end frame of this one: with two
        # adjacent cues (no gap) the next block must take that frame at once, and A must not flash in
        # between.
        next_f0 = 1 + round(cues_sorted[i + 1]["start_s"] * fps) if i + 1 < len(cues_sorted) else None
        if rest is not None and (next_f0 is None or next_f0 > f1):
            _key_visible(rest, f1, True)
    return list(objs.values())


def _key_visible(ob, frame, visible):
    ob.hide_viewport = not visible
    ob.hide_render = not visible
    ob.keyframe_insert("hide_viewport", frame=frame)
    ob.keyframe_insert("hide_render", frame=frame)
    # Show/hide is a DISCRETE property: linear interpolation would give a meaningless "half shown" half frame.
    if ob.animation_data and ob.animation_data.action:
        for fc in ob.animation_data.action.fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"

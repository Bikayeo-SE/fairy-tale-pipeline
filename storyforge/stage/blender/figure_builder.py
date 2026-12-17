"""Build the placeholder character from the description in the plan. RUNS INSIDE BLENDER.

Imports nothing from `storyforge` and reads no `config/`: everything it needs is already in
`CharPlan.figure` and `CharPlan.actions` (see storyforge/stage/figure.py).

Parts are attached to bones by BONE PARENTING (each box is a child of a bone), not by skinning: the story's
style is flat colour patches with thin outlines, rigid patches with articulated joints suit it better than
deforming skin, and it removes a whole class of weight bugs.
"""

import math

import bpy
from mathutils import Matrix, Vector


def _add_armature(name, bones):
    arm_data = bpy.data.armatures.new(f"{name}_arm")
    arm = bpy.data.objects.new(f"{name}_arm", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for b in bones:
        eb = arm_data.edit_bones.new(b["name"])
        eb.head, eb.tail = Vector(b["head"]), Vector(b["tail"])
    for b in bones:
        if b["parent"]:
            arm_data.edit_bones[b["name"]].parent = arm_data.edit_bones[b["parent"]]
    bpy.ops.object.mode_set(mode="OBJECT")
    # `pose.bones[x].matrix` (used in `_bone_tail_matrix` below) is derived from the armature data just built
    # in EDIT mode: the same worry about a CACHED matrix_world already met in build_scene.py (reading right
    # after changing the structure/parent can return an OLD value if the depsgraph has not updated). Force
    # an update right here, once, so every later read of `arm.pose.bones[...].matrix` in `build()` can be
    # trusted.
    bpy.context.view_layer.update()
    return arm


def _bone_tail_matrix(pose_bone):
    """World matrix of the TIP (tail) of a bone in its current pose.

    Blender attaches `parent_type = 'BONE'` to the TIP of the bone, not its head (Blender docs, Relations >
    Parent > Bone: "as for object but using the tip position of the specified bone"). The first draft of
    the brief used `pose_bone.matrix` (the matrix at the bone HEAD) directly as the parent matrix to invert,
    missing exactly this translation. With the limb bones here (thigh, forearm...) the head and the tip are
    tens of cm apart, so the box wrapping a bone would DRIFT by exactly that bone length as soon as the
    first frame with a pose different from the rest pose: a silent bug, because the first frame (rest pose,
    every bone at angle 0) still looks right and it only shows when the first action runs.

    `pose_bone.matrix` converts from the bone's local space (origin at the HEAD, Y axis along the bone) to
    world space; translating by `bone.length` along the local Y axis BEFORE the change of frame gives the
    anchor point at the tail.
    """
    return pose_bone.matrix @ Matrix.Translation((0.0, pose_bone.bone.length, 0.0))


def _add_part(name, bone, size, mat):
    """A box wrapping a bone, centred on the head-tail midpoint, parented to that bone.

    The size is BAKED INTO the mesh vertices (transform by a scale matrix, leaving `ob.scale` at the default
    1.0), not set through `ob.scale` as in the previous version. Reason: `Solidify` (used to draw the ink
    outline in `build_scene.add_outline`) reads `thickness` in the object's LOCAL units. If the box size
    lived in `ob.scale`, the rendered outline thickness would be MULTIPLIED by that scale (different on each
    box because each part has its own size), and no layer above compensates, because `build_scene` only
    compensates for the scale of `motion_root`, and for a `builtin:` character that scale is always 1.0 so
    nothing compensates. Baking the size into the mesh keeps `ob.scale` at (1, 1, 1): the outline is exactly
    `outline_m` metres thick on every box, and it also removes the hazard of NON-UNIFORM scale (X/Y/Z
    different) making every other modifier read the wrong local size.
    """
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    ob = bpy.context.active_object
    ob.name = f"{name}_{bone['name']}"
    ob.data.transform(Matrix.Diagonal((*size, 1.0)))
    ob.location = (Vector(bone["head"]) + Vector(bone["tail"])) / 2.0
    ob.data.materials.append(mat)
    return ob


def build(cp, flat_material, hex_to_rgba):
    """Return `(added_objects, armature, action_names)`. `flat_material`/`hex_to_rgba` are passed in by
    build_scene so the two paths (builtin and glTF) share ONE way of creating materials, without diverging.

    `action_names` is {our clip name -> ACTUAL action name in `bpy.data.actions`}: see `_make_action` for why
    the ACTUAL name can differ from the requested clip name.
    """
    fig, acts = cp["figure"], cp["actions"]
    if fig is None or acts is None:
        raise SystemExit(f"figure_builder: character {cp['char']!r} declares builtin: but the plan has no figure/actions")
    name = cp["char"]
    arm = _add_armature(name, fig["bones"])
    # Build materials only for the slots a bone ACTUALLY uses (`b["material"]` of each bone in
    # `fig["bones"]`), not all of `cp["materials"]`: the archetype can declare more slots than
    # `figure.MATERIAL_OF` really references (e.g. `config/cast/placeholder.yaml` declares "hair" but no bone
    # of figure.py uses that slot). Building extras would create an ORPHAN material datablock per builtin
    # character: nobody references it but it still costs RAM and clutters `bpy.data.materials`.
    used_slots = {b["material"] for b in fig["bones"]}
    mats = {
        slot: flat_material(f"{name}_{slot}", hex_to_rgba(h))
        for slot, h in cp["materials"].items()
        if slot in used_slots
    }
    added = [arm]
    for b in fig["bones"]:
        mat = mats.get(b["material"]) or next(iter(mats.values()))
        ob = _add_part(name, b, b["part"], mat)
        ob.parent = arm
        ob.parent_type = "BONE"
        ob.parent_bone = b["name"]
        ob.matrix_parent_inverse = _bone_tail_matrix(arm.pose.bones[b["name"]]).inverted()
        added.append(ob)
    action_names = {clip: _make_action(arm, clip, act) for clip, act in acts.items()}
    return added, arm, action_names


def _make_action(arm, clip, act):
    """Create the action `clip` on `arm` and return its ACTUAL name once created.

    `bpy.data.actions.new(clip)` only REQUESTS the name `clip`. `bpy.data.actions` is a GLOBAL namespace
    (shared by every character in the scene), so if the name is already taken (a second builtin character
    also asks for "walk", or some CC0 action happens to be named "walk"), Blender silently renames it to
    "walk.001" without an error. `apply_clips` (build_scene.py) looks the action up with
    `bpy.data.actions.get(name)`, a GLOBAL lookup, so if we kept handing it the originally requested `clip`
    instead of the actual name, it would grab the action of ANOTHER character and the puppet would stand in
    a T-pose with no error raised. Returns `action.name` (the name Blender really assigned) so the caller
    uses exactly that name and never `clip` again.

    GUARD against an empty action: `build_actions` (storyforge/stage/figure.py) documents that "a static pose
    still produces a two-frame action, so every clip goes through the same path in `apply_clips`", but if
    `act["keys"]` is empty (exactly the case of `POSES["idle"] = {}` today: no bone is rotated in the "idle"
    pose, so `_pose_keys({}, ...)` yields no key for any bone), the loop below never calls `keyframe_insert`
    and the action created has EXACTLY 0 keyframes. `action.frame_range` on an empty action is degenerate,
    and how it interacts with `strips.new`/`repeat`/`frame_end` in `build_scene.apply_clips` has not been
    verified: better a `SystemExit` early that names the clip than letting an empty action slip silently
    into the NLA. The ROOT of the problem lies in `figure.py` (empty POSES["idle"]) and cannot be fixed
    here (that file was out of scope for this round); see the attached report.
    """
    action = bpy.data.actions.new(clip)
    action.use_fake_user = True
    arm.animation_data_create()
    arm.animation_data.action = action
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"
    n_keys = 0
    for k in act["keys"]:
        pb = arm.pose.bones[k["bone"]]
        pb.rotation_euler = [math.radians(a) for a in k["rot_deg"]]
        pb.keyframe_insert("rotation_euler", frame=k["frame"])
        n_keys += 1
    arm.animation_data.action = None
    # Return the rig to REST after authoring. The loop above writes `pb.rotation_euler` directly for
    # `keyframe_insert` to capture, and those values STAY on the pose bone after the action is detached:
    # they become the armature's BASE POSE. An NLA strip in REPLACE mode only overrides the channels its
    # action HAS, so every bone a clip does not key shows up in that base pose instead of at rest.
    # Observed 2026-09-25 (examples/stage3d-placeholder.json scene 1, the `idle` clip keys only `root`, so it
    # has just 3 fcurves): the character froze for 282 frames in a HYBRID pose of `sitting` (thigh -85
    # degrees, foot +85 degrees: legs stretched towards the camera, the character looking suspended 0.49 m
    # above the floor), `talk_b` (hand_r -55), `talk_c` (hand_l -32), `talk_d` (torso -5, both shoulders -30)
    # and `surprised` (head -8): exactly the last value each bone received during authoring.
    # Zero `matrix_basis` rather than only `rotation_euler`, to also clear loc/scale if some clip ever touches
    # those two channels.
    for pb in arm.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)
    if n_keys == 0:
        raise SystemExit(
            f"figure_builder: action {clip!r} has no keyframes (act['keys'] is empty): an empty action "
            "does not take the same path through apply_clips/strips.new as every other action, so it is "
            "not let into Blender; the root of the error is in storyforge/stage/figure.py (the matching "
            "POSES entry is empty), fix it there"
        )
    return action.name

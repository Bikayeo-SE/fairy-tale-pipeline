"""Build props from the geometry in the plan and attach them to bones. RUNS IN BLENDER.

Props attach to a BONE SLOT, not to some nearby region of pixels: the "basket flying across the face" bug of
the 2D version came from a Voronoi partition that assigned the basket to the forearm bone by distance. Here
the basket BELONGS to the hand by construction (bone-parenting, the same technique `figure_builder`/`mouth`
already use for the other body blocks), so it cannot wander off.

BONE ANCHOR: follows EXACTLY the convention of the two sibling modules `figure_builder._bone_tail_matrix`
and `mouth._rest_tail_matrix`: the TAIL matrix of the bone (Blender anchors `parent_type = 'BONE'` to the
tip, not the head), built from `armature.data.bones[...]` (Bone, REST pose, not `armature.pose.bones[...]`:
a PoseBone may still be stuck at a leftover rotation from when `figure_builder._make_action` baked the
action and then set `animation_data.action = None`, which does NOT return the pose to rest). The previous
version of this file read `pose.bones` and dropped the `bone.length` translation entirely: the two bugs
added up so that `matrix_parent_inverse` cancelled only the bone's HEAD part, leaving the head-to-tail
offset uncancelled, and every prop drifted by exactly that bone length (measured on the placeholder
height_m=1.2: the conical hat ("nón lá") drifted down to hip level z~0.25 m, through the thigh; the wicker
basket drifted below the floor to z~-0.12 m). Fixed with the same formula as the other two modules:
`matrix_parent_inverse` cancels the TAIL matrix, then `ob.location` sets the ABSOLUTE anchor point in
armature space (the same coordinate system as `bone.head`/`bone.tail`). It does not read
`armature.matrix_world` (a prop anchors correctly no matter how far `motion_root` has been moved/rotated,
and calling before or after `key_path()` gives the same result).

ANCHOR OFFSET (`_mount_offset`): the TAIL point of a bone is not always where the mesh origin should go. The
wicker basket (`props_geometry._wicker_basket`) is built from the bottom (z=0) up to the rim and then the
handle curves further up, so anchoring straight at the tail (the fingertip) would make the basket GROW UPWARD
through the finger instead of hanging down. The round glasses (`props_geometry._round_glasses`) are built
symmetrically about the origin, so anchoring straight at the tail of the head bone (the top of the skull)
would leave the glasses floating above the head instead of across the face. One offset cannot be applied
to a whole SLOT, because one slot ("head") holds both hats/scarves (bottom at z=0, exactly right for sitting
on top of the head, no offset needed) and glasses (which need to drop down and forward). So the offset is
per prop NAME, computed from the bounding box of the prop's own geometry (no hard-coded absolute metres) so
it follows every `scale_m` that `props_geometry.build` already multiplied by the character height; see
`_mount_offset`.

Imports nothing from `storyforge`.
"""

import bpy
from mathutils import Matrix, Vector


def _rest_tail_matrix(armature, bone_name):
    """Matrix of the TIP (tail) of a bone, in the REST pose, in the armature's space.

    An exact copy of `mouth._rest_tail_matrix` (reads `armature.data.bones`, does not multiply
    `armature.matrix_world`): see the docstring there and in `figure_builder._bone_tail_matrix` for the full
    explanation. The reasoning is not rewritten here so the two explanations cannot drift apart.
    """
    bone = armature.data.bones[bone_name]
    return bone.matrix_local @ Matrix.Translation((0.0, bone.length, 0.0))


def _mount_offset(name: str, verts: list) -> tuple:
    """Offset (dx, dy, dz), in armature space, added to the TAIL anchor point for each prop.

    Computed from the bounding box of the prop's OWN geometry (not an absolute constant in metres) so it
    follows the `scale_m` that `props_geometry.build` already multiplied by the character height: this
    module does not import `storyforge`, so it does not re-read `height_m`/`PROP_SCALE`, it only has the
    already-built vertex array.
    """
    zs = [v[2] for v in verts]
    z_lo, z_hi = min(zs), max(zs)
    xs = [v[0] for v in verts]
    half_w = (max(xs) - min(xs)) / 2.0

    if name == "wicker-basket":
        # The basket is built from the bottom z=0 up to the rim, then the handle curves further up
        # (props_geometry._wicker_basket). Offset DOWN by exactly the whole basket height (handle included,
        # z_hi) so the TOP OF THE HANDLE, where the hand grips, coincides with the anchor point (the tail of
        # bone hand_r) and the basket hangs below the hand as if carried, instead of the basket bottom
        # poking up through the fingers.
        return (0.0, 0.0, -z_hi)
    if name == "round-glasses":
        # The glasses are built symmetrically about the origin, z from -r to +r
        # (props_geometry._round_glasses): anchoring straight at the tail of the head bone (the top of the
        # skull, see figure.BONES["head"]) would leave the glasses centre floating above the head. Offset
        # DOWN by one glasses diameter (dropping from the top of the head to eye level) and FORWARD (-y, the
        # face-towards--y convention, see the top docstring of figure.py) by one radius, so the glasses stand
        # proud of the face instead of being buried in the skull.
        diameter = z_hi - z_lo
        return (0.0, -half_w, -diameter)
    # Hats/scarves (non-la, beak-headscarf, triangle-scarf) are built from the bottom/front edge at z=0 and
    # then grow upward or hang down: that bottom is ALREADY the right place to sit on top of the head (the tip
    # of the head bone). The cloth bag (cloth-bag) is built symmetrically about the origin, but the "back"
    # bone is only an almost invisible anchor point (PARTS["back"] = 1 cm, see figure.py), so the bag centre
    # coinciding with the anchor point is reasonable. No prop in this group needs an extra offset.
    return (0.0, 0.0, 0.0)


def build(armature, cp, flat_material, hex_to_rgba):
    """Return the list of attached prop objects. `cp["prop_meshes"]` is built in advance by the plan
    (props_geometry.build, called from storyforge.stage.cast.resolve_cast): this script only reads the geometry
    back, it does not compute it.

    Does not call `add_outline` here: the ink outline is a decision of `build_scene.py` (which already has
    `outline_thickness`/`ink_mat` for this character), called right after `build()` returns, the same way it
    outlines the body/mouth meshes.
    """
    out = []
    prop_meshes = cp.get("prop_meshes") or []
    if armature is None:
        if prop_meshes:
            # Previously `armature.pose.bones` below threw an opaque AttributeError when the armature was
            # None. That can really happen, because `resolve_cast` now builds `prop_meshes` for glTF
            # archetypes too (not only builtin:), and a glTF file may have no ARMATURE object at all (see
            # `build_scene.py`: `next((o for o in added if o.type == "ARMATURE"), None)` can give None).
            # Name the character explicitly instead of letting an opaque technical error through.
            raise SystemExit(
                f"props_builder: character {cp['char']!r} has {len(prop_meshes)} props but no "
                "armature to attach them to"
            )
        return out

    bones_map = cp.get("bones") or {}
    for p in prop_meshes:
        bone = bones_map.get(p["slot"])
        if bone is None or bone not in armature.data.bones:
            raise SystemExit(
                f"props_builder: prop {p['name']!r} needs slot {p['slot']!r} -> bone {bone!r}, "
                f"but the armature has no such bone; found: {sorted(b.name for b in armature.data.bones)}"
            )
        m = p["mesh"]
        me = bpy.data.meshes.new(f"{cp['char']}_{p['name']}")
        me.from_pydata([tuple(v) for v in m["verts"]], [], [tuple(f) for f in m["faces"]])
        me.validate()
        me.update()
        ob = bpy.data.objects.new(f"{cp['char']}_{p['name']}", me)
        bpy.context.collection.objects.link(ob)
        hex_color = cp["materials"].get(m["material"]) or next(iter(cp["materials"].values()))
        ob.data.materials.append(flat_material(f"{cp['char']}_{p['name']}_mat", hex_to_rgba(hex_color)))
        ob.parent = armature
        ob.parent_type = "BONE"
        ob.parent_bone = bone
        tail_matrix = _rest_tail_matrix(armature, bone)
        ob.matrix_parent_inverse = tail_matrix.inverted()
        ob.location = tail_matrix.translation + Vector(_mount_offset(p["name"], m["verts"]))
        out.append(ob)
    return out

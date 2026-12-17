"""LOOSE-BLOCK rig (no armature) to armature plan. PURE: no `bpy` import, testable outside Blender (D-060).

WHY. Kenney Cube Pets (the fox standing in for the wolf) has no armature: each animal is a set of loose mesh
blocks (`body`, four `leg-*`, `tail`) hanging under an Empty `root`, and each clip is ONE action with many
slots (`OBbody`, `OBleg-front-right`, ...) that animate each object's transform directly. Our entire mesh
path (NLA on an armature, talk gestures, bone-attached mouth block, stance-foot pinning, piston walk,
`measure_stage`) is built on bones. So at import time we BUILD an armature from the object tree (one bone
per block, origin at that block's own pivot), BAKE each clip from object transforms to bone poses, then
parent the meshes rigidly to the bones. Everything downstream is reused unchanged.

This module only decides the STRUCTURE (which bones, who is the parent, build order, the extra foot bones
it creates); the matrix work and `bpy` live in `build_scene.convert_object_rig`.
"""

from __future__ import annotations


class ObjectRigError(ValueError):
    pass


def plan_bones(
    objs: list[tuple[str, str | None]], root: str, feet_bones: dict[str, str]
) -> tuple[list[tuple[str, str | None]], list[tuple[str, str]]]:
    """`(bones in parent-before-child order, extra foot bones to create)`.

    `objs`: `(object name, parent name or None)` for EVERY object the import just created (NATIVE names,
    with the `.NNN` suffix removed, see `action_names`). `root`: the root object of the tree to rig (the
    Cube Pets Empty `root`); every descendant becomes a bone with the same name and the same parent-child
    relation; `root` is the root bone (parent None). Objects OUTSIDE the tree (e.g. the outermost wrapper
    Empty of the file) do not become bones.

    `feet_bones`: `{leg bone: foot bone name}`. Each entry creates a child bone of the leg, placed at the
    base of the leg block (the floor contact point). A leg that is not in the tree raises: a wrong name
    would pin the stance foot in the wrong place without raising any error.
    """
    children: dict[str | None, list[str]] = {}
    names = {n for n, _ in objs}
    for n, p in objs:
        children.setdefault(p, []).append(n)
    if root not in names:
        raise ObjectRigError(f"root object {root!r} is not in the import; found: {sorted(names)}")
    bones: list[tuple[str, str | None]] = []
    queue = [(root, None)]
    while queue:
        n, p = queue.pop(0)
        bones.append((n, p))
        queue.extend((c, n) for c in sorted(children.get(n, [])))
    in_tree = {n for n, _ in bones}
    unknown = sorted(set(feet_bones) - in_tree)
    if unknown:
        raise ObjectRigError(f"feet_bones points at legs {unknown} that are not in the tree of {root!r}: {sorted(in_tree)}")
    clashing = sorted(set(feet_bones.values()) & in_tree)
    if clashing:
        raise ObjectRigError(f"foot bone names {clashing} clash with existing object names")
    return bones, sorted(feet_bones.items(), key=lambda kv: kv[1])

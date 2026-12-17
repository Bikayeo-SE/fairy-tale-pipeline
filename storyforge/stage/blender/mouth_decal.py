"""Mouth for glTF meshes that have a PAINTED mouth: measure the smile in the mesh, remove it, build the mouth shapes in that exact place.

Runs outside Blender (no `bpy` import) so it can be locked down by tests; the `bpy` part is in
`build_scene.attach_painted_mouth`, the same pattern as `atlas.py`/`talk_pose.py`.

WHY IT IS NEEDED. `mouth.apply` only builds mouth blocks when `figure["mouth"]` exists, which only builtin
characters have, so every mesh character rendered MUTE. Tier-A run of 2026-09-28: viseme frames B and C
differed by exactly 0 pixels; what looked like a mouth was the smile painted into the Kenney mesh.

WHY REMOVE the painted smile instead of laying the mouth block over it: the top docstring of `mouth.py`
records the root bug of the 2D version: "the mouth shape detached" precisely because a mouth was pasted onto
a face that ALREADY HAD a mouth. So the faces of the smile are repainted in skin colour and the mouth block
takes their place, at exactly the measured size.

HOW THE SMILE IS RECOGNISED, measured on all three Kenney Mini Characters meshes `character-female-a/b/c`
(atlas 16 bands x 4 strips): the eyes and the mouth are connected ISLANDS of faces in the same atlas cell,
flat on the front of the head (y = -0.160). The mouth is centred (x within +-0.045); the two eyes are
mirror-symmetric (|x| in [0.044; 0.118]). The hair is in the SAME cell on `female-a` and has a flat
centred island (the fringe, y = -0.208), so the face plane must be found through the PAIR OF EYES first:
see `pick_mouth_island`. A z threshold ("lower than the eyes") is not used because it assumes face
proportions; mirror symmetry plus centring does not.

ATLAS SYSTEM. The Kenney atlas is NOT 8 columns as `atlas_grid: 8` suggests: it is 16 vertical BANDS x 4
horizontal STRIPS, each colour family being two adjacent bands (see `atlas.py`). Cells here count rows from
the TOP of the image (as when opening the image to look); Blender UV has v = 0 at the BOTTOM of the image, so
row = int((1 - v) x rows).
"""

from __future__ import annotations

import atlas

# Tolerance for "flat on the front": the thickness along y of a decal island. A decal measures exactly 0 m
# thick; 1 mm leaves room for glTF float error while still rejecting every block that has volume (the hair
# is about 0.1 m thick).
FLAT_Y_M = 1e-3
# An island whose centre is no further from the middle axis than this x its own width counts as centred.
# The measured mouth is off by 0; an eye is off by 1.1 times its own width: the 0.25 margin is generous on
# both sides.
CENTERING_RATIO = 0.25
# How far in FRONT of the face plane the mouth block sits, as a fraction of the mouth width. Far enough to
# avoid z-fighting with the face repainted in skin colour (Cycles still resolves 1/10 of the width, about
# 9 mm at the native mesh size), close enough that from the side the mouth does not look like it floats off
# the face.
PROTRUSION_RATIO = 0.10


class MouthDecalError(ValueError):
    pass


def atlas_cell(u: float, v: float, cols: int, rows: int) -> tuple[int, int]:
    """Atlas cell `(column, row counted from the TOP of the image)`: one single definition, in `atlas.cell_index`."""
    try:
        return atlas.cell_index(u, v, cols, rows)
    except atlas.AtlasError as e:
        raise MouthDecalError(str(e)) from e


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= FLAT_Y_M


def analyze_face(islands: list[dict]) -> tuple[int, tuple[int, int]]:
    """`(index of the MOUTH island, (indices of the two EYE islands))` in `islands`, each element `{"min": (x,y,z), "max": (x,y,z)}`.

    `islands` are the face islands ALREADY FILTERED to the atlas cell declared in `mouth_decal.cell`.

    TWO STEPS, because "flat + centred" alone is NOT enough: on `female-a` the hair shares a cell with the
    eyes/mouth, and the fringe has 2-face islands that are flat in y and centred (y = -0.208 and -0.168). So:
    1. The FACE plane is the y plane that contains a PAIR OF EYES: two flat islands, same y, same z range,
       x centres mirror-symmetric about the middle axis. The face reveals its own position through its eyes.
    2. The mouth is the flat, centred island lying on EXACTLY that plane.
    Raise rather than guess when candidates are missing or extra: picking wrong deletes a patch of hair or an
    eye, while the path still "succeeds".

    Both eyes are returned because `build_scene` paints them in INK colour: on some characters (female-a) the
    painted eyes share a cell with the hair, so left alone the eyes would take the HAIR colour, and the grey
    hair of the "grandmother" would give grey eyes (D-052).
    """
    flat = []
    for i, d in enumerate(islands):
        (x0, y0, z0), (x1, y1, z1) = d["min"], d["max"]
        if y1 - y0 <= FLAT_Y_M and x1 > x0:
            flat.append((i, (x0 + x1) / 2.0, x1 - x0, y0, z0, z1))

    pairs: dict[float, tuple[int, int]] = {}
    for a in flat:
        for b in flat:
            off_center = a[0] < b[0] and a[1] * b[1] < 0 and abs(a[1]) > CENTERING_RATIO * a[2]
            if off_center and _close(a[1], -b[1]) and _close(a[3], b[3]) and _close(a[4], b[4]) and _close(a[5], b[5]):
                pairs[a[3]] = (a[0], b[0])
    if len(pairs) != 1:
        raise MouthDecalError(
            f"expected exactly ONE face plane (a mirror-symmetric pair of eyes in the same cell), found "
            f"{len(pairs)} among {len(islands)} islands: check the archetype's `mouth_decal.cell`"
        )
    y_plane, both_eyes = next(iter(pairs.items()))
    candidates = [p[0] for p in flat if _close(p[3], y_plane) and abs(p[1]) <= CENTERING_RATIO * p[2]]
    if len(candidates) != 1:
        raise MouthDecalError(
            f"expected exactly ONE centred island on the face plane y={y_plane:.3f} to serve as the mouth, "
            f"found {len(candidates)}: check the archetype's `mouth_decal.cell`"
        )
    return candidates[0], both_eyes


def pick_mouth_island(islands: list[dict]) -> int:
    """Index of the MOUTH island: see `analyze_face`."""
    return analyze_face(islands)[0]


def mouth_shape(island: dict, ratio: dict[str, list[float] | tuple[float, float]]) -> dict:
    """The `figure["mouth"]` that `mouth.apply` reads, built from the measured smile island (armature-space coordinates).

    The nominal width is the width of the painted smile, so the mouth block takes EXACTLY the place of what
    was removed. `ratio` is `figure.MOUTH_SHAPES` (width, and height as a ratio of the width): the same set
    of six mouth shapes as the dummy-figure path, so `viseme_map` applies identically. The front is -y
    (D-043), so protruding means subtracting y.
    """
    (x0, y0, z0), (x1, y1, z1) = island["min"], island["max"]
    w = x1 - x0
    if w <= 0:
        raise MouthDecalError(f"the mouth island has non-positive width {w}")
    return {
        "center": [(x0 + x1) / 2.0, min(y0, y1) - PROTRUSION_RATIO * w, (z0 + z1) / 2.0],
        "width": w,
        "shapes": {k: [w * float(fw), w * float(fh)] for k, (fw, fh) in ratio.items()},
    }


# ---------------------------------------------------------------- the "below the nose" style (D-060)
#
# The Kenney Cube Pets fox (standing in for `soi`) has NO painted mouth: under the pair of eyes (two
# 10-face islands, flat at y = -0.635) is a 3D MUZZLE protruding out to y = -0.935, with a grey nose at its
# tip. There is nothing to "replace"; the mouth must be PLACED anew just under the nose, on the front of the
# muzzle, and the nose KEPT: delete the nose and the wolf loses its nose.


def analyze_nose(islands: list[dict]) -> tuple[int, tuple[int, int]]:
    """`(index of the NOSE island, (the two EYE islands))`: the face plane is found through the pair of eyes
    as in `analyze_face`; the nose is the island that is FLAT in y, centred, lies IN FRONT of that plane
    (smaller y) and furthest forward."""
    flat = []
    for i, d in enumerate(islands):
        (x0, y0, z0), (x1, y1, z1) = d["min"], d["max"]
        if y1 - y0 <= FLAT_Y_M and x1 > x0:
            flat.append((i, (x0 + x1) / 2.0, x1 - x0, y0, z0, z1))
    pairs: dict[float, tuple[int, int]] = {}
    for a in flat:
        for b in flat:
            off_center = a[0] < b[0] and a[1] * b[1] < 0 and abs(a[1]) > CENTERING_RATIO * a[2]
            if off_center and _close(a[1], -b[1]) and _close(a[3], b[3]) and _close(a[4], b[4]) and _close(a[5], b[5]):
                pairs[a[3]] = (a[0], b[0])
    if len(pairs) != 1:
        raise MouthDecalError(f"expected exactly ONE face plane (a mirror-symmetric pair of eyes in the same cell), found {len(pairs)}")
    y_plane, both_eyes = next(iter(pairs.items()))
    in_front = [p for p in flat if p[3] < y_plane - FLAT_Y_M and abs(p[1]) <= CENTERING_RATIO * p[2]]
    if not in_front:
        raise MouthDecalError(f"no centred island lies in front of the face plane y={y_plane:.3f} to serve as the nose")
    return min(in_front, key=lambda p: p[3])[0], both_eyes


# Mouth-shape width relative to the NOSE width. At the nose width (first version) the mouth shape almost
# vanished in a quick render (0.114 on a body block 1.5 tall); the fox's muzzle is twice as wide as the nose
# (0.228), so 1.6 x still fits inside the muzzle width and reads as a mouth.
MOUTH_BELOW_NOSE_RATIO = 1.6


def mouth_shape_below_nose(nose: dict, ratio: dict[str, list[float] | tuple[float, float]]) -> dict:
    """A `figure["mouth"]` placed RIGHT BELOW the nose, on the same front plane as the nose, `MOUTH_BELOW_NOSE_RATIO` x as wide.

    The centre is lowered from the bottom of the nose by 0.35 x the width: the rest shape `A` (0.10 x the
    width tall) sits right under the nose, and the widest-open shape `E` (0.80 x) opens downwards like a
    lower jaw, which is the right direction for a muzzle opening.
    """
    (x0, y0, z0), (x1, _y1, _z1) = nose["min"], nose["max"]
    w = (x1 - x0) * MOUTH_BELOW_NOSE_RATIO
    if w <= 0:
        raise MouthDecalError(f"the nose island has non-positive width {x1 - x0}")
    return {
        "center": [(x0 + x1) / 2.0, y0 - PROTRUSION_RATIO * w, z0 - 0.35 * w],
        "width": w,
        "shapes": {k: [w * float(fw), w * float(fh)] for k, (fw, fh) in ratio.items()},
    }

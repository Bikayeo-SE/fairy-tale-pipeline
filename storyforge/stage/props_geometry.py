"""Geometry of Vietnamese props, generated in plain Python - no `bpy` here.

The CC0 character library has no beak-shaped headscarf, conical hat or wicker basket; that is the price of
choosing CC0 (spec §4.2). Building them from parameters is deterministic, costs 0 USD, and is MEASURABLE in
tests without Blender - which is exactly why the geometry lives in the plain-Python layer and not in the Blender script.

The shapes are deliberately simple: the story's style is flat colour areas with thin outlines, and heavy
detail would not read at release size.

Unit: metres. `scale_m` is the nominal width of the prop.
"""

from __future__ import annotations

import math

_TAU = 2.0 * math.pi


def _ring(n: int, r: float, z: float) -> list[list[float]]:
    return [[r * math.cos(_TAU * i / n), r * math.sin(_TAU * i / n), z] for i in range(n)]


def _side_faces(n: int, lo: int, hi: int) -> list[list[int]]:
    return [[lo + i, lo + (i + 1) % n, hi + (i + 1) % n, hi + i] for i in range(n)]


def _cone(scale_m: float, height: float, n: int = 16) -> tuple[list, list]:
    r = scale_m / 2.0
    verts = _ring(n, r, 0.0) + [[0.0, 0.0, height]]
    apex = n
    faces = [[i, (i + 1) % n, apex] for i in range(n)]
    # Base at z=0, apex at z=height>0: `_ring` emits vertices by increasing angle, i.e. counter-clockwise
    # seen from +z looking down -> the Newell normal of that order points +z, i.e. POINTS INTO the cone body.
    # Reverse the order so the base normal points outwards (-z).
    faces.append(list(reversed(range(n))))  # base
    return verts, faces


def _cylinder(scale_m: float, height: float, n: int = 12) -> tuple[list, list]:
    r = scale_m / 2.0
    verts = _ring(n, r, 0.0) + _ring(n, r, height)
    # The bottom ring (z=0) has the same reason as `_cone`: increasing-angle order gives a +z normal, i.e. pointing
    # into the cylinder body - it must be reversed to point outwards (-z). For the top ring (z=height) +z is
    # already outwards, so keep it as is.
    faces = _side_faces(n, 0, n) + [list(reversed(range(n))), list(range(n, 2 * n))]
    return verts, faces


def _non_la(scale_m: float) -> dict:
    """Conical hat (non la): a cone with a wide brim."""
    v, f = _cone(scale_m, scale_m * 0.55)
    return {"verts": v, "faces": f, "material": "garment_accent"}


def _beak_headscarf(scale_m: float) -> dict:
    """Beak-shaped headscarf (khan mo qua): a lower apex than the hat, hugging the head - the same form but flatter and darker."""
    v, f = _cone(scale_m, scale_m * 0.30)
    return {"verts": v, "faces": f, "material": "garment_main"}


def _triangle_scarf(scale_m: float) -> dict:
    """Triangular head scarf: a piece of cloth with thickness, not a degenerate plane.

    The first version had only 3 vertices - a lone triangle - short of the 4 that
    `test_every_prop_builds_and_is_closed` demands (the same kind of bug the `_wicker_basket` handle avoids:
    real cloth always has thickness). Fixed by splitting the vertex hanging behind the neck into two layers offset
    along the y axis (front/back of the scarf), building a thin closed tetrahedron instead of a plane.
    """
    r = scale_m / 2.0
    thickness = scale_m * 0.03  # cloth thickness along the y axis
    verts = [
        [-r, 0.0, 0.0],
        [r, 0.0, 0.0],
        [0.0, -r * 0.4 - thickness, -r * 1.1],
        [0.0, -r * 0.4 + thickness, -r * 1.1],
    ]
    # [0,1,2] and [0,2,3] give Newell normals pointing INTO the tetrahedron's centre (measured by hand, see the
    # review report) - reverse the order of these two faces so the normals point outwards; [0,1,3] and [1,2,3] are already right.
    faces = [[2, 1, 0], [0, 1, 3], [3, 2, 0], [1, 2, 3]]
    return {"verts": verts, "faces": faces, "material": "garment_main"}


def _wicker_basket(scale_m: float) -> dict:
    """Wicker basket: a cylindrical body plus a handle that is a STRIP of faces with thickness.

    The handle must be a real strip (two arcs offset along the y axis, then joined) rather than a line: a
    "face" with repeated vertex indices is degenerate - Blender swallows it silently and the handle vanishes from the frame.
    """
    v, f = _cylinder(scale_m, scale_m * 0.8)
    r = scale_m / 2.0
    thickness = scale_m * 0.05    # handle thickness along the y axis
    n = 7                          # number of points on the arc
    n0 = len(v)
    for i in range(n):
        a = math.pi * i / (n - 1)
        x, z = r * math.cos(a), scale_m * 0.8 + r * 0.55 * math.sin(a)
        v.append([x, -thickness, z])
        v.append([x, +thickness, z])
    for i in range(n - 1):
        a0, a1 = n0 + 2 * i, n0 + 2 * (i + 1)
        f.append([a0, a0 + 1, a1 + 1, a1])
    return {"verts": v, "faces": f, "material": "garment_accent"}


def _round_glasses(scale_m: float) -> dict:
    """Round glasses: two thin rings side by side."""
    r = scale_m / 4.0
    verts, faces = [], []
    for x0 in (-r * 1.1, r * 1.1):
        base = len(verts)
        verts += [[x0 + r * math.cos(_TAU * i / 10), 0.0, r * math.sin(_TAU * i / 10)]
                  for i in range(10)]
        faces.append([base + i for i in range(10)])
    return {"verts": verts, "faces": faces, "material": "shoes"}


def _cloth_bag(scale_m: float) -> dict:
    """Cloth back bag: a flat box."""
    x, y, z = scale_m / 2.0, scale_m * 0.12, scale_m * 0.6
    verts = [[sx * x, sy * y, sz * z] for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
    # 3 of 6 faces were flipped (measured by hand, see the review report): the x=+x face ([4,5,7,6]), the y=-y face
    # ([0,1,5,4]) and the z=+z face ([1,3,7,5]) gave normals equal to the opposite face instead of opposite in sign.
    # Reverse the vertex order of exactly those three faces; the other three stay as they are since they were already right.
    faces = [[0, 1, 3, 2], [6, 7, 5, 4], [4, 5, 1, 0], [2, 3, 7, 6], [0, 2, 6, 4], [5, 7, 3, 1]]
    return {"verts": verts, "faces": faces, "material": "garment_main"}


BUILDERS = {
    "non-la": _non_la,
    "beak-headscarf": _beak_headscarf,
    "triangle-scarf": _triangle_scarf,
    "wicker-basket": _wicker_basket,
    "round-glasses": _round_glasses,
    "cloth-bag": _cloth_bag,
}


def build(name: str, scale_m: float) -> dict:
    fn = BUILDERS.get(name)
    if fn is None:
        raise ValueError(f"prop {name!r} has no builder function in props_geometry.BUILDERS yet")
    if scale_m <= 0:
        raise ValueError(f"scale_m must be positive, got {scale_m}")
    return fn(scale_m)

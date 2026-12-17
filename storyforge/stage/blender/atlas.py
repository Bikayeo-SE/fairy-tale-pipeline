"""Split material slots by texture-atlas COLUMN. PURE: no `bpy` import.

`build_scene.py` handles the Blender side (reading each face's UV, assigning `material_index`); the
decision of which face belongs to which slot lives here. Split out because `storyforge/stage/blender/`
cannot import `storyforge` (see the docstring at the top of `build_scene.py`), so a sibling module that
never touches `bpy` is the only way for the test suite to reach it.

WHY IT IS NEEDED: `build_scene` assigns palette colours by the NAME of the original material, matching
substrings against the slots `skin/hair/garment_main/garment_accent/shoes`. A real CC0 mesh (Kenney Mini
Characters) has EXACTLY ONE material named `colormap`, which matches no slot, so the whole character comes
out in ONE fallback colour and the story's `spot_color` has no effect. Measured in Step 1 of the GPU
checklist, 2026-09-28.

ATLAS STRUCTURE (measured on `assets/cast/base/Textures/colormap.png`, 512x512): a grid of colour cells,
where each COLUMN is a BAND of one colour family and the row is the shade. So the pixel colour is NOT a
discrete label: sampling the character gives 49 different values for `body-mesh` alone, because of the
shading baked into the cells. But the COLUMN INDEX is discrete and clean:

    head-mesh  column 0  174 faces  #86868D  -> hair
    head-mesh  column 6  124 faces  #CB9F89  -> face skin
    body-mesh  column 3   36 faces  #CBD0E1  -> shoes
    body-mesh  column 4   50 faces  #EDEDF4  -> light trim
    body-mesh  column 5  268 faces  #A9B1DD  -> main garment
    body-mesh  column 6   61 faces  #CA9E89  -> arm/leg skin
    body-mesh  column 7  163 faces  #CDAED6  -> trousers

Seven columns, matching the project's five slots exactly. So the mapping is DECLARED in the cast config by
column index, and this module only quantises and looks up: no guessing colours, no clustering.

WHY NOT cluster by colour: the colour families genuinely overlap. Light skin `#EFCEB5` is 66 away from
skin `#D4A289` in RGB, but only 75 from near-white `#F1F1F7`: the boundary is so thin that another mesh on
the same atlas could fall on the wrong side with nothing to flag it. A column index has no boundary to
fall on the wrong side of.
"""


class AtlasError(Exception):
    """Invalid atlas spec: a configuration error, not a mesh error."""


def column_index(u: float, grid: int) -> int:
    """Atlas column index of a coordinate u, clamped to [0, grid-1].

    Clamped rather than raising: u == 1.0 (the right edge of the atlas, valid) would give `grid` without
    the clamp. A UV outside [0,1] makes the atlas repeat, and clamping is the nearest reading; `assign_slots`
    still reports an undeclared column if it is unknown.
    """
    if grid <= 0:
        raise AtlasError(f"grid must be > 0, got {grid}")
    return min(grid - 1, max(0, int(u * grid)))


def assign_slots(
    u_centers: list[float],
    grid: int,
    column_slots: dict[int, str],
) -> tuple[list[str | None], dict[int, int]]:
    """`(slot name per face, None if the column is undeclared; {undeclared column: face count})`.

    `u_centers` is the u coordinate of each face's CENTRE (the mean u of its loops). The centre is used
    rather than one vertex: a vertex lying exactly on the border between two columns would randomly fall
    into the neighbouring column, while the centre of a face inside a cell always belongs to that cell.

    Undeclared columns are returned together with the NUMBER OF FACES so `build_scene` can print a warning
    with weight: an unknown column with 2 faces is a detail that can be ignored, with 268 faces it means
    the whole garment has the wrong colour.
    """
    if not column_slots:
        raise AtlasError("column_slots is empty: with no column declared no slot can be split")
    # Normalise the keys to int RIGHT HERE, without trusting the caller: JSON has no numeric keys, so a plan
    # that went through `json.dumps` becomes `{"5": "garment_main"}`. `build_scene.py` reads the plan with
    # its own `json.loads` (not through `plan.from_json`), so it receives exactly that string form, and
    # `column_slots.get(5)` on a string-keyed dict returns None for EVERY column, i.e. "no column declared"
    # while the config declares them all. Hit for real on 2026-09-28: all 7 columns reported undeclared, the
    # mesh came out in one fallback colour exactly as before the feature existed: a perfectly silent bug,
    # because the path still "succeeds".
    try:
        column_slots = {int(k): v for k, v in column_slots.items()}
    except (TypeError, ValueError) as e:
        raise AtlasError(f"column_slots keys must be column numbers: {sorted(column_slots)!r}") from e
    slots: list[str | None] = []
    undeclared: dict[int, int] = {}
    for u in u_centers:
        c = column_index(u, grid)
        slot = column_slots.get(c)
        slots.append(slot)
        if slot is None:
            undeclared[c] = undeclared.get(c, 0) + 1
    return slots, undeclared


# ---------------------------------------------------------------- CELL grid (column x row), D-052
#
# The REAL Kenney atlas is 16 vertical bands x 4 horizontal strips (512x512, 32 px bands, 128 px strips; each
# colour family is two adjacent bands). The "8 column" grid above only happens to split `character-female-a`,
# and even there it is partly WRONG: its columns 5 and 7 merge the garment/trousers strip (row 2) with the
# SKIN strip (row 3), so 86 faces of leg skin get painted in the garment/trousers colour. With
# `female-b`/`female-c` it breaks completely (the purple skirt and the arm skin share one "column").
# Splitting by CELL makes every label one colour family at one shade: as clean as a column index, with
# nothing merged.


def cell_index(u: float, v: float, cols: int, rows: int) -> tuple[int, int]:
    """Cell `(column, row counted from the TOP of the image)` of a UV coordinate, clamped to the grid.

    Blender UV has v = 0 at the BOTTOM of the image; rows are counted from the top to match how a person
    reads the cells when opening the image.
    """
    if cols <= 0 or rows <= 0:
        raise AtlasError(f"the grid must be positive, got {cols}x{rows}")
    return min(cols - 1, max(0, int(u * cols))), min(rows - 1, max(0, int((1.0 - v) * rows)))


def cell_key(k) -> tuple[int, int]:
    """Normalise a cell key to `(column, row)`: accepts "c,r" (YAML/JSON), [c, r] or (c, r).

    Normalised RIGHT HERE rather than trusting the caller: the same "JSON has no numeric keys" lesson as
    `assign_slots`.
    """
    try:
        if isinstance(k, str):
            c, r = (int(x) for x in k.split(","))
        else:
            c, r = (int(x) for x in k)
    except (TypeError, ValueError) as e:
        raise AtlasError(f"a cell key must look like \"column,row\", got {k!r}") from e
    return c, r


def assign_cell_slots(
    uv_centers: list[tuple[float, float]],
    cols: int,
    rows: int,
    cell_slots: dict,
) -> tuple[list[str | None], dict[tuple[int, int], int]]:
    """Like `assign_slots` but per CELL: `(slot per face, None if the cell is undeclared; {undeclared cell: face count})`.

    `uv_centers` is the (u, v) of each face's CENTRE, for the same reason `assign_slots` uses centres.
    """
    if not cell_slots:
        raise AtlasError("cell_slots is empty: with no cell declared no slot can be split")
    table = {cell_key(k): v for k, v in cell_slots.items()}
    outside = sorted(k for k in table if not (0 <= k[0] < cols and 0 <= k[1] < rows))
    if outside:
        raise AtlasError(f"cells {outside} are outside the {cols}x{rows} grid")
    slots: list[str | None] = []
    undeclared: dict[tuple[int, int], int] = {}
    for u, v in uv_centers:
        c = cell_index(u, v, cols, rows)
        slot = table.get(c)
        slots.append(slot)
        if slot is None:
            undeclared[c] = undeclared.get(c, 0) + 1
    return slots, undeclared

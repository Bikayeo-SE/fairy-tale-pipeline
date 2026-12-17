"""Splitting material slots by atlas column (storyforge/stage/blender/atlas.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import atlas

# The REAL mapping of assets/cast/base/child_girl.glb, measured in Step 1 on 2026-09-28.
COLUMN_SLOTS = {0: "hair", 3: "shoes", 4: "garment_accent", 5: "garment_main", 6: "skin", 7: "garment_accent"}


def test_columns_divide_evenly_and_clamp_at_both_ends():
    assert atlas.column_index(0.0, 8) == 0
    assert atlas.column_index(0.124, 8) == 0
    assert atlas.column_index(0.126, 8) == 1
    assert atlas.column_index(0.69, 8) == 5
    # u == 1.0 is the right edge of the atlas, VALID: without the clamp it would give 8, an index outside the array.
    assert atlas.column_index(1.0, 8) == 7
    # A UV outside [0,1]: the atlas repeats; clamping is the nearest reading, it does not raise.
    assert atlas.column_index(-0.3, 8) == 0
    assert atlas.column_index(1.7, 8) == 7


def test_non_positive_grid_raises():
    with pytest.raises(atlas.AtlasError, match="grid"):
        atlas.column_index(0.5, 0)


def test_assigns_slots_by_real_column():
    """Six faces, each in the middle of a declared column: each must get exactly that column's slot."""
    centers = [(c + 0.5) / 8 for c in (0, 3, 4, 5, 6, 7)]
    slots, undeclared = atlas.assign_slots(centers, 8, COLUMN_SLOTS)
    assert slots == ["hair", "shoes", "garment_accent", "garment_main", "skin", "garment_accent"]
    assert undeclared == {}


def test_undeclared_column_returns_none_and_counts_faces():
    """An unknown column must count the NUMBER OF FACES: 2 faces is a detail that can be ignored, 268 faces is a whole garment in the wrong colour."""
    u = [1.5 / 8] * 2 + [2.5 / 8] * 268 + [5.5 / 8]
    slots, undeclared = atlas.assign_slots(u, 8, COLUMN_SLOTS)
    assert slots[-1] == "garment_main"
    assert slots[0] is None and slots[2] is None
    assert undeclared == {1: 2, 2: 268}


def test_empty_column_slots_raises():
    with pytest.raises(atlas.AtlasError, match="empty"):
        atlas.assign_slots([0.5], 8, {})


def test_uses_the_face_centre_not_a_vertex():
    """A face centre inside a cell belongs to that cell; a VERTEX exactly on the border of two columns falls randomly.

    This constraint is the reason `assign_slots` takes the u of the CENTRE. A face spanning from the 4/8
    border to the 5/8 border has centre 4.5/8, so column 4, even though both its vertices lie exactly on
    column borders.
    """
    left_edge, right_edge = 4 / 8, 5 / 8
    centre = (left_edge + right_edge) / 2
    assert atlas.column_index(centre, 8) == 4
    # The two vertices on the borders fall into two DIFFERENT columns: that is what must be avoided.
    assert atlas.column_index(left_edge, 8) != atlas.column_index(right_edge, 8)


def test_output_face_count_equals_input_face_count():
    u = [i / 100 for i in range(100)]
    slots, _ = atlas.assign_slots(u, 8, COLUMN_SLOTS)
    assert len(slots) == 100


def test_string_keys_from_json_can_still_be_looked_up():
    """JSON has no numeric keys: a plan passed through `json.dumps` becomes `{"5": ...}`.

    `build_scene.py` reads the plan with its own `json.loads` (not through `plan.from_json`), so it receives
    exactly that string form. Without normalisation, looking up `column_slots.get(5)` returns None for EVERY
    column: "no column declared" while the config declares them all, and the mesh comes out in one fallback
    colour exactly as before the feature existed. Hit for real on 2026-09-28.
    """
    as_json = {str(k): v for k, v in COLUMN_SLOTS.items()}
    slots, undeclared = atlas.assign_slots([(c + 0.5) / 8 for c in (0, 5, 6)], 8, as_json)
    assert slots == ["hair", "garment_main", "skin"]
    assert undeclared == {}


def test_non_numeric_key_raises():
    with pytest.raises(atlas.AtlasError, match="column numbers"):
        atlas.assign_slots([0.5], 8, {"right-hand": "skin"})


# ---------------------------------------------------------------- CELL grid (D-052)


def test_cell_counts_rows_from_the_top_of_the_image():
    """Blender UV has v = 0 at the BOTTOM of the image; rows are counted from the TOP: the skin strip of the Kenney atlas is row 3."""
    assert atlas.cell_index(0.97, 0.10, 16, 4) == (15, 3)
    assert atlas.cell_index(0.97, 0.30, 16, 4) == (15, 2)
    assert atlas.cell_index(1.0, 0.0, 16, 4) == (15, 3)


def test_cell_separates_two_strips_that_the_old_column_merged():
    """The original bug: "column 7" of the 8-column grid = bands 14-15, merging the PURPLE skirt (row 2) with the ARM skin (row 3)."""
    skirt, arm = (0.97, 0.30), (0.97, 0.10)
    column_slots, _ = atlas.assign_slots([skirt[0], arm[0]], 8, {7: "garment_accent"})
    assert column_slots[0] == column_slots[1]
    cell_slots, undeclared = atlas.assign_cell_slots([skirt, arm], 16, 4, {"15,2": "garment_accent", "15,3": "skin"})
    assert cell_slots == ["garment_accent", "skin"] and undeclared == {}


def test_undeclared_cell_returns_none_and_counts_faces():
    slots, undeclared = atlas.assign_cell_slots([(0.97, 0.10), (0.03, 0.10), (0.03, 0.10)], 16, 4, {"15,3": "skin"})
    assert slots == ["skin", None, None]
    assert undeclared == {(0, 3): 2}


def test_cell_key_accepts_every_form_from_yaml_and_json():
    assert atlas.cell_key("15,3") == atlas.cell_key([15, 3]) == atlas.cell_key((15, 3)) == (15, 3)
    with pytest.raises(atlas.AtlasError, match="column,row"):
        atlas.cell_key("15")


def test_cell_outside_the_grid_raises():
    with pytest.raises(atlas.AtlasError, match="outside"):
        atlas.assign_cell_slots([(0.5, 0.5)], 16, 4, {"16,0": "skin"})

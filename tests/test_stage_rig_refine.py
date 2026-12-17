"""Refining a coarse rig (storyforge/stage/blender/rig_refine.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import rig_refine

# The REAL rig of assets/cast/base/child_girl.glb (Kenney Mini Characters), measured in Step 1 of the GPU
# checklist on 2026-09-28. Seven bones, one bone per limb.
COARSE_RIG = frozenset({"root", "leg-left", "leg-right", "torso", "arm-left", "arm-right", "head"})

BONES = {
    "root": "root", "head": "head", "back": "torso",
    "foot_r": "foot-right", "foot_l": "foot-left",
    "hand_r": "hand-right", "hand_l": "hand-left",
}
REFINE = {
    "foot_r": {"parent": "leg-right", "at": "min_z"},
    "foot_l": {"parent": "leg-left", "at": "min_z"},
    "hand_r": {"parent": "arm-right", "at": "min_z"},
    "hand_l": {"parent": "arm-left", "at": "min_z"},
}


def test_creates_all_four_bones_for_the_kenney_rig():
    plan = rig_refine.plan_bones(COARSE_RIG, BONES, REFINE)
    assert plan == [
        ("foot-right", "leg-right", "min_z"),
        ("foot-left", "leg-left", "min_z"),
        ("hand-right", "arm-right", "min_z"),
        ("hand-left", "arm-left", "min_z"),
    ]


def test_does_not_create_a_bone_that_really_exists():
    """IDEMPOTENT: moving to a finer-rigged mesh must make `refine_bones` a no-op by itself.

    Otherwise the refinement step would create a bone with the SAME NAME as a real bone of the mesh: Blender
    renames it to `foot-right.001`, `bones.foot_r` still points at `foot-right` (the real bone), and the
    measurement quietly measures the mesh's own bone rather than the one we just created. No error is raised.
    """
    fine_rig = COARSE_RIG | {"foot-right", "foot-left", "hand-right", "hand-left"}
    assert rig_refine.plan_bones(fine_rig, BONES, REFINE) == []


def test_partly_fine_rig_creates_the_missing_part():
    rig = COARSE_RIG | {"foot-right", "hand-right"}
    assert rig_refine.plan_bones(rig, BONES, REFINE) == [
        ("foot-left", "leg-left", "min_z"),
        ("hand-left", "arm-left", "min_z"),
    ]


def test_missing_bones_declaration_raises():
    """`refine_bones` declares a slot that `bones` does not declare: no way to know the name of the new bone."""
    with pytest.raises(rig_refine.RigRefineError, match="bones does not declare"):
        rig_refine.plan_bones(COARSE_RIG, {"root": "root"}, {"foot_r": {"parent": "leg-right"}})


def test_nonexistent_parent_bone_raises():
    """HARD BLOCK: a misspelled parent bone name must raise, not create a bone hanging at the origin.

    If a wrong parent were let through silently the new bone would fall back to the armature origin:
    `foot_slide_px` would measure a fixed point and read 0.000, i.e. pass the threshold completely falsely.
    """
    with pytest.raises(rig_refine.RigRefineError, match="is not in the armature"):
        rig_refine.plan_bones(COARSE_RIG, BONES, {"foot_r": {"parent": "leg-rihgt"}})


def test_multi_level_chain_can_be_created():
    """A bone created first becomes the parent of a bone created later: the declaration order in `refine` is kept."""
    bones = {"foot_r": "foot-right", "toe_r": "toe-right"}
    refine = {
        "foot_r": {"parent": "leg-right", "at": "min_z"},
        "toe_r": {"parent": "foot-right", "at": "min_z"},
    }
    assert rig_refine.plan_bones(COARSE_RIG, bones, refine) == [
        ("foot-right", "leg-right", "min_z"),
        ("toe-right", "foot-right", "min_z"),
    ]


def test_parent_and_child_with_the_same_name_raises():
    """A slot created later takes ITSELF as parent: a real typo when copy-pasting a refine slot.

    Only reachable when that name is a bone that WILL BE CREATED: if it is a real bone the idempotent branch
    blocks it first (nothing to create), and if it exists nowhere the "parent does not exist" branch blocks it
    first.
    """
    bones = {"foot_r": "foot-right", "toe_r": "foot-right"}
    refine = {
        "foot_r": {"parent": "leg-right", "at": "min_z"},
        "toe_r": {"parent": "foot-right", "at": "min_z"},
    }
    with pytest.raises(rig_refine.RigRefineError, match="a loop"):
        rig_refine.plan_bones(COARSE_RIG, bones, refine)


def test_empty_refine_does_nothing():
    assert rig_refine.plan_bones(COARSE_RIG, BONES, {}) == []


def test_unknown_rule_raises():
    """An unknown `at` must raise at the planning layer, not leave build_scene to pick some rule at random."""
    with pytest.raises(rig_refine.RigRefineError, match="rule"):
        rig_refine.plan_bones(COARSE_RIG, BONES, {"foot_r": {"parent": "leg-right", "at": "max_y"}})


def test_missing_parent_raises():
    with pytest.raises(rig_refine.RigRefineError, match="parent"):
        rig_refine.plan_bones(COARSE_RIG, BONES, {"foot_r": {"at": "min_z"}})


def test_old_string_form_raises():
    """The old form `foot_r: leg-right` (a string) must raise clearly, not be silently misunderstood."""
    with pytest.raises(rig_refine.RigRefineError, match="parent"):
        rig_refine.plan_bones(COARSE_RIG, BONES, {"foot_r": "leg-right"})


# --- reinherit_parents: junk objects packed into the .glb ----------------------------------------------

# The REAL structure of assets/cast/base/child_girl.glb, measured 2026-09-28.
GLB_KENNEY = [
    ("character-female-a", None),
    ("body-mesh", "character-female-a"),
    ("head-mesh", "character-female-a"),
    ("Icosphere", None),
]


def test_catches_the_kenney_icosphere():
    """The real case: the 2 m sphere made the height measurement read 2.0 instead of 0.7755, so the character shrank wrongly by a factor of 2.6."""
    assert rig_refine.reinherit_parents(GLB_KENNEY, "character-female-a") == ["Icosphere"]


def test_removes_nothing_when_the_file_is_clean():
    clean = [o for o in GLB_KENNEY if o[0] != "Icosphere"]
    assert rig_refine.reinherit_parents(clean, "character-female-a") == []


def test_multi_level_descendants_still_belong_to_the_character():
    """A mesh that is a child of a mesh that is a child of the armature STILL belongs to the character: it must not be removed."""
    targets = [
        ("arm", "character-female-a"),
        ("character-female-a", None),
        ("hand", "arm"),        # grandchild
        ("finger", "hand"),     # great-grandchild
        ("Cube", None),
    ]
    assert rig_refine.reinherit_parents(targets, "character-female-a") == ["Cube"]


def test_declaration_order_does_not_matter():
    """glTF does not guarantee a parent comes before its child: reversing the list must give the same result."""
    targets = [
        ("great_grandchild", "grandchild"), ("grandchild", "child"), ("child", "arm"), ("arm", None), ("junk", None),
    ]
    assert rig_refine.reinherit_parents(targets, "arm") == ["junk"]
    assert rig_refine.reinherit_parents(list(reversed(targets)), "arm") == ["junk"]


def test_armature_missing_from_the_list_removes_everything():
    """If the armature cannot be found, everything is "not belonging": build_scene must handle this case, not
    silently remove the whole character."""
    assert rig_refine.reinherit_parents(GLB_KENNEY, "does-not-exist") == [
        "character-female-a", "body-mesh", "head-mesh", "Icosphere",
    ]

"""Loose-block rig to armature plan (storyforge/stage/blender/object_rig.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import object_rig

# The REAL object tree of animal-fox.glb (Kenney Cube Pets 2.0), measured 2026-09-29.
FOX = [
    ("animal-fox", None),
    ("root", "animal-fox"),
    ("body", "root"),
    ("tail", "body"),
    ("leg-back-left", "root"),
    ("leg-back-right", "root"),
    ("leg-front-left", "root"),
    ("leg-front-right", "root"),
]
FEET = {"leg-front-right": "foot-front-right", "leg-front-left": "foot-front-left"}


def test_tree_under_root_becomes_bones_parent_before_child():
    bones, _ = object_rig.plan_bones(FOX, "root", FEET)
    names = [n for n, _ in bones]
    assert names[0] == "root" and dict(bones)["root"] is None
    assert dict(bones)["tail"] == "body"
    assert names.index("body") < names.index("tail")
    assert "animal-fox" not in names  # the outermost wrapper Empty does not become a bone


def test_creates_foot_bones_for_declared_legs():
    _, feet_bones = object_rig.plan_bones(FOX, "root", FEET)
    assert feet_bones == [("leg-front-left", "foot-front-left"), ("leg-front-right", "foot-front-right")]


def test_misnamed_declared_leg_raises():
    with pytest.raises(object_rig.ObjectRigError, match="not in the tree"):
        object_rig.plan_bones(FOX, "root", {"leg-front-rigth": "foot-front-right"})


def test_missing_root_raises():
    with pytest.raises(object_rig.ObjectRigError, match="is not in the import"):
        object_rig.plan_bones(FOX, "armature", {})


def test_foot_bone_name_clashing_with_an_object_raises():
    with pytest.raises(object_rig.ObjectRigError, match="clash with"):
        object_rig.plan_bones(FOX, "root", {"leg-front-right": "body"})

"""Native names of glTF actions (storyforge/stage/blender/action_names.py), runnable outside Blender."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
import action_names


def test_second_gltf_character_finds_its_own_idle():
    """The real case of 2026-09-28, tier-B scene 3: `ba` imported first and took `idle`, `little-red` got `idle.001`."""
    mapping = action_names.by_native_name(["idle.001", "walk.001", "emote-yes.001", "static.001"])
    assert mapping["idle"] == "idle.001"
    assert mapping["walk"] == "walk.001"
    assert mapping["emote-yes"] == "emote-yes.001"


def test_first_character_keeps_names_unchanged():
    assert action_names.by_native_name(["idle", "walk"]) == {"idle": "idle", "walk": "walk"}


def test_file_carrying_both_name_and_suffixed_name_keeps_them_verbatim():
    """`walk` and `walk.001` are two REAL clips in the file: they must not be merged into one."""
    assert action_names.by_native_name(["walk", "walk.001"]) == {"walk": "walk", "walk.001": "walk.001"}


def test_strips_exactly_three_digits_only():
    """`talk.v2` and `clip.12` are not Blender de-duplication suffixes."""
    mapping = action_names.by_native_name(["talk.v2", "clip.12", "a.1234"])
    assert mapping == {"talk.v2": "talk.v2", "clip.12": "clip.12", "a.1234": "a.1234"}


def test_two_suffixed_names_with_the_same_stem_raise():
    with pytest.raises(action_names.ActionNameError, match="map to the same native name"):
        action_names.by_native_name(["idle.001", "idle.002"])

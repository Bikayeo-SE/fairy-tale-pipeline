"""cast: assemble characters from a CC0 archetype + story palette + accessories."""

import pytest
from pydantic import ValidationError

from storyforge.core.config import ArchetypeConfig, ConfigError, load_archetype
from storyforge.stage import cast


def _palette():
    from storyforge.core.config import load_style
    return load_style().gems("gems-cutout").palette("warm-ochre")


def test_loads_archetype():
    a = load_archetype("child_girl")
    assert a.mesh.endswith(".glb")
    assert a.height_m > 0
    assert "head" in a.slots and "hand_r" in a.slots
    assert "walk" in a.clips and "idle" in a.clips


def test_missing_archetype_raises():
    with pytest.raises(ConfigError):
        load_archetype("does-not-exist")


def test_assembled_character_takes_colours_from_the_palette():
    p = _palette()
    spec = cast.resolve_cast("little-red", "child_girl", {"garment_main": 1}, ["wicker-basket"], p)
    assert spec.char == "little-red"
    assert spec.materials["garment_main"] == p.colors[1]
    # a slot not named must still have a colour, taken from the archetype defaults
    assert spec.materials["skin"].startswith("#")


def test_clip_actions_travel_with_the_spec():
    """The Blender script cannot read config/cast/*.yaml, so the clip mapping must travel with the spec."""
    spec = cast.resolve_cast("little-red", "child_girl", {}, [], _palette())
    assert spec.clip_actions["walk"] == load_archetype("child_girl").clips["walk"]


def test_bones_come_from_the_archetype():
    """measure_stage.py (Task 11) needs the REAL bone names of the mesh to measure; CastSpec must carry the archetype's
    whole `bones` table down, not guess (e.g. "RightFoot") like the first draft of the brief."""
    spec = cast.resolve_cast("little-red", "child_girl", {}, [], _palette())
    assert spec.bones == load_archetype("child_girl").bones
    assert spec.bones["foot_r"] and spec.bones["hand_r"]


def test_accessory_is_attached_to_the_right_slot():
    spec = cast.resolve_cast("little-red", "child_girl", {}, ["wicker-basket"], _palette())
    assert spec.accessories == [("wicker-basket", "hand_r")]


def test_accessory_geometry_scales_with_height():
    """Task 6: each accessory must carry its pre-built geometry (props_geometry.build), scaled by
    height_m x PROP_SCALE[slot] - not an absolute number of metres, so a child and an adult can both wear
    a conical hat without the hat being the same size."""
    from storyforge.stage import props_geometry as pg

    a = load_archetype("child_girl")
    spec = cast.resolve_cast("little-red", "child_girl", {}, ["wicker-basket"], _palette())
    assert spec.prop_meshes == [{
        "name": "wicker-basket",
        "slot": "hand_r",
        "mesh": pg.build("wicker-basket", a.height_m * cast.PROP_SCALE["hand_r"]),
    }]


def test_no_accessory_means_no_geometry():
    spec = cast.resolve_cast("little-red", "child_girl", {}, [], _palette())
    assert spec.prop_meshes == []


def test_unknown_accessory_is_rejected():
    with pytest.raises(ValueError, match="accessory"):
        cast.resolve_cast("little-red", "child_girl", {}, ["no-such-thing"], _palette())


def test_colour_index_out_of_range_is_rejected():
    p = _palette()
    with pytest.raises(ValueError, match="colour index"):
        cast.resolve_cast("little-red", "child_girl", {"garment_main": len(p.colors)}, [], p)


def test_unknown_material_slot_is_rejected():
    with pytest.raises(ValueError, match="material slot"):
        cast.resolve_cast("little-red", "child_girl", {"no-such-slot": 0}, [], _palette())


def test_archetype_missing_a_default_colour_is_rejected():
    """defaults must cover every slot listed in materials, otherwise the character falls into Blender's default
    grey in a slot nobody expected."""
    with pytest.raises(ValidationError, match="defaults is missing a colour"):
        ArchetypeConfig(
            mesh="child_girl.glb",
            height_m=1.2,
            bones={"root": "Hips"},
            materials=["skin", "hair"],
            defaults={"skin": "#E8C49A"},  # missing "hair"
            slots=["head"],
            clips={"idle": "Idle"},
        )


def test_non_positive_height_m_is_rejected():
    """build_scene.py computes scale = height_m / measured and then shrinks motion_root by that scale - height_m
    <= 0 gives scale <= 0 (an invisible or mirrored character) with no Blender error at all, because
    every scale value is "valid" to the engine. Block it right at the config layer, as StageConfig does with
    its own metre-size fields."""
    for bad in (0.0, -1.2):
        with pytest.raises(ValidationError, match="height_m"):
            ArchetypeConfig(
                mesh="child_girl.glb",
                height_m=bad,
                bones={"root": "Hips"},
                materials=["skin"],
                defaults={"skin": "#E8C49A"},
                slots=["head"],
                clips={"idle": "Idle"},
            )


def test_placeholder_archetype_carries_figure_and_actions():
    p = _palette()
    spec = cast.resolve_cast("dummy", "placeholder", {}, [], p)
    assert spec.mesh.startswith("builtin:")
    assert spec.figure is not None and spec.actions is not None
    assert spec.stride_m is not None and spec.stride_m > 0
    # the figure must match the archetype's declared height
    zs = [c for b in spec.figure["bones"] for c in (b["head"][2], b["tail"][2])]
    assert max(zs) == pytest.approx(spec.height_m)


def test_real_mesh_archetype_carries_no_figure():
    p = _palette()
    spec = cast.resolve_cast("little-red", "child_girl", {}, [], p)
    assert not spec.mesh.startswith("builtin:")
    assert spec.figure is None and spec.actions is None


def test_placeholder_declares_the_bones_measure_stage_needs():
    from storyforge.core.config import load_archetype

    bones = load_archetype("placeholder").bones
    assert "foot_r" in bones and "hand_r" in bones


def test_yaml_clips_match_figure_exactly():
    """One name off and `apply_clips` SystemExits midway on the GPU machine, not here."""
    from storyforge.core.config import load_archetype
    from storyforge.stage import figure

    assert set(load_archetype("placeholder").clips) == set(figure.CLIP_NAMES)


def test_builtin_fps_matches_render_fps():
    """`cast.BUILTIN_FPS` pre-bakes frames for the placeholder character's actions (figure.build_actions).

    If `style.yaml` changes `render.fps` and this constant does not follow, the action is still baked at the OLD fps while
    `apply_clips` (build_scene.py) derives the loop count (`repeat`) from the action's frame_range measured in
    SCENE frames (scene frames = the new render.fps) - the walk cycle would play too fast or too slow by exactly the ratio
    between the two fps (sliding feet), and no error/warning would appear because Blender treats every frame_range
    as "valid". This test is the direct guard for the invariant described by the comment next to BUILTIN_FPS."""
    from storyforge.core.config import load_style

    assert cast.BUILTIN_FPS == load_style().render.fps


def test_material_of_stays_within_the_placeholder_archetype_slots():
    """`figure_builder.build` assigns materials with `mats.get(b["material"]) or next(iter(mats.values()))`
    - if `figure.MATERIAL_OF` points to a slot the archetype does NOT declare in `materials`, that line
    silently substitutes an arbitrary colour (the first value in the dict) instead of raising, and a limb (arm,
    leg, hair...) would come out in the wrong colour with nobody knowing until it is spotted on the published video.
    This test needs no Blender - it only statically compares two plain-Python data tables."""
    from storyforge.core.config import load_archetype
    from storyforge.stage import figure

    assert set(figure.MATERIAL_OF.values()) <= set(load_archetype("placeholder").materials)


def test_defaults_hex_is_normalised_to_upper_case():
    """Hex codes in defaults must be normalised to upper case to avoid a mismatch with colours from the palette."""
    cfg = ArchetypeConfig(
        mesh="child_girl.glb",
        height_m=1.2,
        bones={"root": "Hips"},
        materials=["skin"],
        defaults={"skin": "#e8c49a"},  # lower case
        slots=["head"],
        clips={"idle": "Idle"},
    )
    # Verify the value was converted to upper case
    assert cfg.defaults["skin"] == "#E8C49A"


# --- map_gestures: logical talk gestures -> real bone names of the mesh ---------------------------------

# The REAL rig of assets/cast/base/child_girl.glb after refinement (Kenney Mini Characters + the bones generated
# by `refine_bones`), measured at Step 1 of the GPU checklist on 2026-09-28.
BONES_KENNEY = {
    "root": "root", "head": "head", "back": "torso",
    "upper_arm_r": "arm-right", "upper_arm_l": "arm-left", "torso": "torso",
    "hand_r": "hand-right", "hand_l": "hand-left",
    "foot_r": "foot-right", "foot_l": "foot-left",
}


def test_maps_all_four_gestures_for_the_kenney_rig():
    from storyforge.stage import figure

    ges, missing = cast.map_gestures(figure.TALK_GESTURES, BONES_KENNEY)
    assert len(ges) == len(figure.TALK_GESTURES)
    assert missing == set()
    assert ges[0] == {"arm-right": (-42.0, 0.0, 0.0), "hand-right": (-28.0, 0.0, 0.0)}
    assert ges[3] == {
        "arm-right": (-30.0, 0.0, 0.0),
        "arm-left": (-30.0, 0.0, 0.0),
        "torso": (-5.0, 0.0, 0.0),
    }


def test_real_config_and_TALK_GESTURES_agree():
    """Contract between the two sides: an archetype with `talk_gestures: build` must declare every bone
    `figure.TALK_GESTURES` needs, otherwise the gestures wither and only a log line says so.

    This is a JOINT-locking test, in the same spirit as the test comparing `figure.CLIP_NAMES` with
    `config/cast/placeholder.yaml`: change one side and forget the other and it goes red here.
    """
    from storyforge.stage import figure

    a = load_archetype("child_girl")
    assert a.talk_gestures == "build"
    _, missing = cast.map_gestures(figure.TALK_GESTURES, a.bones)
    assert missing == set(), f"config/cast/child_girl.yaml is missing bones for the talk gestures: {sorted(missing)}"


def test_undeclared_bone_is_skipped_and_reported():
    """A rig missing the wrist joint: drop that component, KEEP the shoulder part, and return the dropped name so the caller can warn.

    Skipping silently is what must be avoided - the arm amplitude shrinks while `wrist_std_ratio` still "passes" thanks to the
    shoulder bone, so nobody knows the gesture lost half its range.
    """
    bones = {k: v for k, v in BONES_KENNEY.items() if k not in ("hand_r", "hand_l")}
    ges, missing = cast.map_gestures(
        ({"upper_arm_r": (-42.0, 0.0, 0.0), "hand_r": (-28.0, 0.0, 0.0)},), bones
    )
    assert ges == [{"arm-right": (-42.0, 0.0, 0.0)}]
    assert missing == {"hand_r"}


def test_gesture_mapping_no_bone_is_DROPPED_entirely():
    """Do not return an empty dict: `build_talk_actions` pairs this list with talk_a..talk_d by ORDER,
    so an empty element would become an action with no gesture that still occupies a clip name."""
    ges, missing = cast.map_gestures(
        (
            {"upper_arm_r": (-42.0, 0.0, 0.0)},
            {"index_finger": (-10.0, 0.0, 0.0)},  # the rig has none
            {"upper_arm_l": (-38.0, 0.0, 0.0)},
        ),
        BONES_KENNEY,
    )
    assert ges == [{"arm-right": (-42.0, 0.0, 0.0)}, {"arm-left": (-38.0, 0.0, 0.0)}]
    assert missing == {"index_finger"}


def test_empty_bones_leave_no_gesture():
    from storyforge.stage import figure

    ges, missing = cast.map_gestures(figure.TALK_GESTURES, {})
    assert ges == []
    assert missing == {"upper_arm_r", "upper_arm_l", "hand_r", "hand_l", "torso"}


def test_two_logical_names_pointing_at_one_real_bone_merge():
    """`back` and `torso` both point to `torso` in the real config - the later component overwrites the earlier one
    on the SAME bone, without producing two keys."""
    ges, _ = cast.map_gestures(
        ({"torso": (-5.0, 0.0, 0.0), "back": (-9.0, 0.0, 0.0)},),
        {"torso": "torso", "back": "torso"},
    )
    assert list(ges[0]) == ["torso"]


def test_keeps_angles_and_order():
    angles = ({"upper_arm_r": (-1.5, 2.5, -3.5)},)
    ges, _ = cast.map_gestures(angles, BONES_KENNEY)
    assert ges[0]["arm-right"] == (-1.5, 2.5, -3.5)


def test_child_girl_uses_its_own_angle_table_about_Z():
    """D-050: the Kenney rig raises/lowers the arms about the local Z, so its own table must have a Z component in every arm
    gesture - falling back to the shared table (all X axis) makes the arms swing only forwards/backwards towards the camera, which does not read as speaking."""
    a = load_archetype("child_girl")
    assert len(a.gesture_angles) == 4
    ges, missing = cast.map_gestures(tuple(a.gesture_angles), a.bones)
    assert missing == set() and len(ges) == 4
    for g in ges:
        arms = {b: v for b, v in g.items() if b.startswith("arm-")}
        assert arms and all(abs(v[2]) >= 20.0 for v in arms.values())
    # Sign: idle lowers `arm-right` with a POSITIVE Z, so raising the right arm is a NEGATIVE Z (and the reverse for the left arm).
    assert ges[0]["arm-right"][2] < 0 and ges[2]["arm-left"][2] > 0


def _arche(**kw):
    base = {
        "mesh": "x.glb", "height_m": 1.2, "bones": BONES_KENNEY, "materials": ["skin"],
        "defaults": {"skin": "#FFFFFF"}, "slots": [], "clips": {}, "talk_gestures": "build",
    }
    base.update(kw)
    return ArchetypeConfig(**base)


def test_gesture_angles_must_have_4_gestures():
    with pytest.raises(ValueError, match="exactly 4 gestures"):
        _arche(gesture_angles=[{"upper_arm_r": (0, 0, -30)}] * 3)


def test_gesture_angles_unknown_bone_raises_instead_of_skipping():
    with pytest.raises(ValueError, match="not in bones"):
        _arche(gesture_angles=[{"upper_arm_rr": (0, 0, -30)}] + [{"upper_arm_r": (0, 0, -30)}] * 3)


def test_gesture_angles_need_talk_gestures_build():
    with pytest.raises(ValueError, match="talk_gestures: build"):
        _arche(talk_gestures=None, gesture_angles=[{"upper_arm_r": (0, 0, -30)}] * 4)


def test_atlas_cells_need_a_two_dimensional_grid():
    with pytest.raises(ValueError, match="atlas_cells needs atlas_grid"):
        _arche(talk_gestures=None, atlas_grid=16, atlas_cells={"15,3": "skin"})


def test_atlas_cells_and_columns_do_not_mix():
    with pytest.raises(ValueError, match="not both"):
        _arche(talk_gestures=None, atlas_grid=(16, 4), atlas_cells={"15,3": "skin"}, atlas_columns={7: "skin"})


def test_atlas_cell_outside_the_grid_raises():
    with pytest.raises(ValueError, match="outside the"):
        _arche(talk_gestures=None, atlas_grid=(16, 4), atlas_cells={"16,3": "skin"})


def test_cast_piston_stride_matches_the_blender_side_formula():
    """D-058: `cast.py` and `blender/piston_walk.stride_from` must give the same stride - cast cannot import
    the Blender module so it rewrites the formula itself; this test locks the two copies from drifting apart."""
    import sys
    from pathlib import Path

    from storyforge.core.config import PaletteDef

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storyforge" / "stage" / "blender"))
    import piston_walk

    pal = PaletteDef(key="t", name_vi="t", colors=["#A6462E", "#F2EAD8", "#1A1A1A", "#E8C49A", "#556B2F"])
    for archetype in ("child_girl", "elder_woman", "wolf"):
        a = load_archetype(archetype)
        assert a.stride_m is None and a.walk_piston is not None
        s = cast.resolve_cast("x", archetype, {}, [], pal)
        assert s.stride_m == pytest.approx(piston_walk.stride_from(a.walk_piston["amplitude"], a.height_m))


def test_wolf_is_a_loose_block_rig_and_walks_pace():
    """D-060: the wolf is a loose-block rig (Cube Pets) - object_rig declares all four feet; `bones` points to the names of the bones
    that WILL BE BUILT (an object name or an extra generated foot); the gait is PACE (both legs on the same side in phase) so
    the front and back legs on the same side do not collide."""
    a = load_archetype("wolf")
    feet = a.object_rig["feet"]
    assert set(feet) == {"leg-front-right", "leg-front-left", "leg-back-right", "leg-back-left"}
    will_be_built = {"root", "body", "tail", *feet, *feet.values()}
    assert set(a.bones.values()) <= will_be_built
    foot_phase = a.walk_piston["legs"]
    assert foot_phase["leg-front-right"] == foot_phase["leg-back-right"]
    assert foot_phase["leg-front-left"] == foot_phase["leg-back-left"]
    assert foot_phase["leg-front-right"] != foot_phase["leg-front-left"]
    assert a.mouth_decal.style == "below_nose"

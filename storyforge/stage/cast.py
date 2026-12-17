"""Assemble 3D characters: CC0 archetype + story palette + accessories -> `CastSpec`.

Makes no API calls. Characters are no longer AI-generated content, so the G1 character check moves
from "per story" to "once per archetype and per accessory" (spec §6.1).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from storyforge.core.config import ArchetypeConfig, PaletteDef, load_archetype
from storyforge.stage import props_geometry

# Accessory -> bone slot it attaches to. A new accessory needs one line here AND a mesh-building
# function in assets/cast/props/<name>.py (Phase 2). This table is the source of truth for the validator.
ACCESSORY_SLOTS: dict[str, str] = {
    "wicker-basket": "hand_r",
    "beak-headscarf": "head",
    "triangle-scarf": "head",
    "non-la": "head",
    "round-glasses": "head",
    "cloth-bag": "back",
}

# Props are sized by a RATIO of the character height (height_m), not by an absolute number of metres:
# a wicker basket in a child's hand must be smaller than the same basket in an adult's hand. Bone
# slot -> ratio; a slot missing here is one no accessory in ACCESSORY_SLOTS points to (every slot of
# ACCESSORY_SLOTS is present here; test_stage_props.py guards this).
PROP_SCALE: dict[str, float] = {
    "head": 0.18,
    "hand_r": 0.16,
    "hand_l": 0.16,
    "back": 0.22,
}

# A `mesh` with this prefix marks a PLACEHOLDER character built by storyforge/stage/figure.py, not a CC0 mesh file.
BUILTIN_PREFIX = "builtin:"
# FPS used to generate the placeholder character's actions (figure.build_actions) - MUST match
# style.render.fps because actions are baked in frames at this fps. If it differs, `apply_clips`
# (build_scene.py) derives the loop count (`repeat`) from the action's frame_range measured in SCENE
# frames (i.e. style.render.fps), so an action baked at another fps plays too fast or too slow by
# exactly that ratio (feet slide, and nothing raises an alarm). A test guards the match with
# style.yaml: test_stage_cast.py::test_builtin_fps_matches_render_fps.
BUILTIN_FPS = 25


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CastSpec:
    char: str
    archetype: str
    mesh: str  # file name in assets/cast/base/, or "builtin:<name>" for a placeholder character
    height_m: float
    materials: dict[str, str]  # material slot -> hex code
    accessories: list[tuple[str, str]]  # (accessory name, bone slot)
    prop_meshes: list[dict]  # prop geometry already built (props_geometry.build), in the same order as accessories
    clip_actions: dict[str, str]  # our clip name -> action name in the mesh file
    bones: dict[str, str]  # our bone name (root/head/hand_r/...) -> real bone name in the mesh file
    stride_m: float | None  # distance covered by one walk clip cycle, metres - None if the mesh is not yet measured
    refine_bones: dict[str, dict[str, str]]  # see ArchetypeConfig.refine_bones / rig_refine.py
    atlas_grid: int | tuple[int, int] | None  # number of columns, or [column, row] (D-052); None = match by name
    atlas_columns: dict[int, str]  # atlas column -> material slot; see blender/atlas.py
    # Talk gestures ALREADY MAPPED to the mesh's REAL bone names; empty = the mesh has its own talk actions.
    gestures: list[dict[str, tuple[float, float, float]]]
    figure: dict | None  # figure.build_figure(height_m) - only for builtin: meshes
    actions: dict | None  # figure.build_actions(height_m, fps) - only for builtin: meshes
    mouth_slot: str | None  # name of the bone the mouth block attaches to - None = the archetype has no mouth yet
    # Pre-drawn mouth of a glTF mesh: {mesh, grid, cell, shapes} - `shapes` is `figure.MOUTH_SHAPES` (ratios),
    # embedded here because build_scene.py cannot import storyforge. None = none. See blender/mouth_decal.py.
    mouth_decal: dict | None = None
    atlas_cells: dict[str, str] = field(default_factory=dict)  # "column,row" -> slot (D-052)
    half_width_m: float | None = None  # farthest sideways reach, metres at height_m - clamped into the frame (D-057)
    walk_piston: dict | None = None  # {amplitude, lift[, legs]} as a ratio of height - piston gait (D-058)
    object_rig: dict | None = None  # loose-block rig -> armature at import (D-060)


def map_gestures(
    gestures: tuple[dict[str, tuple[float, float, float]], ...],
    bones: dict[str, str],
) -> tuple[list[dict[str, tuple[float, float, float]]], set[str]]:
    """`(gestures renamed to the REAL bone names, set of logical bone names dropped)`.

    `gestures` is `ArchetypeConfig.gesture_angles` if the archetype declares one, otherwise
    `figure.TALK_GESTURES`. A separate table exists because the arm-swing axis belongs to EACH rig
    (D-050): the same angle about X swings sideways on the dummy rig but forwards/backwards towards
    the camera on the Kenney rig. `measure.WRIST_CALIB` (D-047) was measured on the shared table; the
    0.015 threshold is still the shared threshold, and a custom table must prove it clears it.

    `bones` is `ArchetypeConfig.bones` (logical name -> real bone name in the mesh file).

    SKIPS rather than raises when `bones` does not declare a logical bone: a raw CC0 rig missing joints
    is common - Kenney Mini Characters has no wrist joint that deforms the mesh (the hand sits inside
    the `arm-*` block), so the `hand_r`/`hand_l` part of a gesture has no bone to apply to. The gesture
    still reads through the shoulder bone, just with a smaller amplitude than designed. The caller
    WARNS with the returned set - skipping silently would shrink the arm amplitude while
    `wrist_std_ratio` still "passes" thanks to the shoulder bone, and nobody would know the gesture
    had lost half its range.

    A gesture that NO bone maps is dropped from the list entirely instead of returned as an empty dict:
    `build_talk_actions` pairs this list with `talk_a`..`talk_d` by ORDER, so an empty element would
    become an action with no gesture that still occupies a clip name.
    """
    result: list[dict[str, tuple[float, float, float]]] = []
    missing: set[str] = set()
    for g in gestures:
        mapped: dict[str, tuple[float, float, float]] = {}
        for logical, angles in g.items():
            real = bones.get(logical)
            if real is None:
                missing.add(logical)
                continue
            mapped[real] = tuple(angles)
        if mapped:
            result.append(mapped)
    return result, missing


def resolve_cast(
    char_id: str, archetype: str, palette_idx: dict[str, int], accessories: list[str], palette: PaletteDef
) -> CastSpec:
    """Resolve archetype + colour indices + accessories into a complete `CastSpec`, with nothing left to look up later.

    `palette_idx` maps material slot -> INDEX into `palette.colors`. `PaletteDef` is just a list of
    5-6 hex codes with no name key per colour, so an index is the only way to point at a colour while
    still letting the per-story palette rotation do its job. A slot not named takes the archetype's
    `defaults` - a character always has a colour for every slot and never falls back to Blender's
    default grey.
    """
    a: ArchetypeConfig = load_archetype(archetype)
    mats = dict(a.defaults)
    for slot, i in palette_idx.items():
        if slot not in a.materials:
            raise ValueError(f"{char_id}: material slot {slot!r} does not exist in archetype {archetype!r}")
        if not 0 <= i < len(palette.colors):
            raise ValueError(
                f"{char_id}: colour index {i} is outside palette {palette.key!r} (which has {len(palette.colors)} colours)"
            )
        mats[slot] = palette.colors[i]
    accs: list[tuple[str, str]] = []
    props: list[dict] = []
    for name in accessories:
        slot = ACCESSORY_SLOTS.get(name)
        if slot is None:
            raise ValueError(f"{char_id}: accessory {name!r} is not in ACCESSORY_SLOTS yet")
        if slot not in a.slots:
            raise ValueError(f"{char_id}: archetype {archetype!r} has no slot {slot!r} for {name!r}")
        if slot not in a.bones:
            # `slots` declares which slots can take an accessory, but if `bones` has no real bone name
            # for that slot Python gets through unharmed while Blender dies midway (SystemExit) looking
            # for a bone that does not exist - catch it here, cheaper than tens of minutes of rendering.
            raise ValueError(
                f"{char_id}: archetype {archetype!r} has slot {slot!r} for {name!r} but is missing "
                f"bone {slot!r} in bones:"
            )
        accs.append((name, slot))
        # Geometry is built RIGHT HERE (not deferred to Blender) - deterministic, 0 USD, and measurable
        # in tests without Blender (see the props_geometry.py docstring). Scale is PROP_SCALE[slot] x
        # character height (resolution 4 of the brief): a prop in a child's hand must be smaller than in an adult's.
        ratio = PROP_SCALE.get(slot)
        if ratio is None:
            raise ValueError(f"{char_id}: slot {slot!r} (accessory {name!r}) has no ratio in PROP_SCALE yet")
        mesh = props_geometry.build(name, a.height_m * ratio)
        props.append({"name": name, "slot": slot, "mesh": mesh})

    fig = acts = None
    stride = a.stride_m
    if a.walk_piston is not None:
        # Piston gait: stride is EXACTLY ITS DEFINITION, not measured (D-058). Same formula as on the Blender side.
        stride = 4.0 * a.walk_piston["amplitude"] * a.height_m

    # Talk gestures: map the LOGICAL bone names of `gesture_angles` (or `figure.TALK_GESTURES`) to the
    # mesh's REAL bone names via `bones`. Done here (plain Python, with config) rather than in Blender:
    # `build_scene.py` cannot import `storyforge`, so it only receives the already-resolved list - see
    # CLAUDE.md "Everything Blender needs must be in scene_plan.json".
    gestures: list[dict[str, tuple[float, float, float]]] = []
    if a.talk_gestures == "build":
        from storyforge.stage import figure as fig_mod

        # The archetype's own table if it has one (the arm-swing axis belongs to each rig, D-050), else the shared table.
        table = tuple(a.gesture_angles) or fig_mod.TALK_GESTURES
        gestures, missing = map_gestures(table, a.bones)
        if missing:
            # Do not raise: a raw rig missing joints is common (Kenney Mini has no deforming wrist),
            # and the gesture still reads through the shoulder bone. But it must be SAID, because a
            # smaller arm amplitude is what `wrist_std_ratio` scores.
            log.warning(
                "%s: talk gesture skips bones %s (not in `bones` of archetype %s) - "
                "arm amplitude will be smaller than designed",
                char_id, sorted(missing), archetype,
            )
    if a.mesh.startswith(BUILTIN_PREFIX):
        # Placeholder character: there is no mesh file to measure, `figure.py` BUILDS the skeleton/actions
        # in code and knows the stride up front - `stride_m` in the YAML is always null for this case (see
        # config/cast/placeholder.yaml); take it straight from the `walk` action just generated instead of reading it.
        from storyforge.stage import figure as fig_mod

        fig = fig_mod.build_figure(a.height_m)
        acts = fig_mod.build_actions(a.height_m, BUILTIN_FPS)
        stride = acts["walk"]["stride_m"]

    mouth = None
    if a.mouth_decal is not None:
        from storyforge.stage import figure as fig_mod

        mouth = {
            "mesh": a.mouth_decal.mesh, "grid": list(a.mouth_decal.grid), "cell": list(a.mouth_decal.cell),
            "style": a.mouth_decal.style,
            "shapes": {k: list(v) for k, v in fig_mod.MOUTH_SHAPES.items()},
        }

    return CastSpec(
        char_id, archetype, a.mesh, a.height_m, mats, accs, props, dict(a.clips), dict(a.bones),
        stride, dict(a.refine_bones), a.atlas_grid, dict(a.atlas_columns), gestures,
        fig, acts, a.mouth_slot, mouth, dict(a.atlas_cells), a.half_width_m,
        dict(a.walk_piston) if a.walk_piston else None,
        dict(a.object_rig) if a.object_rig else None,
    )

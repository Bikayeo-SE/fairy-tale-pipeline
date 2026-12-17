"""Measure `stride_m`: the distance the character travels in ONE cycle of the `walk` clip, in metres, at `height_m`.

    blender -b --factory-startup -P storyforge/stage/blender/measure_stride.py -- <plan> <assets> <out_dir>

The same three-argument shape as `build_scene.py`/`measure_stage.py` so `import build_scene` can reuse that
very module (it re-reads these three arguments from `sys.argv`). Writes `stride.json` into `<out_dir>`.

WHY NOT TYPE A NUMBER BY HAND: CLAUDE.md says it outright: "The stride must be derived from the geometry of
the clip itself; typing a number by hand makes the feet slide". `stride_m` decides `ClipRef.cycles` (how many
walk cycles must play in one walking segment), so however wrong it is, the feet skate by exactly that much.

WHY NOT READ THE TRANSLATION OF THE `root` BONE: the `walk` clip of a CC0 mesh (Kenney Mini Characters) is
an IN-PLACE animation. Measured 2026-09-28, the root bone stays at exactly (0, 0, 0) at the start, middle and
end of the cycle; it only bobs, it does not travel forward. There is no translation to read.

HOW IT IS MEASURED: `stance.stride_length`: step = the LARGEST separation between the two feet along the walk
axis over the whole cycle, stride = 2 x step. See the docstring of that function for why NOT
`pinning.root_positions` (it picks the stance foot as "the lower foot", wrong when the clip has a phase where
both feet leave the floor, which measured 0.017 m) and why NOT `stance.contact_runs` (the 2 cm ground-contact
tolerance does not suit a clip with high foot lift, which measured 0.069 m).

The CROSS-CHECK is printed too: `stride / cycle_duration` must be roughly the project's
`plan.WALK_SPEED_MPS`. The two numbers are independent, so agreement is strong evidence; a large mismatch
suggests the wrong clip was measured or the clip is not a normal gait.

NORMALISING TO `height_m`: the mesh has its own native height (Kenney: 0.7755 m) while the stage is in real
metres according to the declared `height_m` (1.20 m), and `build_scene` scales the character by exactly that
ratio. The stride must be multiplied by the same ratio, or it is the stride of a character 0.78 m tall.
"""

import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))

_argv = sys.argv[sys.argv.index("--") + 1:]
OUT_JSON = Path(_argv[2]) / "stride.json"


def main():
    import build_scene  # must be imported AFTER the sys.path insert above; `build()` does not run on import
    import stance

    plan = build_scene.PLAN
    cp = plan["cast"][0]
    if cp["mesh"].startswith("builtin:"):
        raise SystemExit(
            "measure_stride: a builtin: character already knows its stride from `figure.build_actions` "
            "(see storyforge/stage/cast.py): no need to measure"
        )

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(build_scene.ASSETS_DIR / cp["mesh"]))
    arm = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
    if arm is None:
        raise SystemExit(f"measure_stride: {cp['mesh']} has no armature")

    # Refine the rig with EXACTLY the function build_scene uses: the coarse rig has no foot bone, and this
    # measurement stands or falls on reading the right foot point. Duplicating the bone-placement rule here
    # would be the surest way for the measurement to drift from the render (see `rig_refine.py`).
    build_scene.refine_rig(arm, cp)

    bones = cp.get("bones") or {}
    foot_names = [bones.get("foot_r"), bones.get("foot_l")]
    missing = [n for n in foot_names if not n or n not in arm.pose.bones]
    if missing:
        raise SystemExit(
            f"measure_stride: foot bones {missing} are missing after refinement; actual bones: "
            f"{[b.name for b in arm.pose.bones]}"
        )

    walk_action_name = (cp.get("clip_actions") or {}).get("walk")
    act = bpy.data.actions.get(walk_action_name)
    if act is None:
        raise SystemExit(
            f"measure_stride: there is no action {walk_action_name!r} (clips.walk); actual actions: "
            f"{sorted(a.name for a in bpy.data.actions)}"
        )

    ad = arm.animation_data or arm.animation_data_create()
    # The glTF import creates one NLA track for EACH animation; any track left over overrides `ad.action`
    # and the measurement reads the wrong clip. Remove them all, as `build_scene.apply_clips` does.
    for tr in list(ad.nla_tracks):
        ad.nla_tracks.remove(tr)
    ad.action = act

    f0, f1 = (round(v) for v in act.frame_range)
    scene = bpy.context.scene
    origin = arm.matrix_world.translation.copy()
    foot_tracks = {n: [] for n in foot_names}
    for fr in range(f0, f1 + 1):
        scene.frame_set(fr)
        bpy.context.view_layer.update()
        a = arm.evaluated_get(bpy.context.evaluated_depsgraph_get())
        for n in foot_names:
            # `.tail` rather than `.head`: the same convention as `build_scene.pin_stance_foot`. For
            # `stride_length` either end gives the same number (it takes the DIFFERENCE of the two feet,
            # and the head-to-tail offset is the same for both), but sharing the convention means not having
            # to prove that again every time it is read.
            foot_tracks[n].append(tuple((a.matrix_world @ a.pose.bones[n].tail) - origin))

    stride_native, step_native = stance.stride_length(foot_tracks[foot_names[0]], foot_tracks[foot_names[1]])

    # Native height of the mesh, measured exactly as build_scene does: only over meshes that BELONG to the
    # armature (a CC0 file can carry junk, see `rig_refine.reinherit_parents`).
    zs = [
        (o.matrix_world @ v.co).z
        for o in bpy.data.objects
        if o.type == "MESH" and o.parent is arm
        for v in o.data.vertices
    ]
    native_height = max(zs) - min(zs)
    ratio = cp["height_m"] / native_height
    stride = stride_native * ratio

    fps_clip = scene.render.fps
    cycle_s = (f1 - f0) / fps_clip if fps_clip else 0.0
    result = {
        "char": cp["char"],
        "mesh": cp["mesh"],
        "action": walk_action_name,
        "frames": [f0, f1],
        "fps_clip": fps_clip,
        "cycle_s": round(cycle_s, 4),
        "native_height_m": round(native_height, 6),
        "height_m": cp["height_m"],
        "ratio": round(ratio, 6),
        "native_step_m": round(step_native, 6),
        "native_stride_m": round(stride_native, 6),
        "stride_m": round(stride, 4),
        # Cross-check: must be roughly plan.WALK_SPEED_MPS. The calling script (scripts/measure_stride.py)
        # compares it, because this file cannot import storyforge.
        "speed_m_s": round(stride / cycle_s, 4) if cycle_s else None,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"MEASURE_STRIDE_OK {result['stride_m']}")


if __name__ == "__main__":
    main()

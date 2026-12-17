"""Refine a coarse rig: create child bones at the TIP of limb bones. PURE: no `bpy` import.

`build_scene.py` handles the Blender side (edit-bone surgery); the decision of which bone to create and
whose child it is lives here. Split out because `storyforge/stage/blender/` cannot import `storyforge` (see
the docstring at the top of `build_scene.py`), so a sibling module that never touches `bpy` is the only way
for the test suite to reach it.

WHY IT IS NEEDED: a real CC0 mesh can be rigged very coarsely. Measured on `assets/cast/base/child_girl.glb`
(Kenney Mini Characters, Step 1 of the GPU checklist, 2026-09-28), the armature has only SEVEN bones:

    root, leg-left, leg-right, torso, arm-left, arm-right, head

One bone for a whole limb: no foot, no hand, no elbow or knee. But `measure_stage.py` REQUIRES `bones.foot_r`
and `bones.hand_r` (line 121), and the meaning of the measurement lies exactly there: `foot_slide_px` must
measure the ANKLE, `wrist_std_ratio` must measure the WRIST.

A stopgap mapping `foot_r -> leg-right` is a trap: the tip of the `leg-right` bone is at the HIP, so the
metric would measure how much the hip drifts and still produce a plausible-looking number. That is exactly
the "the metric does not measure what it claims" class of bug that had to be fixed three times in this round
(D-045 turning the body counted as foot sliding, D-046 stance phase by velocity, D-047 wrist measured in the
world frame).

APPROACH: create a child bone of the limb bone, with its HEAD at an anatomical point measured FROM THE MESH
ITSELF. The new bone has NO fcurve in any action, so at every frame it stays rigidly with its parent: its
head always follows the exact ankle / wrist point as the limb rotates. No action is modified, nothing is
retargeted, no asset file is touched. Every consumer (`props_builder.py`, `mouth.py`, `measure_stage.py`)
looks bones up by NAME so nothing needs changing.

WHERE TO PUT IT, AND WHY NOT "THE PARENT BONE'S TAIL": the first version of this module put the new bone's
head at the parent's tail. WRONG, and wrong in a way that only shows when measuring on the real rig. The
Kenney rig has EVERY bone pointing straight up +Z at rest: the bone direction carries no anatomical meaning,
only the bone's HEAD is a real joint:

    root       head z=0.000  tail z=0.179     leg-right  head z=0.176  tail z=0.355
    torso      head z=0.176  tail z=0.326     arm-right  head z=0.288  tail z=0.438

`leg-right.head` is the HIP joint (z=0.176) and the rig has NO ankle joint. Placing by the tail puts
`foot-right` at z=0.355: inside the TORSO, higher than the hip. `foot_slide_px` would then measure a point in
the belly and still produce a plausible number.

The right point comes from the SKIN WEIGHTS of the mesh itself (measured 2026-09-28, threshold weight > 0.5):

    leg-right   180 vertices, z in [0.0000, 0.1762]   -> foot at z ~ 0, the LOWEST VERTEX
    arm-right   302 vertices, z in [0.1855, 0.3900]   -> wrist at z ~ 0.186, the LOWEST VERTEX
    head        524 vertices, z in [0.3432, 0.7755]   -> top of head 0.7755 = the true character height

So the rule is `min_z`: the new bone's head goes at the LOWEST vertex among the vertices assigned to the
parent bone. Right for both the foot and the wrist on this rig because the arms hang down. Another rig may
need another rule, which is why the rule is DECLARED in the cast config rather than assumed in code.

IDEMPOTENT by design: if the target bone already exists in the armature it is skipped. So moving to a
finer-rigged mesh later does NOT require editing `refine_bones` in the cast config: it becomes a no-op by
itself.
"""


class RigRefineError(Exception):
    """Invalid rig-refine spec: a configuration error, not a mesh error."""


# Rules for placing the new bone's head. See the top docstring for why `min_z` is the right rule for the
# Kenney rig, and why the rule must be DECLARED in config instead of assumed in code.
RULES = ("min_z",)


def plan_bones(
    actual_bone_names: set[str] | frozenset[str],
    bones_map: dict[str, str],
    refine: dict[str, dict[str, str]],
) -> list[tuple[str, str, str]]:
    """The list of `(new_bone_name, parent_bone_name, rule)` to create; empty means the rig is already complete.

    `bones_map` is `CharPlan.bones` (our logical name to the actual bone name). `refine` is
    `CharPlan.refine_bones`: logical name to `{"parent": <actual bone>, "at": <rule>}`.

    The returned order keeps the order declared in `refine`: build_scene creates bones in this order, so a
    created bone can be the parent of a bone created after it (multi-level chains still work).

    Errors (fail loud, never skip silently: a wrong configuration here yields a measurement in the wrong
    place):
      * a logical key in `refine` that `bones_map` does not declare: no way to know the new bone's name;
      * a missing `parent`, or an `at` that is not in `RULES`;
      * a parent bone that is neither in the armature nor a bone to be created earlier.
    """
    plan: list[tuple[str, str, str]] = []
    to_create: set[str] = set()
    for key, spec in refine.items():
        if not isinstance(spec, dict) or "parent" not in spec:
            raise RigRefineError(
                f"refine_bones.{key} must be an object with a `parent` key (and `at`), got {spec!r}"
            )
        parent_name = spec["parent"]
        rule = spec.get("at", "min_z")
        if rule not in RULES:
            raise RigRefineError(
                f"refine_bones.{key}: unknown `at` rule {rule!r}; known: {list(RULES)}"
            )
        if key not in bones_map:
            raise RigRefineError(
                f"refine_bones declares {key!r} but bones does not declare {key!r}: no way to know the "
                f"new bone's name; add bones.{key} to the cast config"
            )
        new_name = bones_map[key]
        if new_name in actual_bone_names:
            # The rig is already fine enough for this slot (e.g. a different mesh that ships a foot bone): no-op.
            continue
        if parent_name not in actual_bone_names and parent_name not in to_create:
            raise RigRefineError(
                f"refine_bones.{key}: parent bone {parent_name!r} is not in the armature; actual bones: "
                f"{sorted(actual_bone_names)}"
            )
        if new_name == parent_name:
            raise RigRefineError(
                f"refine_bones.{key}: the new bone and its parent have the same name {new_name!r}: a loop"
            )
        plan.append((new_name, parent_name, rule))
        to_create.add(new_name)
    return plan


def reinherit_parents(
    targets: list[tuple[str, str | None]],
    armature_name: str,
) -> list[str]:
    """Names of the objects that do NOT belong to the character: neither the armature nor a descendant of it.

    `targets` is `[(name, parent_name_or_None), ...]` for every object that ONE glTF import just added.

    WHY IT IS NEEDED: a CC0 mesh file can carry junk. `assets/cast/base/child_girl.glb` (Kenney Mini
    Characters) contains an `Icosphere` of 42 vertices, `parent=None`, spanning z in [-1, +1]: not skinned to
    the armature, not part of the character. `build_scene` measures the height over EVERY mesh just imported
    so it read 2.0 m instead of the true 0.7755 m, and scaled the character by 1.2/2.0 = 0.6x instead of
    ~1.55x: the character came out 2.6 TIMES SMALLER in frame than the declared `height_m`, while the 2 m
    sphere was still in the scene.

    A scale of 0.6 sits inside the "sane" band that the Step 1 checklist item 5 says to be suspicious of
    only outside (>3x or <0.3x), so it slipped through in exactly the "looks plausible in frame but is
    wrong" way. The comment already in `build_scene` foresaw this case ("a floor/prop accidentally packed
    into the same .glb ... inflates `measured`") and mitigated it by PRINTING each mesh height: enough for a
    person reading the log to catch it, not enough for the machine to reject it. This function is the
    automatic rejection.

    Descendants are computed through the FULL chain of parents, not just one level: a mesh that is a child of
    another mesh that is a child of the armature still belongs to the character.
    """
    parent_of = dict(targets)
    owned = {armature_name}
    # Loop until nothing more can be added: the order in `targets` does not guarantee parents come before children.
    changed = True
    while changed:
        changed = False
        for name, _ in targets:
            if name in owned:
                continue
            p = parent_of.get(name)
            if p is not None and p in owned:
                owned.add(name)
                changed = True
    return [name for name, _ in targets if name not in owned]

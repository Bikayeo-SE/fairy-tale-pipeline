"""NATIVE names of actions just imported from glTF. PURE: no `bpy` import, so it is testable outside Blender.

WHY. Action names in Blender are a GLOBAL namespace. A second glTF character in the same scene imports
with exactly the names the first one already claimed (`idle`, `walk`, ...), and Blender SILENTLY renames
them to `idle.001`, `walk.001`. `gltf_action_pool` (build_scene) already limits the lookup to the actions
of THIS import, which is right, but it keys them by the ACTUAL name, while the archetype's `clip_actions`
looks them up by the NATIVE name in the file. So the second glTF character cannot find its own `idle`.
Hit for real on 2026-09-28, scene 3 of `examples/stage3d-mesh-3scenes.json` (`ba` then `little-red`, both
Kenney meshes): `build_talk_actions` blew up on a missing `idle`, after 1 h 43 min spent rendering the
first two scenes. Every earlier script had at most one glTF character per scene (the dummy figure from
`figure_builder` does not go through this pool), so the bug lay dormant.

APPROACH. Strip only the `.NNN` suffix (exactly three digits, the form Blender uses to de-duplicate
names), and only over the list of actions THIS import just created: the native name is the name in the
.glb file. If the file itself has two actions that would collide once stripped (e.g. `walk` and `walk.001`
are two genuinely different clips), the name that is already verbatim wins; and two names that both HAVE
a suffix and share a stem raise an error, because guessing here would attach the wrong clip to a
character while the path still "succeeds".
"""

from __future__ import annotations

import re

_SUFFIX = re.compile(r"^(?P<stem>.+)\.\d{3}$")


class ActionNameError(ValueError):
    pass


def by_native_name(actual_names: list[str]) -> dict[str, str]:
    """`{native name in the file: actual name Blender assigned}` for the actions of ONE import.

    A name without a `.NNN` suffix is its own native name. A suffixed name's native name is the part
    before the suffix, unless that part is already the actual name of another action in the same import
    (the file carries both `walk` and `walk.001`): then it is kept verbatim, because `walk.001` is the
    real name in the file and was not changed by Blender.
    """
    mapping: dict[str, str] = {}
    verbatim = set(actual_names)
    for name in actual_names:
        m = _SUFFIX.match(name)
        native = name if m is None or m.group("stem") in verbatim else m.group("stem")
        if native in mapping and mapping[native] != name:
            raise ActionNameError(
                f"two actions of the same import map to the same native name {native!r}: "
                f"{mapping[native]!r} and {name!r}"
            )
        mapping[native] = name
    return mapping

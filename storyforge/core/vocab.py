"""Script vocabulary (spec 2026-09-21-gems-cutout section 2).

The parser checks against these. `config/animate.yaml` (stage 3) declares preset parameters
under exactly these keys — to add a new value, add it here first.
"""

NARRATOR = "narrator"

GENDERS = ("female", "male")
AGES = ("child", "young", "adult", "elder")
PERSONALITIES = ("cheerful", "curious", "calm", "energetic", "sly", "menacing", "gentle", "grumpy")
EMOTIONS = ("neutral", "sly", "scared", "angry", "happy", "sad")
TIMBRES = ("light", "neutral", "deep")

# `humanoid_robe` = a person in a skirt/long dress down to the ankles: the lower body is one piece, no thigh/shin rig (D-040)
BODIES = ("humanoid", "humanoid_robe", "quadruped", "bird")
POSES = ("standing", "walking", "sitting", "pointing", "surprised", "leaning", "lying", "flying")
# `flying` is for bird only; a bird only perches or flies (rig spec §5.1)
_WALKER_POSES = ("standing", "walking", "sitting", "pointing", "surprised", "leaning", "lying")
POSES_BY_BODY = {
    "humanoid": _WALKER_POSES,
    "humanoid_robe": _WALKER_POSES,
    "quadruped": _WALKER_POSES,
    "bird": ("standing", "flying"),
}
POSITIONS = ("left", "center", "right")
DEPTHS = ("near", "mid", "far")
FACINGS = ("left", "right")
LEGACY_MOTIONS = ("idle", "bob", "enter_left", "enter_right", "exit_left", "exit_right", "lean", "shake", "hop")
WALK_MOTIONS = ("walk_in_left", "walk_in_right", "walk_out_left", "walk_out_right", "walk_to_left", "walk_to_center", "walk_to_right")
FLY_MOTIONS = ("fly_in_left", "fly_in_right", "fly_out_left", "fly_out_right")
MOTIONS = LEGACY_MOTIONS + WALK_MOTIONS + FLY_MOTIONS
CAMERAS = ("hold", "push_in", "pull_out", "pan_left", "pan_right")

# Character archetypes for the 3D route (stage). Adding a new archetype MUST also add
# config/cast/<name>.yaml (ArchetypeConfig: mesh, height_m, materials, slots, clips) AND a line
# recording the CC0 origin in assets/cast/base/LICENSES.md — the validator here only catches a misspelt name in the
# script, it does not check that those two files exist.
# "placeholder": a mannequin built in code (storyforge/stage/figure.py, config/cast/placeholder.yaml),
# no mesh file at all — for testing the `--stage3d` pipeline before a CC0 mesh exists. NOT for release.
ARCHETYPES = (
    "child_girl", "child_boy", "elder_woman", "elder_man", "adult_man", "adult_woman", "wolf", "bird",
    "placeholder",
)

_LEGACY_ALIAS = {"enter_left": "in_left", "enter_right": "in_right", "exit_left": "out_left", "exit_right": "out_right"}


def resolve_motion(motion: str, body: str) -> str:
    """Legacy `enter_*`/`exit_*` = walk in/out (humanoid, quadruped) or fly in/out (bird); other names are kept as they are."""
    if motion in _LEGACY_ALIAS:
        return ("fly_" if body == "bird" else "walk_") + _LEGACY_ALIAS[motion]
    return motion


def check_pose_for_body(pose: str, body: str) -> None:
    if pose not in POSES_BY_BODY[body]:
        raise ValueError(f"pose {pose!r} cannot be used with body {body!r} (only {list(POSES_BY_BODY[body])})")


def check_motion_for_body(motion: str, body: str) -> None:
    if motion in FLY_MOTIONS and body != "bird":
        raise ValueError(f"motion {motion!r} is only for body bird, the character is {body!r}")
    if motion in WALK_MOTIONS and body == "bird":
        raise ValueError(f"motion {motion!r} cannot be used for bird (use fly_*)")


def check_in(name: str, value: str, allowed: tuple[str, ...]) -> str:
    """Used in a pydantic validator: the value must belong to the vocabulary."""
    if value not in allowed:
        raise ValueError(f"{name} must be one of {list(allowed)}, got {value!r}")
    return value

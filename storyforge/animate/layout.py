"""Ground-based cutout layout (spec 2026-09-22-rig-cutout section 4.2): `pos` -> column x; the feet are placed on the background floor at
that column (`Ground.feet_y`), height follows perspective (1 at the bottom edge of the floor, shrinking towards the horizon), clamped to
[height.far, height.near] of `animate.yaml layout` times `BodyCfg.height_mult` (the height table is for humans; the wolf and
the bird are smaller - spec section 4.2). `sitting`/`lying` are placed on the nearest surface if the background has one.
Everything is a pure function on numbers - motion/render read `ground_fn` every frame while the character moves.
"""

from __future__ import annotations

from collections.abc import Callable

from storyforge.animate.ground import LIE_KINDS, SIT_KINDS, Ground
from storyforge.core.config import AnimateConfig, BodyCfg
from storyforge.ingest.script_parser import SceneChar


def even(v: float) -> int:
    """Round down to an even number, minimum 2 - ffmpeg yuv420p and scale need even dimensions."""
    return max(2, int(v) // 2 * 2)


def canvas_size(output: tuple[int, int], canvas_scale: float) -> tuple[int, int]:
    w, h = output
    return even(w * canvas_scale), even(h * canvas_scale)


def column_x(pos: str, fmt: str, output: tuple[int, int], cfg: AnimateConfig) -> float:
    cw, _ = canvas_size(output, cfg.canvas_scale)
    return cw * cfg.layout_for(fmt).x[pos]


def ground_fn(
    char: SceneChar, fmt: str, output: tuple[int, int], cfg: AnimateConfig, ground: Ground, body: BodyCfg
) -> Callable[[float], tuple[float, float]]:
    """Canvas x px -> (feet_y px, height px). A sit/lie surface wins over the floor when the background has one.
    height = the human table x perspective, clamped to [far, near], then x `body.height_mult` (wolf 0.55; bird 0.25)."""
    lay = cfg.layout_for(fmt)
    cw, ch = canvas_size(output, cfg.canvas_scale)
    h_near, h_far = output[1] * lay.height["near"] * body.height_mult, output[1] * lay.height["far"] * body.height_mult
    frac = cfg.ground.depth_frac[char.depth]
    kinds = SIT_KINDS if char.pose == "sitting" else LIE_KINDS if char.pose == "lying" else ()

    def at(x_px: float) -> tuple[float, float]:
        xn = ground.clamp_x(x_px / cw)
        y = ground.surface_y(xn, kinds) if kinds else None
        if y is None:
            y = ground.feet_y(xn, frac)
        h = min(h_near, max(h_far, h_near * ground.scale_at(xn, y)))
        return y * ch, h

    return at

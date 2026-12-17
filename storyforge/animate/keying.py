"""Key magenta to alpha for poses and mouth sprites (gems-cutout spec section 4).

An HSV threshold around magenta (hue 300 deg) instead of an RGB comparison: the image Gemini returns is lightly
compressed, so magenta is no longer exactly #FF00FF. After thresholding: erode 1 px (drops the smeared
magenta fringe), then feather 1 px (soft edge when overlaid). No colour despill - the style's dark
outlines hide it.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter

from storyforge.core.config import KeyingCfg


@dataclass(frozen=True)
class AlphaStats:
    coverage: float  # fraction of opaque pixels (alpha > 127) over the whole frame
    bbox: tuple[int, int, int, int] | None  # (x0, y0, x1, y1) half-open; None if there are no opaque pixels
    touches_edge: bool  # bbox intrudes into the edge_margin_px margin


def key_color(img: Image.Image, cfg: KeyingCfg) -> Image.Image:
    """Return RGBA: pixels in the magenta band -> alpha 0, the rest 255; then erode, feather."""
    rgb = img.convert("RGB")
    hsv = np.asarray(rgb.convert("HSV")).astype(np.int16)  # PIL: H, S, V are all 0..255
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    center = round(cfg.hue_center_deg * 255 / 360)
    tol = cfg.hue_tol_deg * 255 / 360
    dh = np.abs(h - center)
    dh = np.minimum(dh, 255 - dh)  # hue is circular
    background = (dh <= tol) & (s >= cfg.sat_min * 255) & (v >= cfg.val_min * 255)
    alpha = Image.fromarray(np.where(background, 0, 255).astype(np.uint8), "L")
    if cfg.erode_px:
        alpha = alpha.filter(ImageFilter.MinFilter(2 * cfg.erode_px + 1))
    if cfg.feather_px:
        alpha = alpha.filter(ImageFilter.GaussianBlur(cfg.feather_px))
    out = rgb.copy()
    out.putalpha(alpha)
    return out


def alpha_stats(rgba: Image.Image, edge_margin_px: int) -> AlphaStats:
    a = np.asarray(rgba.getchannel("A")) > 127
    coverage = float(a.mean()) if a.size else 0.0
    ys, xs = np.nonzero(a)
    if len(xs) == 0:
        return AlphaStats(0.0, None, False)
    x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    w, h = rgba.size
    m = edge_margin_px
    touches = x0 < m or y0 < m or x1 > w - m or y1 > h - m
    return AlphaStats(coverage, (x0, y0, x1, y1), touches)


def hflip_anchor(x: float) -> float:
    """Mouth anchor when the pose is flipped horizontally (placed on the right of the frame): x -> 1 - x."""
    return 1.0 - x

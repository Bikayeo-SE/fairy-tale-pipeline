"""Camera presets for gems-cutout -> ffmpeg expressions (spec section 5, `presets.py`).

Character motion no longer lives here: motion.py builds the per-layer frames and puppet_render.py draws the
PNG sequence. Camera: a window [X, X+W/z]x[Y, Y+H/z] on the canvas for `perspective` (D-028), with
expressions in `on` (the output frame) like the existing Ken Burns. Parallax: near/far layers shift by an
extra -(parallax-1)*(X(t)-Xc) when the camera pans - compose adds it to the character's x.

Only ffmpeg expr functions are used: sin, abs, min, max, pow, gte, lt, PI. No quotes, and no commas
outside function parentheses - the string is placed inside the '...' of the filter graph.
"""

from __future__ import annotations

from storyforge.core import vocab
from storyforge.core.config import CameraCfg


def _f(v: float) -> str:
    return f"{v:.3f}"


def _zoom_on(camera: str, frames: int, cam: CameraCfg) -> str:
    prog = f"(on/{max(1, frames - 1)})"
    zr = round(cam.zoom_max - cam.zoom_min, 6)
    if camera == "push_in":
        return f"({cam.zoom_min}+{zr}*{prog})"
    if camera == "pull_out":
        return f"({cam.zoom_max}-{zr}*{prog})"
    return f"{cam.zoom_min}"


def pan_amplitude_px(camera: str, output: tuple[int, int], canvas: tuple[int, int], cam: CameraCfg) -> float:
    """FULL pan amplitude (canvas px, z = zoom_min): the left edge of the window oscillates within [xc-amp/2, xc+amp/2].
    0 when the camera does not pan (`hold`/`push_in`/`pull_out`) - used both in `_pan_x`/`camera_pan_offset_t` (the
    ffmpeg expressions) and in `motion._off_x` (the off-screen margin must be widened by exactly this much when the scene pans)."""
    if camera not in ("pan_left", "pan_right"):
        return 0.0
    w, cw = output[0], canvas[0]
    return cam.pan_frac * (cw - w / cam.zoom_min)


def _pan_x(camera: str, prog: str, output: tuple[int, int], canvas: tuple[int, int], cam: CameraCfg) -> str:
    """X of the window while panning (z = zoom_min): oscillates around the centre with amplitude pan_frac*(CW-W)."""
    w = output[0]
    cw = canvas[0]
    xc = (cw - w / cam.zoom_min) / 2
    amp = pan_amplitude_px(camera, output, canvas, cam)
    if camera == "pan_left":
        return f"({_f(xc + amp / 2)}-{_f(amp)}*{prog})"
    return f"({_f(xc - amp / 2)}+{_f(amp)}*{prog})"


def camera_quad(camera: str, frames: int, output: tuple[int, int], canvas: tuple[int, int], cam: CameraCfg) -> dict[str, str]:
    """The four window corners on the canvas for perspective, in `on`. `hold` = concrete numbers (no on)."""
    if camera not in vocab.CAMERAS:
        raise ValueError(f"camera {camera!r} is not one of {list(vocab.CAMERAS)}")
    w, h = output
    cw, ch = canvas
    if camera == "hold":
        ww, hh = w / cam.zoom_min, h / cam.zoom_min
        x, y = (cw - ww) / 2, (ch - hh) / 2
        return {"x0": _f(x), "y0": _f(y), "x1": _f(x + ww), "y1": _f(y), "x2": _f(x), "y2": _f(y + hh), "x3": _f(x + ww), "y3": _f(y + hh)}
    prog = f"(on/{max(1, frames - 1)})"
    z = _zoom_on(camera, frames, cam)
    x = _pan_x(camera, prog, output, canvas, cam) if camera in ("pan_left", "pan_right") else f"(({cw}-{w}/{z})/2)"
    y = f"(({ch}-{h}/{z})/2)"
    ww, hh = f"{w}/{z}", f"{h}/{z}"
    return {"x0": x, "y0": y, "x1": f"{x}+{ww}", "y1": y, "x2": x, "y2": f"{y}+{hh}", "x3": f"{x}+{ww}", "y3": f"{y}+{hh}"}


def camera_pan_offset_t(camera: str, vlen: float, output: tuple[int, int], canvas: tuple[int, int], cam: CameraCfg) -> str:
    """X(t) - Xc in t (seconds) - the character layer's parallax adds -(parallax-1)*offset to x."""
    if camera not in ("pan_left", "pan_right"):
        return "0"
    amp = pan_amplitude_px(camera, output, canvas, cam)
    prog = f"(t/{_f(vlen)})"
    return f"({_f(amp / 2)}-{_f(amp)}*{prog})" if camera == "pan_left" else f"({_f(-amp / 2)}+{_f(amp)}*{prog})"


def default_camera(k: int) -> str:
    """No camera written -> alternate push_in / pull_out by scene order (like Ken Burns)."""
    return "push_in" if k % 2 == 0 else "pull_out"

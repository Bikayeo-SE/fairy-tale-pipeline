"""Draw the RGBA PNG sequence for ONE character in ONE scene (spec 2026-09-22-rig-cutout section 3.4).

Each frame: FK (rig.fk) -> an affine for each part via `Image.transform(AFFINE, BICUBIC)` with real
(sub-pixel) coordinates (no more ffmpeg overlay stair-stepping) -> composited by z onto a transparent box. The
mouth is a child of the head bone: the viseme sprite is placed at `mouth_center`, scaled by `mouth_width`, and
follows the head as it nods/tilts. The box fixed for the whole sequence = the union of every frame's bbox (computed
with FK, not drawn), INCLUDING THE SHADOW, + a margin, even-sized, clipped to the canvas.
The projected shadow (`shadow_matrix`): the silhouette squashed flat + sheared around `frame.contact_y`, filled
with one flat colour (`shadow_rgb`, taken from the story palette) at a fixed alpha, drawn BEFORE every part in
`render_frame`. It is a PROJECTED shadow, not a volume shadow, so it does not violate style.yaml's no-gradient
rule; the shadow is only added to the PNG sequence at render time, not to the assets, so asset_check/G1 are untouched.
Cache: `meta.json["key"]` = sha1(raw_sha1, flip, canvas, extra, frames) with extra = sha1(bytes of rig.png, rig meta, rig.yaml,
bytes of the mouth set, shadow colour) - changing the rig, re-keying, re-anchoring, changing the config, regenerating the mouths, changing the shadow colour or changing the script all trigger a redraw.

`render_scene` ties a whole scene together: CharSpec (the pipeline builds them with motion.scene_specs for every scene BEFORE drawing) -> PuppetCache
-> plan_char (ground from `ground`) -> render_char; `render_all` runs scenes in parallel (the pipeline calls it per lang/format, before compose).
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from storyforge.animate import layout, presets
from storyforge.animate.ground import Ground
from storyforge.animate.layout import even
from storyforge.animate.lipsync import MouthCue
from storyforge.animate.motion import CharSpec, Frame, PuppetGeom, plan_char
from storyforge.animate.rig import Puppet, build_puppet, fk, translate
from storyforge.core.config import (
    AnimateConfig,
    PaletteDef,
    RigConfig,
    ShadowCfg,
    StyleConfig,
)
from storyforge.ingest.script_parser import Scene, Script
from storyforge.produce.assemble import ScenePlan
from storyforge.produce.gems_assets import MouthSet, RigAsset
from storyforge.produce.timeline import SceneSpan, SentenceClip, Timeline


@dataclass(frozen=True)
class SeqInfo:
    char: str
    pattern: str  # .../%04d.png
    fps: int
    frames: int
    x: int  # top-left corner of the box on the canvas
    y: int
    w: int
    h: int
    parallax: float


def world_matrix(puppet: Puppet, frame: Frame) -> np.ndarray:
    """Rig px -> canvas px: the root pivot goes to (frame.x, frame.y), multiplied by scale."""
    px, py = puppet.root_pivot
    return translate(frame.x, frame.y) @ np.diag([frame.scale, frame.scale, 1.0]) @ translate(-px, -py)


def shadow_matrix(cfg: ShadowCfg, contact_y: float) -> np.ndarray:
    """Canvas px -> canvas px: squash flat in y and shear in x AROUND the ground line y = contact_y.
    A point exactly on the ground stays put; a point at height h = contact_y - y above the ground is shifted
    sideways by +shear x h (measured and pinned in test_shadow_matrix_pins_ground_contact_point - the original
    formula in the original design had the shear sign reversed, which did not match its own test/docstring; the sign
    is fixed here) and lands squash x h below the ground."""
    return np.array([
        [1.0, -cfg.shear, cfg.shear * contact_y],
        [0.0, -cfg.squash, contact_y * (1.0 + cfg.squash)],
        [0.0, 0.0, 1.0],
    ])


def shadow_rgb(palette: PaletteDef, index: int) -> tuple[int, int, int]:
    """Shadow colour taken from the story palette; index -1 = the darkest colour by luminance. A palette has 5-6 colours
    depending on the story, so `ShadowCfg.color_index` cannot enforce the upper bound when the config is loaded (item 6 of
    review round 2) - it is enforced here, as soon as the real palette is known, with a clear message naming the palette +
    its colour count + the requested index instead of an opaque `IndexError` blowing up late in pipeline.py after
    image + TTS money has already been spent."""
    cols: list[tuple[int, int, int]] = [
        (int(c.lstrip("#")[0:2], 16), int(c.lstrip("#")[2:4], 16), int(c.lstrip("#")[4:6], 16)) for c in palette.colors
    ]
    if index >= len(cols):
        raise ValueError(f"shadow.color_index={index} is beyond palette {palette.key!r} (it only has {len(cols)} colours)")
    if index >= 0:
        return cols[index]
    return min(cols, key=lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2])


def _corners(m: np.ndarray, w: int, h: int) -> np.ndarray:
    pts = np.array([[0, 0, 1], [w, 0, 1], [0, h, 1], [w, h, 1]], dtype=float).T
    return (m @ pts)[:2].T


def frame_bbox(puppet: Puppet, frame: Frame, shadow: ShadowCfg | None = None) -> tuple[float, float, float, float]:
    """bbox (canvas px) of the union of every part after FK - computed from the crop corners, nothing is drawn. With `shadow`,
    it also covers the four corners of that bbox after the shadow projection."""
    g = world_matrix(puppet, frame)
    t = fk(puppet, frame.angles, frame.torso_sy)
    pts = np.concatenate([_corners(g @ t[n] @ translate(*p.origin), p.image.width, p.image.height) for n, p in puppet.parts.items()])
    if shadow is not None:
        s = shadow_matrix(shadow, frame.contact_y)
        h = np.concatenate([pts, np.ones((len(pts), 1))], axis=1)
        pts = np.concatenate([pts, (s @ h.T)[:2].T])
    return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())


def sequence_box(puppet: Puppet, frames: list[Frame], canvas: tuple[int, int], margin: int = 8,
                 shadow: ShadowCfg | None = None) -> tuple[int, int, int, int]:
    """The box fixed for the whole sequence: the union of every frame's bbox (with shadow) + a margin, even coordinates and size, clipped to the canvas."""
    bb = np.array([frame_bbox(puppet, f, shadow) for f in frames])
    x0, y0 = int(np.floor(bb[:, 0].min())) - margin, int(np.floor(bb[:, 1].min())) - margin
    x1, y1 = int(np.ceil(bb[:, 2].max())) + margin, int(np.ceil(bb[:, 3].max())) + margin
    x0, y0 = max(0, x0 // 2 * 2), max(0, y0 // 2 * 2)
    x1, y1 = min(canvas[0], x1), min(canvas[1], y1)
    return x0, y0, even(max(2, x1 - x0)), even(max(2, y1 - y0))


def _paste_affine(dst: Image.Image, src: Image.Image, m: np.ndarray) -> None:
    """m: source px -> box px. Only transforms the part of the box that the source touches (many times faster than the whole box).
    Pillow AFFINE takes a mapping from DESTINATION px -> SOURCE px: (a, b, c, d, e, f) with x_in = a*x_out + b*y_out + c,
    so use inv(m) and then add the offset of the sub-region's corner (ox, oy)."""
    c = _corners(m, src.width, src.height)
    ox, oy = max(0, int(np.floor(c[:, 0].min()))), max(0, int(np.floor(c[:, 1].min())))
    ex, ey = min(dst.width, int(np.ceil(c[:, 0].max()))), min(dst.height, int(np.ceil(c[:, 1].max())))
    if ex <= ox or ey <= oy:
        return
    inv = np.linalg.inv(m)
    a, b, cc = inv[0]
    d, e, f = inv[1]
    data = (a, b, cc + a * ox + b * oy, d, e, f + d * ox + e * oy)
    sub = src.transform((ex - ox, ey - oy), Image.Transform.AFFINE, data, resample=Image.Resampling.BICUBIC)
    dst.alpha_composite(sub, (ox, oy))


def render_frame(
    puppet: Puppet, frame: Frame, mouths: dict[str, Image.Image], box: tuple[int, int, int, int],
    shadow: ShadowCfg | None = None, rgb: tuple[int, int, int] = (0, 0, 0),
) -> Image.Image:
    """One RGBA frame of the box size. The projected shadow (if any) is drawn BEFORE every part; the mouth (if there is a viseme)
    is drawn right after the head in z order, using the head's matrix.

    Item 8 of review round 2: parts are built EXACTLY ONCE per frame, in the original z order (the mouth is slotted in at the
    same place as before) onto the `body` layer - the previous version redrew ALL the parts a second time into `sil` just to get
    the silhouette (measured on the stub rig: with the shadow on it cost x2.47-2.53 compared with the shadow off). With no shadow
    it returns `body` DIRECTLY - bit-identical to the old version because it IS the original composite chain, with no step
    added or removed. With a shadow: take the shadow shape/bbox from `body.getchannel("A")` (already available, no redraw),
    draw the shadow onto a separate `img`, then `img.alpha_composite(body)` ONCE - it is x1.61-1.86, i.e. the shadow's OWN
    cost is roughly halved (see test_render_frame_shadow_optimization_matches_bytes_exactly, measured in the task report).

    WARNING - another option was considered and rejected: split `body` into two separate layers (z <= head / z > head)
    and composite those two - it looks correct because `alpha_composite` (over) is associative
    (`A over (B over C) == (A over B) over C`), but measuring by hand showed it is NOT bit-exact even with the shadow OFF:
    building each layer on its OWN transparent background and then compositing adds an intermediate integer rounding step
    that the one-continuous-layer version does not have, off by +-1 colour level on exactly the pixels where two parts
    overlap (e.g. an arm across the torso at a large angle) - a direct violation of the requirement "byte-identical when
    the shadow is off". The ONE continuous layer used here has no intermediate rounding step when the shadow is off (it is
    the original composite chain), so there is no such risk, and it is faster (no extra layers to create/composite)."""
    bx, by, bw, bh = box
    g = translate(-bx, -by) @ world_matrix(puppet, frame)
    t = fk(puppet, frame.angles, frame.torso_sy)

    order: list[tuple[int, int, str]] = [(p.z, 0, n) for n, p in puppet.parts.items()]
    has_mouth = frame.viseme and frame.viseme in mouths
    if has_mouth:
        order.append((puppet.parts[puppet.head].z, 1, "__mouth__"))

    body = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    for _, _, name in sorted(order):
        if name == "__mouth__":
            m = mouths[frame.viseme]
            s = puppet.mouth_width_rig / m.width
            cx, cy = puppet.mouth_center
            _paste_affine(body, m, g @ t[puppet.head] @ translate(cx - m.width * s / 2, cy - m.height * s / 2) @ np.diag([s, s, 1.0]))
        else:
            p = puppet.parts[name]
            _paste_affine(body, p.image, g @ t[name] @ translate(*p.origin))

    if shadow is None:
        return body

    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    # project only the region that has alpha (the character bbox), not the whole box - the box has a margin + the extension for the shadow, so it
    # is always much larger than the silhouette; measured on the stub rig: bbox ~95,750 px against a box of 187,200 px (~51 %).
    bbox = body.getchannel("A").getbbox()
    if bbox is not None:
        sx0, sy0 = bbox[0], bbox[1]
        sil = body.crop(bbox)
        # the shadow matrix is in canvas px; convert to box px by translating to the box origin and back, plus
        # the crop-region origin because `flat` is now only as large as the alpha bbox, no longer the whole box
        s = translate(-bx, -by) @ shadow_matrix(shadow, frame.contact_y) @ translate(bx, by) @ translate(sx0, sy0)
        flat = Image.new("RGBA", sil.size, (*rgb, 0))
        flat.putalpha(sil.getchannel("A").point(lambda a: int(a * shadow.alpha)))
        _paste_affine(img, flat, s)
        # BICUBIC overshoot (ringing) at the silhouette edge can push alpha past the cap int(255*alpha) by
        # ~12% - clamp it back so "fixed alpha" (the ShadowCfg docstring) is really true, with no dark rim.
        # The cap MUST use the same formula as where alpha is painted (`int(a * shadow.alpha)`, peak a=255) - using
        # round() here was once off by one level from the int() at the paint site (e.g. alpha=0.25: 63 vs 64), letting
        # ringing pixels one level above the nominal alpha through (review round 2, item 2: 196/4958 px at alpha
        # 0.25 and 257/4965 px at alpha 0.5 were measured surviving the wrong clamp).
        cap = int(255 * shadow.alpha)
        img.putalpha(img.getchannel("A").point(lambda a: min(a, cap)))
    img.alpha_composite(body)
    return img


def sequence_key(puppet: Puppet, frames: list[Frame], canvas: tuple[int, int], extra: str = "") -> str:
    """sha1 of the original rig, the flip, the canvas, `extra` (a hash of the mouth set / rig config that the pipeline folds in) and every frame
    (rounded) - changing anything triggers a redraw."""
    h = hashlib.sha1()
    h.update(f"{puppet.raw_sha1}|{puppet.flipped}|{canvas}|{extra}|".encode())
    for f in frames:
        h.update(json.dumps([round(f.t, 3), {k: round(v, 2) for k, v in sorted(f.angles.items())}, round(f.x, 2), round(f.y, 2), round(f.scale, 4), round(f.torso_sy, 4), f.viseme, round(f.contact_y, 2)]).encode())
    return h.hexdigest()[:16]


def load_mouths(mset: MouthSet, flip: bool) -> dict[str, Image.Image]:
    """Each cell is cropped to the alpha bbox (the stroke) before flipping: render_frame scales by `mouth_width_rig / m.width`, so
    the width must be the width of the STROKE - a cell of the 2x3 grid with a wide magenta margin would make the mouth several times smaller. An empty cell
    (no stroke) is kept as is (gate_assets has already blocked it earlier)."""
    out: dict[str, Image.Image] = {}
    for k, p in mset.cells.items():
        with Image.open(p) as im:
            m = im.convert("RGBA")
        bbox = m.getchannel("A").getbbox()
        if bbox is not None:
            m = m.crop(bbox)
        out[k] = m.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if flip else m
    return out


def render_char(
    puppet: Puppet, frames: list[Frame], mouths: dict[str, Image.Image], canvas: tuple[int, int],
    out_dir: Path, fps: int, parallax: float, key: str,
    shadow: ShadowCfg | None = None, rgb: tuple[int, int, int] = (0, 0, 0),
) -> SeqInfo:
    """Draw `out_dir/0001.png...` + `meta.json`. A cache hit when meta.json["key"] == key and every frame file is present."""
    meta_path = out_dir / "meta.json"
    pattern = str(out_dir / "%04d.png")
    if meta_path.exists():
        try:
            m = json.loads(meta_path.read_text(encoding="utf-8"))
            if m.get("key") == key and all((out_dir / f"{i + 1:04d}.png").exists() for i in range(len(frames))):
                return SeqInfo(m["char"], pattern, m["fps"], m["frames"], m["x"], m["y"], m["w"], m["h"], m["parallax"])
        except (ValueError, KeyError):  # meta corrupt/missing a field -> treat as a cache miss
            pass
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path.unlink(missing_ok=True)  # I1: never leave a new meta with old frames if the process dies midway
    for old in out_dir.glob("[0-9][0-9][0-9][0-9].png"):  # an older, longer sequence -> leave no leftover N+1..M (image2 reads consecutively, with a different box)
        old.unlink()
    box = sequence_box(puppet, frames, canvas, shadow=shadow)
    for i, f in enumerate(frames):
        render_frame(puppet, f, mouths, box, shadow, rgb).save(out_dir / f"{i + 1:04d}.png", "PNG", compress_level=4)  # 4: ~40 % smaller than 1, negligibly slower
    info = SeqInfo(out_dir.name, pattern, fps, len(frames), box[0], box[1], box[2], box[3], parallax)  # char = the directory name puppets/<idx>/<char>
    meta_path.write_text(json.dumps({**asdict(info), "key": key}, ensure_ascii=False, indent=2), encoding="utf-8")
    return info


# ---------------------------------------------------------------- scene: from RigAsset/timeline to the PNG sequence


def sequence_extra(rig: RigAsset, mset: MouthSet, rcfg: RigConfig, shadow_rgb: tuple[int, int, int]) -> str:
    """The `extra` part of the sequence cache key: sha1(bytes of rig.png, rig meta, rig.yaml, bytes of each mouth cell, shadow colour).
    `puppet.raw_sha1` only covers the ORIGINAL rig image (magenta) - re-keying rig.png (keying changed), vision re-anchoring keypoints/mouth
    (meta), editing rig.yaml, regenerating the mouths (same file names, same sizes) or changing the shadow colour (palette/color_index)
    must all be cache misses. Hash the bytes, not mtime/size: copying the assets again (new mtime, old bytes) does not force a redraw,
    while changed pixels with an identical size are still caught."""
    h = hashlib.sha1()
    h.update(hashlib.sha1(rig.path.read_bytes()).digest())
    h.update(json.dumps(rig.meta(), sort_keys=True).encode())
    h.update(rcfg.model_dump_json().encode())
    for name, p in sorted(mset.cells.items()):
        h.update(f"|{name}:".encode() + hashlib.sha1(p.read_bytes()).digest())
    h.update(f"|shadow{shadow_rgb}".encode())
    return h.hexdigest()[:16]


class PuppetCache:
    """A puppet is built once per (character, flip) for the whole process; safe when scenes render in parallel."""

    def __init__(self, rigs: dict[str, RigAsset], rcfg: RigConfig):
        self.rigs = rigs
        self.rcfg = rcfg
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, bool], Puppet] = {}

    def get(self, char: str, flip: bool) -> Puppet:
        with self._lock:
            key = (char, flip)
            if key not in self._cache:
                r = self.rigs[char]
                self._cache[key] = build_puppet(r.path, r.meta(), r.body, self.rcfg.bodies[r.body], self.rcfg.joint_overlap_px, flip, r.raw_sha1)
            return self._cache[key]


def render_scene(
    k: int, scene: Scene, plan: ScenePlan, span: SceneSpan, timeline: Timeline, clips: list[SentenceClip], mouth_cues: list[MouthCue],
    script: Script, rigs: dict[str, RigAsset], mouths: dict[str, MouthSet], ground: Ground, style: StyleConfig, acfg: AnimateConfig,
    rcfg: RigConfig, cache: PuppetCache, out_dir: Path, specs: list[CharSpec], shadow_rgb: tuple[int, int, int],
) -> dict[str, SeqInfo]:
    """Plan the frames + draw the sequence for every character of scene k -> `out_dir/<char>/%04d.png`.
    `specs` = motion.scene_specs(...), built sequentially by the pipeline for EVERY scene before any frame is drawn - a bad actions.at
    raises ValueError before minutes are spent drawing PNGs, rather than blowing up midway in a parallel thread."""
    fmt, output = style.render.format, tuple(style.render.output)
    canvas = layout.canvas_size(output, acfg.canvas_scale)
    by_id = {c.id: c for c in scene.chars}
    camera = scene.camera or presets.default_camera(k)
    pan_amp = presets.pan_amplitude_px(camera, output, canvas, acfg.camera)  # 0 if the scene does not pan
    out: dict[str, SeqInfo] = {}
    for spec in specs:
        ch = by_id[spec.char]
        puppet = cache.get(spec.char, spec.facing_left)
        gfn = layout.ground_fn(ch, fmt, output, acfg, ground, rcfg.bodies[spec.body])
        geom = PuppetGeom.from_puppet(puppet)
        # The walk_in/walk_out points must lie outside the WIDEST camera window of the whole scene, not the static window at
        # zoom_min: the window also PANS around the centre by +-pan_amp/2, and the character layer shifts further by its own
        # parallax (compose.py adds -(parallax-1)*offset(t) to x when compositing) - widen by a further +-pan_amp/2,
        # multiplied by the layer's parallax factor (`ch.depth`) because the near layer shifts FASTER than the window and the far layer SLOWER
        # (see the `motion._off_x` docstring, docs/DECISIONS.md section D-042 review round 2).
        pan_margin = pan_amp * acfg.parallax[ch.depth] / 2
        frames = plan_char(spec, rcfg.bodies[spec.body], rcfg, geom, gfn, canvas[0], output[0] / acfg.camera.zoom_min, pan_margin)
        key = sequence_key(puppet, frames, canvas, extra=sequence_extra(rigs[spec.char], mouths[spec.char], rcfg, shadow_rgb))
        out[spec.char] = render_char(
            puppet, frames, load_mouths(mouths[spec.char], spec.facing_left), canvas, out_dir / spec.char,
            rcfg.fps, acfg.parallax[ch.depth], key,
            shadow=rcfg.shadow if rcfg.shadow.enabled else None, rgb=shadow_rgb,  # A3: shadow switched off by config
        )
    return out


def render_all(tasks: list[Callable[[], dict[str, SeqInfo]]], workers: int) -> list[dict[str, SeqInfo]]:
    """Run the scenes in parallel, keep order, let errors propagate."""
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        return [f.result() for f in [ex.submit(t) for t in tasks]]

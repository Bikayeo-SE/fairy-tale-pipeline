"""Placeholder images, voice and music: the whole chain runs when no API key exists yet.

- `stub_images`: 1080x1920 images in the right palette (paper + ink + spot), EXACTLY 3 colours.
  Later reused as a fixture for the colour-counting rule at gate G1.
- `stub_voice`: a silent WAV per sentence, with the duration estimated from the character count.
- `stub_music`: a quiet sine pad, so the ducking + loudnorm branch is always exercised.
"""

from __future__ import annotations

import io
import re
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from storyforge.core.config import (
    ROOT,
    PaletteDef,
    StyleConfig,
    VoiceConfig,
    load_rig,
)
from storyforge.core.media import probe_duration, run_ffmpeg
from storyforge.ingest.script_parser import Script, SentenceUnit
from storyforge.produce.gems_assets import (
    BG_PREFIX,
    MOUTH_PREFIX,
    RIG_PREFIX,
)
from storyforge.produce.imagegen import GenRequest
from storyforge.produce.timeline import SentenceClip


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _font(style: StyleConfig, size: int) -> ImageFont.FreeTypeFont:
    path = ROOT / style.subtitles.fonts_dir / "BeVietnamPro-Bold.ttf"
    return ImageFont.truetype(str(path), size)


def _draw_text_flat(
    img: Image.Image, xy: tuple[int, int], text: str, font, color, anchor="mm"
) -> None:
    """Draw text without anti-aliasing: render to an L mask, threshold it, then fill with one colour."""
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).text(xy, text, fill=255, font=font, anchor=anchor)
    mask = mask.point(lambda v: 255 if v >= 128 else 0)
    img.paste(color, mask=mask)


def stub_image(
    idx: int, n_scenes: int, style: StyleConfig, spot_hex: str, out_path: Path
) -> Path:
    w, h = style.render.output
    paper, ink, spot = _rgb(style.palette.paper), _rgb(style.palette.ink), _rgb(spot_hex)

    img = Image.new("RGB", (w, h), paper)
    d = ImageDraw.Draw(img)

    # thin ink frame, with a thick stroke so it is not lost on a phone
    m = 60
    d.rectangle([m, m, w - m, h - m], outline=ink, width=8)

    # a simple shape in the spot colour, rotating with the scene so scenes are easy to tell apart
    cx, cy, r = w // 2, h // 2, 300
    shape = idx % 4
    if shape == 0:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=spot)
    elif shape == 1:
        d.polygon([(cx, cy - r), (cx + r, cy + r), (cx - r, cy + r)], fill=spot)
    elif shape == 2:
        d.rectangle([cx - r, cy - r, cx + r, cy + r], fill=spot)
    else:
        d.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=spot)

    # horizon line in ink
    d.line([(m, cy + r + 120), (w - m, cy + r + 120)], fill=ink, width=10)

    # scene number (text without AA to keep exactly 3 colours)
    _draw_text_flat(img, (cx, 260), f"{idx}/{n_scenes}", _font(style, 160), ink)
    _draw_text_flat(img, (cx, h - 200), "STUB", _font(style, 72), ink)

    colors = img.getcolors(maxcolors=16)
    assert colors is not None and len(colors) == 3, (
        f"a stub image must have exactly 3 colours, got {None if colors is None else len(colors)}"
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def stub_images(script: Script, style: StyleConfig, out_dir: Path) -> list[Path]:
    n = len(script.scenes)
    return [
        stub_image(sc.idx, n, style, script.spot_color, out_dir / f"{sc.idx:02d}.png")
        for sc in script.scenes
    ]


def _silent_wav(path: Path, seconds: float, rate: int) -> None:
    n = round(seconds * rate)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * n)


def stub_voice(
    units: list[list[SentenceUnit]], voice: VoiceConfig, out_dir: Path
) -> list[SentenceClip]:
    """One silent WAV per sentence. The duration is still read with ffprobe, like the real path."""
    clips: list[SentenceClip] = []
    for scene_i, sents in enumerate(units, start=1):
        for j, u in enumerate(sents):
            est = max(voice.stub.min_sentence_s, len(u.text) / voice.stub.chars_per_second)
            path = out_dir / f"{scene_i:02d}-{j:02d}.wav"
            _silent_wav(path, est, voice.sample_rate_hz)
            clips.append(SentenceClip(scene_i, j, u.text, probe_duration(path), path, u.speaker, u.line_idx))
    return clips


def stub_music(duration_s: float, rate: int, out_path: Path) -> Path:
    """A pad of three overlapping sines at low amplitude, with a slow tremolo so the ducking is visible."""
    expr = (
        "0.12*sin(220*2*PI*t)+0.08*sin(330*2*PI*t)+0.05*sin(440*2*PI*t)"
        "*(0.7+0.3*sin(0.5*2*PI*t))"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "-f", "lavfi",
            "-i", f"aevalsrc={expr}:d={duration_s:.3f}:s={rate}",
            "-c:a", "pcm_s16le",
            str(out_path),
        ]
    )
    return out_path


# ---------------------------------------------------------------- gems-cutout

# The prompt prefixes per asset type (BG_PREFIX...) are defined in gems_assets: production is the source,
# and FakeGemsGen only looks at the prefix to know what to draw.

_ASPECT = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1024, 1024)}

# Keypoints (ratios 0-1) that FakeGemsGen draws and StubVision returns: one shared source, so the stub partition always matches.
STUB_KEYPOINTS: dict[str, dict[str, tuple[float, float]]] = {
    "humanoid": {
        "head_top": (0.50, 0.06), "neck": (0.50, 0.22), "shoulder_l": (0.56, 0.26), "shoulder_r": (0.44, 0.26),
        "elbow_l": (0.70, 0.42), "elbow_r": (0.30, 0.42), "wrist_l": (0.78, 0.58), "wrist_r": (0.22, 0.58),
        "hip": (0.50, 0.55), "knee_l": (0.58, 0.73), "knee_r": (0.42, 0.73), "ankle_l": (0.60, 0.92), "ankle_r": (0.40, 0.92),
    },
    # Long skirt: the lower body is one `skirt` piece (hip -> hem) + two feet below the hem, no thigh/shin
    "humanoid_robe": {
        "head_top": (0.50, 0.06), "neck": (0.50, 0.22), "shoulder_l": (0.56, 0.26), "shoulder_r": (0.44, 0.26),
        "elbow_l": (0.70, 0.42), "elbow_r": (0.30, 0.42), "wrist_l": (0.78, 0.58), "wrist_r": (0.22, 0.58),
        "hip": (0.50, 0.55), "hem": (0.50, 0.86), "foot_near": (0.56, 0.95), "foot_far": (0.44, 0.95),
    },
    "quadruped": {
        "nose": (0.90, 0.42), "nape": (0.72, 0.36), "shoulder": (0.66, 0.46), "hip": (0.30, 0.46),
        "tail_root": (0.24, 0.44), "tail_tip": (0.08, 0.30),
        "front_near_root": (0.66, 0.50), "front_near_foot": (0.70, 0.82), "front_far_root": (0.58, 0.50), "front_far_foot": (0.54, 0.82),
        "back_near_root": (0.32, 0.50), "back_near_foot": (0.36, 0.82), "back_far_root": (0.24, 0.50), "back_far_foot": (0.20, 0.82),
    },
    "bird": {
        "beak": (0.80, 0.36), "nape": (0.66, 0.36), "body_center": (0.50, 0.52), "wing_root": (0.50, 0.46), "wing_tip": (0.44, 0.20),
        "tail_root": (0.32, 0.54), "tail_tip": (0.14, 0.62), "feet": (0.52, 0.74),
    },
}
STUB_MOUTH: dict[str, tuple[tuple[float, float], float]] = {
    "humanoid": ((0.53, 0.16), 0.06), "humanoid_robe": ((0.53, 0.16), 0.06),
    "quadruped": ((0.86, 0.44), 0.05), "bird": ((0.76, 0.36), 0.04),
}
# Default ground (Ground.default): horizon at 45 %, the floor is the bottom 40 % of the frame
STUB_GROUND = {"horizon_y": 0.45, "floor": [[0.0, 0.60], [1.0, 0.60], [1.0, 1.0], [0.0, 1.0]], "surfaces": []}
# Bone width as a ratio of the image width; "<body>/<bone>" takes precedence over "<bone>"; default 0.05. Bird: thick tail/legs and a
# big head (_STUB_HEAD_R) so alpha coverage reaches pose_alpha_min without filling the wing/torso gap (check_rig limb gap).
_STUB_BONE_WIDTH = {"torso": 0.16, "body": 0.16, "head": 0.10, "legs": 0.04, "skirt": 0.18, "bird/tail": 0.14, "bird/legs": 0.08}
_STUB_HEAD_R = {"bird": 1.1}  # head radius = factor x head bone length; default 0.55


def _body_in(prompt: str) -> str:
    """The body from the "(<body>)" token that rig_prompt/rig_anchor_prompt write (a single form); none -> humanoid."""
    for b in STUB_KEYPOINTS:
        if f"({b})" in prompt:
            return b
    return "humanoid"


_SIZE_RE = re.compile(r"(\d+)\s*[×x]\s*(\d+)")


def _size_in(prompt: str) -> tuple[int, int]:
    m = _SIZE_RE.search(prompt)
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 1920)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _hex_list(palette: PaletteDef) -> list[tuple[int, int, int]]:
    return [_rgb(c) for c in palette.colors]


class FakeGemsGen:
    """Fake images for gems-cutout, without calling an API. Looks at the prompt prefix:
    background -> gouache with noisy texture in the palette colours; rig -> the rig.yaml skeleton in thick strokes on magenta;
    mouth grid -> 2x3 ellipse cells on magenta; sheet -> a block on a beige background.
    `flat_bg_for` = the scene idx values that return a FLAT background (so a G1 test fails) unless the prompt has "Note:"
    (the regeneration note), which simulates a successful regeneration."""

    def __init__(self, palette: PaletteDef, key_color: str = "#FF00FF", flat_bg_for: set[int] = frozenset(), block_if=None):
        self.colors = _hex_list(palette)
        self.key = _rgb(key_color)
        self.flat_bg_for = set(flat_bg_for)
        self.block_if = block_if
        self.calls: list[GenRequest] = []

    def generate(self, req: GenRequest) -> bytes:
        from storyforge.produce.imagegen import SafetyBlocked

        self.calls.append(req)
        if self.block_if and self.block_if(req.prompt):
            raise SafetyBlocked("fake block")
        w, h = _ASPECT.get(req.aspect_ratio, (1024, 1024))
        p = req.prompt
        if p.startswith(BG_PREFIX):
            idx = int(p[len(BG_PREFIX):].split(":")[0].strip() or 0)
            flat = idx in self.flat_bg_for and "Note:" not in p
            return _png(self._background(w, h, idx, flat))
        if p.startswith(RIG_PREFIX):
            return _png(self._rig(w, h, _body_in(p)))
        if p.startswith(MOUTH_PREFIX):
            return _png(self._mouth_grid(w, h))
        return _png(self._sheet(w, h))

    def _rig(self, w: int, h: int, body: str) -> Image.Image:
        """Draw exactly the rig.yaml skeleton in thick strokes on magenta: one line per bone, the head is a circle.
        Limbs are separated from the torso by STUB_KEYPOINTS, so check_rig (limb gap) and the partition both pass."""
        img = Image.new("RGB", (w, h), self.key)
        d = ImageDraw.Draw(img)
        fill = self.colors[1]
        kp = STUB_KEYPOINTS[body]
        cfg = load_rig().bodies[body]
        for name, b in cfg.bones.items():
            (x0, y0), (x1, y1) = kp[b.from_], kp[b.to]
            width = max(3, int(w * _STUB_BONE_WIDTH.get(f"{body}/{name}", _STUB_BONE_WIDTH.get(name, 0.05))))
            d.line([(x0 * w, y0 * h), (x1 * w, y1 * h)], fill=fill, width=width)
            for x, y in ((x0, y0), (x1, y1)):  # round caps so the joints leave no gap
                d.ellipse([x * w - width / 2, y * h - width / 2, x * w + width / 2, y * h + width / 2], fill=fill)
        (hx0, hy0), (hx1, hy1) = kp[cfg.bones[cfg.head_bone].from_], kp[cfg.bones[cfg.head_bone].to]
        r = max(4, int(_STUB_HEAD_R.get(body, 0.55) * ((hx1 - hx0) ** 2 * w * w + (hy1 - hy0) ** 2 * h * h) ** 0.5))
        cx, cy = (hx0 + hx1) / 2 * w, (hy0 + hy1) / 2 * h
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline=self.colors[3 % len(self.colors)], width=4)
        return img

    def _background(self, w: int, h: int, idx: int, flat: bool) -> Image.Image:
        sky, ground = self.colors[2 % len(self.colors)], self.colors[0]
        img = Image.new("RGB", (w, h), sky)
        ImageDraw.Draw(img).rectangle([0, int(h * 0.55), w, h], fill=ground)
        if flat:
            return img
        rng = np.random.default_rng(idx)
        arr = np.asarray(img).astype(np.int16)
        noise = rng.integers(-28, 29, size=(h, w, 1))
        return Image.fromarray(np.clip(arr + noise, 0, 255).astype(np.uint8), "RGB")

    def _mouth_grid(self, w: int, h: int) -> Image.Image:
        img = Image.new("RGB", (w, h), self.key)
        d = ImageDraw.Draw(img)
        cw, ch = w // 3, h // 2
        ink = self.colors[3 % len(self.colors)]
        for i in range(6):
            cx, cy = (i % 3) * cw + cw // 2, (i // 3) * ch + ch // 2
            ry = int(ch * (0.04 + 0.05 * i))
            d.ellipse([cx - cw // 4, cy - ry, cx + cw // 4, cy + ry], fill=ink)
        return img

    def _sheet(self, w: int, h: int) -> Image.Image:
        img = Image.new("RGB", (w, h), (232, 214, 168))
        ImageDraw.Draw(img).rectangle([w // 3, h // 4, 2 * w // 3, 3 * h // 4], fill=self.colors[1], outline=self.colors[3 % len(self.colors)], width=8)
        return img


class StubVision:
    """Fake Gemini vision: rig keypoints + mouth anchor from STUB_KEYPOINTS/STUB_MOUTH (returns PIXELS like the real model),
    the ground from STUB_GROUND. A prompt of neither kind -> ValueError (no guessing)."""

    model = "stub-vision"

    def __init__(self):
        self.calls: list[str] = []

    def generate_json(self, prompt: str, schema: dict, temperature: float, images: tuple[Path, ...] = ()) -> tuple[dict, str]:
        self.calls.append(prompt)
        if "horizon_y" in prompt:
            w, h = _size_in(prompt)
            g = STUB_GROUND
            return {
                "horizon_y": g["horizon_y"] * h,
                "floor": [[x * w, y * h] for x, y in g["floor"]],
                "surfaces": [],
            }, self.model
        if "keypoints" in prompt:
            with Image.open(images[0]) as img:  # close the file at once: gems_assets will os.replace this tmp image
                w, h = img.size
            body = _body_in(prompt)
            (mx, my), mw = STUB_MOUTH[body]
            return {  # return PIXELS like the real Gemini so rig_anchor has to normalise; {x, y} has named axes (D-039)
                "keypoints": {k: {"x": x * w, "y": y * h} for k, (x, y) in STUB_KEYPOINTS[body].items()},
                "mouth_center": {"x": mx * w, "y": my * h}, "mouth_width": mw * w,
            }, self.model
        raise ValueError(f"StubVision: unknown prompt {prompt[:60]!r}")

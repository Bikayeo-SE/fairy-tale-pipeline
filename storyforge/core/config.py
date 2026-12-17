"""Load .env and config/*.yaml into explicitly typed objects.

Fail early: a wrong or missing config reports the exact file / key name, so the error does not
surface in the middle of a render. API keys are not required at load time — only when a step
really needs one (see `Settings.require`).

At this stage only `style.yaml`, `voice.yaml` and `tales/*.yaml` are typed.
`rules/` and `policy_sources.yaml` are reserved for `comply/`.
"""

from __future__ import annotations

import colorsys
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from storyforge.core import vocab

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class ConfigError(RuntimeError):
    """Config is missing or wrong. The message must name the file and the key."""


class StrictModel(BaseModel):
    # An unknown key in the YAML is an error — usually a typo.
    model_config = ConfigDict(extra="forbid")


def _check_hex(v: str) -> str:
    if not HEX_RE.match(v):
        raise ValueError(f"colour must be #RRGGBB, got {v!r}")
    return v.upper()


# ---------------------------------------------------------------- style.yaml


class Palette(StrictModel):
    paper: str
    ink: str

    _hex = field_validator("paper", "ink")(_check_hex)


class SpotColor(StrictModel):
    key: str
    hex: str
    name_vi: str

    _hex = field_validator("hex")(_check_hex)


class SpotRotation(StrictModel):
    min_gap: int = Field(ge=0)
    enforce: bool


class RenderCfg(StrictModel):
    resolution: str
    fps: int = Field(gt=0)
    # The four fields below are filled in by `StyleConfig.for_format` from `formats.<name>`; not written in style.yaml
    format: str = ""
    aspect_ratio: str = ""
    output: tuple[int, int] = (0, 0)
    layout_hint: str = ""
    video_codec: str = "libx264"
    crf: int = Field(default=20, ge=0, le=51)
    audio_bitrate: str = "192k"

    @property
    def width(self) -> int:
        return self.output[0]

    @property
    def height(self) -> int:
        return self.output[1]


class KenBurnsCfg(StrictModel):
    # perspective: real coordinates, no quantisation, no prescale (D-028); zoompan: the old path
    engine: Literal["perspective", "zoompan"] = "perspective"
    zoom_min: float = Field(ge=1.0)
    zoom_max: float = Field(le=1.3)
    prefer_pan_over_zoom: bool
    alternate_direction: bool
    prescale_width: int = Field(ge=1080)
    # perspective engine only: first upscale with lanczos to this width, then scale back down (B11 measured: 1620 → sharp
    # 1 px with no aliasing, like zoompan, 2.2× slower). None = run directly on the source image.
    perspective_prescale_width: int | None = Field(default=None, ge=1080)
    xfade_s: float = Field(ge=0.0)

    @field_validator("zoom_max")
    @classmethod
    def _zoom_order(cls, v: float, info) -> float:
        zmin = info.data.get("zoom_min")
        if zmin is not None and v < zmin:
            raise ValueError("zoom_max must be >= zoom_min")
        return v


class StyleCheckCfg(StrictModel):
    quantize_colors: int
    max_distinct_colors: int
    # merge palette cells closer than this threshold (Euclidean RGB distance) before counting —
    # median-cut splits a noisy paper background into 10+ near-identical cells (measured on real Gemini images 2026-09-21)
    merge_distance: float = 40.0
    on_fail: Literal["regenerate", "queue_human"]
    max_attempts: int


class SubtitleCfg(StrictModel):
    font: str
    format: Literal["ass"]
    diacritic_test: str
    fonts_dir: Path
    max_lines: int = Field(gt=0)
    # The three fields below are per format (formats.<name>.subtitles), filled in by `for_format`
    font_size: int = Field(default=0, ge=0)
    margin_v: int = Field(default=0, ge=0)
    max_chars_per_line: int = Field(default=0, ge=0)


class FormatSubtitles(StrictModel):
    font_size: int = Field(gt=0)
    margin_v: int = Field(ge=0)
    max_chars_per_line: int = Field(gt=0)


class FormatCfg(StrictModel):
    """One output frame: vertical 9:16 for Shorts/TikTok, horizontal 16:9 for regular YouTube."""

    output: tuple[int, int]
    aspect_ratio: str
    layout_hint: str
    subtitles: FormatSubtitles

    @field_validator("output")
    @classmethod
    def _even(cls, v: tuple[int, int]) -> tuple[int, int]:
        if any(x <= 0 or x % 2 for x in v):
            raise ValueError(f"output must be positive even numbers, got {v}")
        return v


class AudioMixCfg(StrictModel):
    music_gain_db: float
    sidechain: str
    loudnorm: str


class KeyingCfg(StrictModel):
    """HSV thresholds around magenta → alpha (animate/keying.py)."""

    hue_center_deg: float = Field(ge=0, lt=360, default=300)
    hue_tol_deg: float = Field(gt=0, le=90, default=25)
    sat_min: float = Field(ge=0, le=1, default=0.45)
    val_min: float = Field(ge=0, le=1, default=0.35)
    erode_px: int = Field(ge=0, default=1)
    feather_px: int = Field(ge=0, default=1)


class AssetCheckCfg(StrictModel):
    """G1 asset-layer thresholds (no model) for gems-cutout."""

    bg_min_local_std: float = Field(ge=0)
    bg_block_px: int = Field(ge=8, default=32)
    pose_alpha_min: float = Field(gt=0, lt=1)
    pose_alpha_max: float = Field(gt=0, lt=1)
    pose_edge_margin_px: int = Field(ge=0)
    pose_max_colors: int = Field(ge=2)
    pose_quantize_colors: int = Field(ge=2, default=16)
    pose_merge_distance: float = Field(ge=0, default=40.0)
    mouth_min_ink_fraction: float = Field(gt=0, lt=1)
    mouth_max_ink_fraction: float = Field(gt=0, lt=1, default=0.6)
    kp_tol_px: int = Field(ge=0, default=12)
    limb_gap_min_frac: float = Field(ge=0, le=1, default=0.3)
    # Maximum shared boundary between a limb mask and the torso after rig.partition (touch_pairs) — a limb pressed
    # against the torso will cut into it when rotated. Measured on 4 real rigs (D-040 addendum): 0–20 % (little-red 17/0 %, hunter 11/16 %,
    # ba 0/0 %, soi 20/12 %); 0.35 leaves a margin but still catches the fully flat-pasted case (≥ 50 %).
    limb_touch_max_frac: float = Field(ge=0, le=1, default=0.35)
    max_attempts: int = Field(ge=1)

    @model_validator(mode="after")
    def _ranges(self):
        if not self.pose_alpha_min < self.pose_alpha_max:
            raise ValueError("pose_alpha_min must be < pose_alpha_max")
        if not self.mouth_min_ink_fraction < self.mouth_max_ink_fraction:
            raise ValueError("mouth_min_ink_fraction must be < mouth_max_ink_fraction")
        return self


def _is_magenta_like(hex_color: str, tol_deg: float = 25, sat_min: float = 0.45) -> bool:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    hue, sat, _ = colorsys.rgb_to_hsv(r, g, b)
    d = abs(hue * 360 - 300)
    return min(d, 360 - d) <= tol_deg and sat >= sat_min


class PaletteDef(StrictModel):
    key: str
    name_vi: str
    colors: list[str] = Field(min_length=5, max_length=6)

    @field_validator("colors")
    @classmethod
    def _hex_no_magenta(cls, v: list[str]) -> list[str]:
        out = [_check_hex(c) for c in v]
        bad = [c for c in out if _is_magenta_like(c)]
        if bad:
            raise ValueError(f"palette has colours close to magenta (the key colour) {bad} — forbidden")
        return out


class AssetLadders(StrictModel):
    """Safe escalation ladder per gems asset type (I3): step 0 is usually empty = the original prompt; later steps
    get progressively more abstract. Replaces `images.yaml.safety_ladder` (written for textbook scene art)."""

    background: list[str] = Field(min_length=1)
    mouth: list[str] = Field(min_length=1)
    rig: list[str] = Field(min_length=1)


class GemsStyleCfg(StrictModel):
    prompt_suffix: str
    sheet_suffix: str
    background_suffix: str
    rig_suffix: str  # suffix of the rig image prompt (one full-body image on magenta)
    mouth_suffix: str
    # note suffix used when the frame-layer (VLM) check forces a background regeneration — replaces the textbook line "flat, exactly three colours"
    regen_hint: str
    ladders: AssetLadders
    key_color: str = "#FF00FF"
    keying: KeyingCfg = KeyingCfg()
    asset_check: AssetCheckCfg
    palettes: list[PaletteDef] = Field(min_length=1)

    @field_validator("key_color")
    @classmethod
    def _key_hex(cls, v: str) -> str:
        return _check_hex(v)

    @field_validator("palettes")
    @classmethod
    def _unique_keys(cls, v: list[PaletteDef]) -> list[PaletteDef]:
        keys = [p.key for p in v]
        if len(keys) != len(set(keys)):
            raise ValueError(f"palettes have duplicate keys: {keys}")
        return v

    @model_validator(mode="after")
    def _palettes_vs_keying(self):
        """PaletteDef already rejects magenta at the default threshold; here it rejects at the style's EXACT keying
        thresholds — loosen `hue_tol_deg`/`sat_min` without touching the palette and a pink-purple colour gets keyed out."""
        k = self.keying
        for p in self.palettes:
            for c in p.colors:
                if _is_magenta_like(c, k.hue_tol_deg, k.sat_min):
                    raise ValueError(
                        f"palette {p.key!r}: colour {c} is inside the key zone (keying.hue_tol_deg={k.hue_tol_deg:g}, "
                        f"sat_min={k.sat_min:g}) — change the colour or tighten keying"
                    )
        return self

    def palette(self, key: str | None) -> PaletteDef:
        for p in self.palettes:
            if p.key == key:
                return p
        raise ConfigError(f"palette_key {key!r} is not in style.yaml; available: {[p.key for p in self.palettes]}")

    def style_text(self, palette: PaletteDef) -> str:
        """prompt_suffix with the palette filled in and whitespace collapsed — the common tail of every gems prompt."""
        return " ".join(self.prompt_suffix.format(palette_hex=", ".join(palette.colors)).split())

    def vlm_brief(self, palette: PaletteDef) -> str:
        """Style description for the G1 frame-layer VLM rubric (gate_image.vlm_prompt)."""
        return "2D cut-out animation style: " + self.style_text(palette)


class StyleConfig(StrictModel):
    version: int
    style_key: str
    palette: Palette
    spot_colors: list[SpotColor]
    spot_rotation: SpotRotation
    prompt_suffix: str
    negative_terms: list[str]
    render: RenderCfg
    ken_burns: KenBurnsCfg
    style_check: StyleCheckCfg
    subtitles: SubtitleCfg
    audio_mix: AudioMixCfg
    formats: dict[str, FormatCfg] = Field(min_length=1)
    default_formats: list[str] = Field(min_length=1)
    styles: dict[str, GemsStyleCfg] = {}

    @field_validator("default_formats")
    @classmethod
    def _defaults_exist(cls, v: list[str], info) -> list[str]:
        fmts = info.data.get("formats") or {}
        bad = [f for f in v if f not in fmts]
        if bad:
            raise ValueError(f"default_formats {bad} are not in formats {list(fmts)}")
        return v

    def for_format(self, name: str) -> StyleConfig:
        """Copy with render.output/aspect_ratio/layout_hint and subtitle font size/margins set per format.
        Downstream code only reads `style.render.*` / `style.subtitles.*` and need not know the format."""
        if name not in self.formats:
            raise ConfigError(f"format {name!r} is not in style.yaml; available: {list(self.formats)}")
        f = self.formats[name]
        return self.model_copy(update={
            "render": self.render.model_copy(update={
                "format": name, "aspect_ratio": f.aspect_ratio, "output": f.output, "layout_hint": f.layout_hint,
            }),
            "subtitles": self.subtitles.model_copy(update=f.subtitles.model_dump()),
        })

    def spot(self, key: str) -> SpotColor:
        for c in self.spot_colors:
            if c.key == key:
                return c
        raise ConfigError(
            f"spot_color_key {key!r} is not in style.yaml; "
            f"available: {[c.key for c in self.spot_colors]}"
        )

    def known_styles(self) -> list[str]:
        """Valid style_keys for a script: the base style plus the keys in `styles`."""
        return [self.style_key, *self.styles]

    def gems(self, key: str) -> GemsStyleCfg:
        if key not in self.styles:
            raise ConfigError(f"style_key {key!r} is not in style.yaml `styles`; available: {self.known_styles()}")
        return self.styles[key]


# ---------------------------------------------------------------- animate.yaml


class LayoutFmt(StrictModel):
    x: dict[str, float]
    height: dict[str, float]

    @model_validator(mode="after")
    def _covers_vocab(self):
        if set(self.x) != set(vocab.POSITIONS):
            raise ValueError(f"layout.x must have exactly {list(vocab.POSITIONS)}, got {sorted(self.x)}")
        if set(self.height) != set(vocab.DEPTHS):
            raise ValueError(f"layout.height must have exactly {list(vocab.DEPTHS)}, got {sorted(self.height)}")
        for name, d in (("x", self.x), ("height", self.height)):
            bad = {k: v for k, v in d.items() if not 0 < v <= 1}
            if bad:
                raise ValueError(f"layout.{name} must be in (0, 1]: {bad}")
        return self


class CameraCfg(StrictModel):
    zoom_min: float = Field(gt=0)
    zoom_max: float = Field(gt=0)
    pan_frac: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def _order(self):
        if not self.zoom_min < self.zoom_max:
            raise ValueError("camera.zoom_min must be < zoom_max")
        return self


class GroundCfg(StrictModel):
    """Ground anchoring (rig spec §4.2): depth → foot position between the floor's top edge (0) and bottom edge (1)."""

    depth_frac: dict[str, float]

    @field_validator("depth_frac")
    @classmethod
    def _depths(cls, v: dict[str, float]) -> dict[str, float]:
        if set(v) != set(vocab.DEPTHS):
            raise ValueError(f"ground.depth_frac must have exactly {list(vocab.DEPTHS)}, got {sorted(v)}")
        bad = {k: f for k, f in v.items() if not 0 <= f <= 1}
        if bad:
            raise ValueError(f"ground.depth_frac must be in [0, 1]: {bad}")
        return v


# ---------------------------------------------------------------- rig.yaml


class BoneCfg(StrictModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    parent: str | None
    from_: str = Field(alias="from")
    to: str
    z: int
    weight: float = Field(gt=0, default=1.0)


class PoseCfg(StrictModel):
    angles: dict[str, float] = {}
    root_dy: float = 0.0


class CycleCfg(StrictModel):
    cycle_s: float = Field(gt=0)
    stride_frac: float = Field(gt=0)
    keys: dict[str, list[tuple[float, float]]]

    @field_validator("keys")
    @classmethod
    def _phases(cls, v):
        for bone, ks in v.items():
            ph = [p for p, _ in ks]
            if len(ks) < 2 or ph != sorted(ph) or ph[0] != 0 or ph[-1] != 1:
                raise ValueError(f"keys.{bone}: phase must increase from 0 to 1, got {ph}")
        return v


class GestureCfg(StrictModel):
    rise_s: float = Field(gt=0)
    angles: dict[str, float]


class TalkCfg(StrictModel):
    gestures: list[GestureCfg] = Field(min_length=1)
    head_nod_deg: float = Field(ge=0)
    torso_lean_deg: float = Field(ge=0)


class BreathCfg(StrictModel):
    scale_y: float = Field(ge=0)
    head_deg: float = Field(ge=0)
    period_s: float = Field(gt=0)


class ListenCfg(StrictModel):
    head_deg: float = Field(ge=0)


class ShakeLayerCfg(StrictModel):
    amp_frac: float = Field(ge=0)
    dur_s: float = Field(gt=0)
    rate_hz: float = Field(gt=0)


class HopLayerCfg(StrictModel):
    amp_frac: float = Field(ge=0)
    period_s: float = Field(gt=0)


class LeanLayerCfg(StrictModel):
    deg: float = Field(ge=0)
    period_s: float = Field(gt=0)


class IdleCfg(StrictModel):
    """A standing character still feels alive: weight shifts, arms drift slightly, the head turns now and then. The three
    long cycles are out of phase with each other so they do not read as a machine rhythm. Off while walking (the stride cycle
    handles it), reduced while talking so it does not fight `talk.gestures`."""

    sway_deg: float = Field(ge=0)
    sway_period_s: float = Field(gt=0)
    arm_bones: list[str] = []
    arm_deg: float = Field(ge=0, default=0.0)
    arm_period_s: float = Field(gt=0, default=6.5)
    head_turn_deg: float = Field(ge=0)
    head_turn_period_s: float = Field(gt=0)
    talk_damp: float = Field(ge=0, le=1, default=0.35)


class LayersCfg(StrictModel):
    breath: BreathCfg
    idle: IdleCfg
    talk: TalkCfg
    listen: ListenCfg
    shake: ShakeLayerCfg
    hop: HopLayerCfg
    lean: LeanLayerCfg


class BodyCfg(StrictModel):
    root: str
    head_bone: str
    lean_bone: str
    locomotion: str
    height_mult: float = Field(1.0, gt=0, le=2)  # character height / the (human) height table in animate.yaml
    keypoints: list[str] = Field(min_length=2)
    # The bone whose tip touches the ground — motion.plan_char pins the lowest one to the floor every frame
    # (replaces the removed cycles.*.root_bob_frac: the body dip now comes out of the foot geometry).
    foot_bones: list[str] = Field(min_length=1)
    gap_pairs: list[tuple[str, str]] = []
    # Shared boundary after rig.partition (a bone pressed against the torso) — unlike gap_pairs (background strip measured DETACHED, see D-040).
    touch_pairs: list[tuple[str, str]] = []
    bones: dict[str, BoneCfg] = Field(min_length=1)
    poses: dict[str, PoseCfg] = Field(min_length=1)
    cycles: dict[str, CycleCfg] = Field(min_length=1)
    layers: LayersCfg

    @model_validator(mode="after")
    def _references(self):
        kp = set(self.keypoints)
        for name, b in self.bones.items():
            if b.from_ not in kp or b.to not in kp:
                raise ValueError(f"bones.{name}: from/to must be keypoints {sorted(kp)}, got {b.from_!r}/{b.to!r}")
            if b.parent is not None and b.parent not in self.bones:
                raise ValueError(f"bones.{name}: parent {b.parent!r} is not in bones")
        roots = [n for n, b in self.bones.items() if b.parent is None]
        if roots != [self.root]:
            raise ValueError(f"exactly one root bone (parent null) is required and it must be root={self.root!r}, found {roots}")
        for name in (self.head_bone, self.lean_bone):
            if name not in self.bones:
                raise ValueError(f"head_bone/lean_bone {name!r} is not in bones")
        if self.locomotion not in self.cycles:
            raise ValueError(f"locomotion {self.locomotion!r} is not in cycles {list(self.cycles)}")
        for a, b in self.gap_pairs:
            if a not in self.bones or b not in self.bones:
                raise ValueError(f"gap_pairs {a!r}/{b!r} is not in bones")
        for a, b in self.touch_pairs:
            if a not in self.bones or b not in self.bones:
                raise ValueError(f"touch_pairs {a!r}/{b!r} is not in bones")
        bad_feet = [b for b in self.foot_bones if b not in self.bones]
        if bad_feet:
            raise ValueError(f"foot_bones {bad_feet} are not in bones")
        refs: list[tuple[str, dict[str, float]]] = [(f"poses.{k}", p.angles) for k, p in self.poses.items()]
        refs += [(f"cycles.{k}", {b: 0.0 for b in c.keys}) for k, c in self.cycles.items()]
        refs += [(f"layers.talk.gestures[{i}]", g.angles) for i, g in enumerate(self.layers.talk.gestures)]
        for where, angles in refs:
            bad = [b for b in angles if b not in self.bones]
            if bad:
                raise ValueError(f"{where} references bones that do not exist: {bad}")
        # the bone graph must not contain a cycle
        for name in self.bones:
            seen, cur = set(), name
            while cur is not None:
                if cur in seen:
                    raise ValueError(f"bones: parent cycle at {name!r}")
                seen.add(cur)
                cur = self.bones[cur].parent
        bad_idle = [b for b in self.layers.idle.arm_bones if b not in self.bones]
        if bad_idle:
            raise ValueError(f"layers.idle.arm_bones {bad_idle} are not in bones")
        return self


class ShadowCfg(StrictModel):
    """Cast shadow: the character silhouette squashed flat and sheared around the ground contact point, filled with ONE flat colour at a
    fixed alpha. No blurred band, no gradient — still within the style.yaml rule `no gradients, no
    volumetric shading` (this is a CAST shadow, not a volumetric one). The shadow is only added to the PNG
    sequence at render time, NOT to the assets, so asset_check.count_dominant_colors and G1 are untouched."""

    enabled: bool = True  # A3: lets the config switch the shadow off entirely (render_scene passes shadow=None when False)
    squash: float = Field(gt=0, le=1)
    # A4: a sensible bound — shear is the horizontal offset per pixel of height (px'=px+shear×h); beyond a few times the height
    # the sequence box (sequence_box) balloons to a pointless size; ±3 is already steeper than 71° (arctan 3), past every
    # reasonable aesthetic value for a cast shadow.
    shear: float = Field(ge=-3, le=3)
    alpha: float = Field(gt=0, le=1)
    # colour index in the tale palette; -1 = the darkest colour by luminance. A palette has 5-6 colours PER TALE
    # (config/style.yaml) so there is NO upper bound here (review round 2, item 6: `lt=6` once let
    # `color_index: 5` pass validation and then blow up with IndexError in `shadow_rgb` after the image + TTS money was already spent,
    # on 3 of the 6 gems-cutout palettes that have only 5 colours — teal-dusk, plum-night, rust-clay). `-1` is the only valid negative
    # index so `ge=-1` stays; the upper bound is enforced in `puppet_render.shadow_rgb` once the real palette is known, with a
    # message naming the palette + colour count + requested index.
    color_index: int = Field(default=-1, ge=-1)


class RigConfig(StrictModel):
    version: int
    fps: int = Field(gt=0)
    joint_overlap_px: int = Field(ge=0)
    tween_s: float = Field(gt=0)
    off_canvas_frac: float = Field(gt=0)
    move_ramp_s: float = Field(gt=0)
    shadow: ShadowCfg
    bodies: dict[str, BodyCfg]

    @field_validator("bodies")
    @classmethod
    def _bodies(cls, v):
        if set(v) != set(vocab.BODIES):
            raise ValueError(f"bodies must have exactly {list(vocab.BODIES)}, got {sorted(v)}")
        for body, cfg in v.items():
            missing = [p for p in vocab.POSES_BY_BODY[body] if p not in cfg.poses]
            if missing:
                raise ValueError(f"bodies.{body}.poses is missing {missing}")
        return v


RHUBARB_VISEMES = ("A", "B", "C", "D", "E", "F", "G", "H", "X")
MOUTH_SPRITE_KEYS = ("A", "B", "C", "D", "E", "F")  # same as asset_check.MOUTH_KEYS; kept here so config does not import animate


class AnimateConfig(StrictModel):
    version: int
    canvas_scale: float = Field(ge=1.0, le=2.0)
    workers: int = Field(ge=0)
    crf: int = Field(ge=0, le=51)
    rhubarb_bin: str | None = None
    stub_viseme_step_s: float = Field(gt=0)
    viseme_map: dict[str, str | None]
    layout: dict[str, LayoutFmt] = Field(min_length=1)
    parallax: dict[str, float]
    camera: CameraCfg
    ground: GroundCfg

    @field_validator("viseme_map")
    @classmethod
    def _visemes(cls, v: dict[str, str | None]) -> dict[str, str | None]:
        if set(v) != set(RHUBARB_VISEMES):
            raise ValueError(f"viseme_map must have exactly the Rhubarb keys {list(RHUBARB_VISEMES)}, got {sorted(v)}")
        bad = {k: s for k, s in v.items() if s is not None and s not in MOUTH_SPRITE_KEYS}
        if bad:
            raise ValueError(f"viseme_map points to sprites that do not exist (only {list(MOUTH_SPRITE_KEYS)} or null): {bad}")
        return v

    @field_validator("parallax")
    @classmethod
    def _parallax(cls, v: dict[str, float]) -> dict[str, float]:
        if set(v) != set(vocab.DEPTHS):
            raise ValueError(f"parallax must have exactly {list(vocab.DEPTHS)}, got {sorted(v)}")
        return v

    def layout_for(self, fmt: str) -> LayoutFmt:
        if fmt not in self.layout:
            raise ConfigError(f"animate.yaml layout is missing format {fmt!r}; available {list(self.layout)}")
        return self.layout[fmt]

    def effective_workers(self) -> int:
        if self.workers > 0:
            return self.workers
        return max(1, (os.cpu_count() or 2) // 2)


# ---------------------------------------------------------------- stage.yaml

STAGE_ENGINES = ("CYCLES", "BLENDER_EEVEE_NEXT")


class StageConfig(StrictModel):
    """3D stage parameters (config/stage.yaml). Units are metres; the floor is at z = 0, the camera looks along +y."""

    version: int = 1
    engine: str = "CYCLES"
    samples: int = 32
    blender_bin: str | None = None
    device: str = "CPU"  # "CPU" | "GPU" — build_scene.py sets scene.cycles.device from this key
    focal_mm: float = 40.0
    sensor_mm: float = 36.0
    camera_height_m: float = 1.55
    outline_m: float = 0.012
    columns: dict[str, float] = {"left": -1.3, "center": 0.0, "right": 1.3}
    depth_m: dict[str, float] = {"near": 3.2, "mid": 4.6, "far": 6.8}

    @field_validator("engine")
    @classmethod
    def _engine(cls, v: str) -> str:
        if v not in STAGE_ENGINES:
            raise ValueError(f"engine must be one of {STAGE_ENGINES}, got {v!r}")
        return v

    @field_validator("device")
    @classmethod
    def _device(cls, v: str) -> str:
        if v not in ("CPU", "GPU"):
            raise ValueError(f"device must be 'CPU' or 'GPU', got {v!r}")
        return v

    @field_validator("focal_mm", "sensor_mm", "camera_height_m", "outline_m")
    @classmethod
    def _positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("must be positive")
        return v


class MouthDecalCfg(StrictModel):
    """A mesh with the mouth PAINTED ON (a decal): measure it, erase it, then build the viseme in the same spot — see
    storyforge/stage/blender/mouth_decal.py. `grid` is the REAL atlas grid (columns, rows), `cell` is the cell holding the
    painted eyes/mouth, rows counted from the TOP of the image."""

    mesh: str  # name of the mesh object carrying the face, e.g. "head-mesh"
    grid: tuple[int, int]
    cell: tuple[int, int]
    # "replace": a PAINTED mouth sits on the face plane — erase it and build the viseme in the same spot (human Kenney,
    # D-051). "below_nose": a 3D snout has no painted mouth — keep the nose and put the viseme right below it (Cube Pets, D-060).
    style: Literal["replace", "below_nose"] = "replace"

    @model_validator(mode="after")
    def _within_grid(self):
        (c, r), (nc, nr) = self.cell, self.grid
        if nc <= 0 or nr <= 0 or not (0 <= c < nc and 0 <= r < nr):
            raise ValueError(f"mouth_decal.cell {self.cell} is outside the grid {self.grid}")
        return self


class ArchetypeConfig(StrictModel):
    """One 3D character archetype (config/cast/<name>.yaml)."""

    version: int = 1
    mesh: str
    height_m: float
    bones: dict[str, str]
    materials: list[str]
    defaults: dict[str, str]
    slots: list[str]
    clips: dict[str, str]
    # A rough rig missing hand/foot bones declares them here: logical name (must be in `bones`) →
    # the REAL bone name that becomes the PARENT of the bone to be generated, plus `at` = the placement rule. See
    # storyforge/stage/blender/rig_refine.py for why a bone is generated rather than provisionally mapping `foot_r → leg-right`. Empty = the rig is complete.
    refine_bones: dict[str, dict[str, str]] = {}
    # A mesh that uses ONE texture atlas instead of separate per-part materials declares it here: `grid` is the number of atlas
    # columns, `columns` maps column → material slot. Not declared = the old behaviour (match by the ORIGINAL material NAME).
    # See storyforge/stage/blender/atlas.py for why the column is the right label and the pixel colour is not.
    atlas_grid: int | tuple[int, int] | None = None
    atlas_columns: dict[int, str] = {}
    # CELL grid (D-052): `atlas_grid: [columns, rows]` and the key "column,row" (rows counted from the TOP of the image). The real
    # Kenney atlas is 16 × 4; an 8-column grid merges two differently coloured bands into one label. Not to be combined with atlas_columns.
    atlas_cells: dict[str, str] = {}
    # "build" = BUILD the talk gestures with keyframes from `gesture_angles` or `figure.TALK_GESTURES` (CC0 clip libraries usually
    # have no talking animation). None = use an action already in the mesh, declared in `clips.talk_*`.
    talk_gestures: str | None = None
    # The archetype's OWN talk gesture angles (LOGICAL bone name → (rx, ry, rz) degrees, Euler XYZ in the bone's local frame,
    # COMPOSED onto the `idle` pose — see blender/talk_pose.py). Empty = use `figure.TALK_GESTURES`.
    # Needed because the arm-swing axis is PER rig: TALK_GESTURES around X suits the mannequin rig, while the Kenney rig's
    # arms raise/lower around Z — see D-050. Exactly 4 entries, in the order talk_a..talk_d.
    gesture_angles: list[dict[str, tuple[float, float, float]]] = []
    # The two fields below only matter for an archetype with `mesh: "builtin:..."` (built by
    # storyforge/stage/figure.py) — leave null for a real CC0 mesh that has not been measured / had a mouth attached yet.
    stride_m: float | None = None  # distance covered by one cycle of the `walk` clip, metres, at height_m
    mouth_slot: str | None = None  # name of the bone the mouth block attaches to; None = the archetype has no mouth yet
    # A glTF mesh with a painted-on mouth: declare it to build visemes (requires `mouth_slot`). See MouthDecalCfg.
    mouth_decal: MouthDecalCfg | None = None
    # The character's maximum HORIZONTAL reach (metres, at height_m) — plan clamps the position so the whole body stays in
    # frame (D-057). MEASURED from the mesh like stride_m; None = no clamp (the D-048 column calibration for the mannequin).
    half_width_m: float | None = Field(default=None, gt=0)
    # The `walk` clip is a pendulum with NO knee: replace the leg part with a "piston" gait (D-058, blender/piston_walk.py).
    # {amplitude, lift}: forward/back amplitude and lift, PROPORTIONAL to height. When declared, `stride_m` is derived exactly
    # from the definition (4 × amplitude × height_m) and MUST be left null — a single source for the number.
    walk_piston: dict | None = None
    # A rig of LOOSE BLOCKS with no armature (Kenney Cube Pets): {root: the root object of the tree, feet: {foot bone: name of the
    # generated foot bone}} — builds the armature and bakes the clip at import (D-060, blender/object_rig.py).
    object_rig: dict | None = None

    @field_validator("height_m")
    @classmethod
    def _height_positive(cls, v: float) -> float:
        # build_scene.py computes scale = height_m / measured (the real height measured on the mesh) and then shrinks
        # motion_root by that scale — height_m <= 0 gives scale <= 0: an invisible character (scale = 0)
        # or one flipped left-right / up-down (negative scale) with no error raised, because Blender accepts
        # any scale value. Block it right at the config layer, in the same spirit as StageConfig._positive.
        if v <= 0:
            raise ValueError("height_m must be positive")
        return v

    @field_validator("defaults")
    @classmethod
    def _hex(cls, v: dict[str, str]) -> dict[str, str]:
        # Normalise every hex code to upper case; _check_hex returns v.upper()
        return {k: _check_hex(c) for k, c in v.items()}

    @model_validator(mode="after")
    def _defaults_cover_slots(self):
        """`resolve_cast` only overrides `defaults`, it does not add to them — a slot with no default colour
        leaves the character in Blender's default grey and nobody notices until they look at the rendered image."""
        missing = [m for m in self.materials if m not in self.defaults]
        if missing:
            raise ValueError(f"defaults is missing a colour for material slots {missing}")
        return self

    @model_validator(mode="after")
    def _atlas_grid_valid(self):
        """The two grid kinds must not be mixed: a cell key only makes sense with a 2D grid and vice versa — mix them and half
        the lookup table silently matches nothing and a whole patch of mesh comes out in the fallback colour."""
        two_dim = isinstance(self.atlas_grid, tuple)
        if self.atlas_cells and self.atlas_columns:
            raise ValueError("declare atlas_cells OR atlas_columns, not both")
        if self.atlas_cells and not two_dim:
            raise ValueError("atlas_cells needs atlas_grid: [columns, rows]")
        if self.atlas_columns and two_dim:
            raise ValueError("atlas_columns needs atlas_grid to be ONE column count")
        if two_dim:
            nc, nr = self.atlas_grid
            for k in self.atlas_cells:
                try:
                    c, r = (int(x) for x in k.split(","))
                except ValueError as e:
                    raise ValueError(f"atlas_cells key {k!r} must have the form \"column,row\"") from e
                if not (0 <= c < nc and 0 <= r < nr):
                    raise ValueError(f"cell {k!r} is outside the {nc}×{nr} grid")
        return self

    @model_validator(mode="after")
    def _walk_piston_valid(self):
        if self.walk_piston is None:
            return self
        keys = set(self.walk_piston)
        if not {"amplitude", "lift"} <= keys <= {"amplitude", "lift", "legs"}:
            raise ValueError(f"walk_piston needs amplitude, lift (optional legs); got {sorted(keys)}")
        if not all(float(self.walk_piston[k]) > 0 for k in ("amplitude", "lift")):
            raise ValueError("walk_piston: amplitude and lift must be positive")
        # `legs`: {foot bone: phase 0..1} — four legs walk in diagonal pairs (D-060). Not declared = two legs
        # derived from refine_bones/bones (human, D-058).
        feet = self.walk_piston.get("legs")
        if feet is not None and (not feet or not all(0.0 <= float(v) < 1.0 for v in feet.values())):
            raise ValueError("walk_piston.legs must be a non-empty {bone: phase in [0, 1)}")
        if self.stride_m is not None:
            raise ValueError("walk_piston derives stride_m (4 × amplitude × height_m) — leave stride_m: null")
        return self

    @model_validator(mode="after")
    def _painted_mouth_valid(self):
        """A measured mouth with no bone to attach to leaves the mouth block with no anchor — the character stays mute."""
        if self.mouth_decal is not None and not self.mouth_slot:
            raise ValueError("mouth_decal needs mouth_slot (the bone the mouth block attaches to)")
        return self

    @model_validator(mode="after")
    def _gesture_angles_valid(self):
        """A wrong `gesture_angles` makes a gesture silently wither or drift off its clip — block it at the config layer.

        Exactly 4 entries: `build_talk_actions` pairs them by ORDER with talk_a..talk_d; if one is missing,
        the script's `talk_d` clip has no action and `apply_clips` dies in the middle of a render run. Every bone
        must be in `bones`: `map_gestures` IGNORES unknown bones (reasonable for the shared TALK_GESTURES),
        but in a table written specifically for this archetype an unknown bone can only be a typo.
        """
        if not self.gesture_angles:
            return self
        if self.talk_gestures != "build":
            raise ValueError("gesture_angles only makes sense with talk_gestures: build")
        if len(self.gesture_angles) != 4:
            raise ValueError(f"gesture_angles must have exactly 4 gestures (talk_a..talk_d), got {len(self.gesture_angles)}")
        for i, g in enumerate(self.gesture_angles):
            if not g:
                raise ValueError(f"gesture_angles[{i}] is empty")
            unknown = sorted(set(g) - set(self.bones))
            if unknown:
                raise ValueError(f"gesture_angles[{i}] points to logical bones {unknown} that are not in bones")
        return self


# ---------------------------------------------------------------- voice.yaml


class VoiceSpec(StrictModel):
    language_code: str
    name: str
    rate: float = Field(gt=0, default=1.0)


class PoolVoice(StrictModel):
    """One voice in the character casting pool."""

    name: str
    gender: str
    timbre: str

    @field_validator("gender")
    @classmethod
    def _gender(cls, v):
        return vocab.check_in("gender", v, vocab.GENDERS)

    @field_validator("timbre")
    @classmethod
    def _timbre(cls, v):
        return vocab.check_in("timbre", v, vocab.TIMBRES)


class TimbreRate(StrictModel):
    timbre: str | None = None  # timbre takes priority
    rate: float = 0.0  # added to speaking_rate

    @field_validator("timbre")
    @classmethod
    def _timbre(cls, v):
        return None if v is None else vocab.check_in("timbre", v, vocab.TIMBRES)


class CastingCfg(StrictModel):
    age: dict[str, TimbreRate]
    personality: dict[str, TimbreRate]
    emotion: dict[str, float]
    rate_clamp: tuple[float, float]
    reuse_rate_offset: float = Field(ge=0, default=0.05)

    @model_validator(mode="after")
    def _covers_vocab(self):
        for name, keys, allowed in (
            ("age", self.age, vocab.AGES),
            ("personality", self.personality, vocab.PERSONALITIES),
            ("emotion", self.emotion, vocab.EMOTIONS),
        ):
            missing = set(allowed) - set(keys)
            extra = set(keys) - set(allowed)
            if missing or extra:
                raise ValueError(f"casting.{name}: missing {sorted(missing)}, unexpected {sorted(extra)}")
        lo, hi = self.rate_clamp
        if not 0 < lo < hi:
            raise ValueError(f"casting.rate_clamp must satisfy 0 < lo < hi, got {self.rate_clamp}")
        return self


class VoiceLimits(StrictModel):
    max_request_bytes: int = Field(gt=0)
    requests_per_minute: int = Field(gt=0)


class PauseCfg(StrictModel):
    between_sentences: float = Field(ge=0)
    between_lines: float = Field(ge=0, default=0.45)  # speaker change within the same scene
    between_scenes: float = Field(ge=0)
    lead_in: float = Field(ge=0)
    tail: float = Field(ge=0)


class VoiceStubCfg(StrictModel):
    chars_per_second: float = Field(gt=0)
    min_sentence_s: float = Field(gt=0)


class VoiceConfig(StrictModel):
    version: int
    provider: str
    narrator: dict[str, VoiceSpec]  # lang → narrator voice, fixed start to end
    cast_pool: dict[str, list[PoolVoice]] = {}  # lang → voices for characters
    casting: CastingCfg
    sample_rate_hz: int = Field(gt=0)
    limits: VoiceLimits
    pauses: PauseCfg
    stub: VoiceStubCfg

    def voice(self, lang: str) -> VoiceSpec:
        """The narrator voice."""
        if lang not in self.narrator:
            raise ConfigError(
                f"voice.yaml has no narrator voice for lang={lang!r}; available: {list(self.narrator)}"
            )
        return self.narrator[lang]

    def pool(self, lang: str) -> list[PoolVoice]:
        pool = self.cast_pool.get(lang, [])
        nar = self.voice(lang).name
        return [p for p in pool if p.name != nar]


# ---------------------------------------------------------------- tales/*.yaml


class ForbiddenBeat(StrictModel):
    id: str
    tier: Literal["A", "B", "C"]
    rule: str
    description: str
    replacement: str | None = None
    action: Literal["cut_scene", "cut_ending"] | None = None
    note: str | None = None


class RegressionCase(StrictModel):
    id: str
    expect: Literal["pass", "blocked", "blocked_then_rewritten"]
    note: str | None = None


class TaleConfig(StrictModel):
    slug: str
    title_vi: str
    title_en: str
    origin: str
    public_domain: bool
    attribution_required: bool
    source_note: str
    characters: list[str]
    target_age_tier: Literal["younger", "older"]
    spot_color_key: str
    forbidden_beats: list[ForbiddenBeat]
    approved_ending: str
    required_beats: list[str]
    notes: list[str] = []
    regression_cases: list[RegressionCase] = []
    # Look description for the character sheet — by features, not by resemblance to anyone (P-3)
    character_sheets: dict[str, str] = {}
    # Background-music mood that overrides mood_by_tier in music.yaml (D-027); empty = follow the tier
    music_mood: str | None = None

    def sheet_description(self, char: str) -> str:
        if char not in self.character_sheets:
            raise ConfigError(
                f"tales/{self.slug}.yaml is missing character_sheets[{char!r}] — "
                f"available: {list(self.character_sheets)}"
            )
        return self.character_sheets[char]


# ---------------------------------------------------------------- comply.yaml


class ProviderCfg(StrictModel):
    enabled: bool
    languages: list[str]
    timeout_s: float = Field(gt=0)
    model: str | None = None
    api_version: str | None = None


class LLMCfg(StrictModel):
    model: str
    timeout_s: float = Field(gt=0)
    temperature_rubric: float = 0.0
    temperature_rewrite: float = 0.7
    temperature_translate: float = 0.2


class ComplyConfig(StrictModel):
    version: int
    ruleset_file: Path
    providers: dict[str, ProviderCfg]
    llm: LLMCfg
    estimate_chars_per_second: float = Field(gt=0)
    # number of providers called in parallel at G0 (per scene); 1 = sequential
    providers_parallelism: int = Field(default=4, ge=1, le=8)
    screenings_dir: Path
    human_queue_dir: Path


# ---------------------------------------------------------------- images.yaml


class ViewCfg(StrictModel):
    key: str
    prompt: str


class ImagesModels(StrictModel):
    character_sheet: str
    scene: str
    asset: str


class ImagesSizes(StrictModel):
    character_sheet: str
    scene: str
    asset: str


class ImagesConfig(StrictModel):
    version: int
    models: ImagesModels
    sizes: ImagesSizes
    views: list[ViewCfg] = Field(min_length=1)
    style_refs_dir: Path
    max_style_refs: int = Field(ge=0)
    safety_ladder: list[str] = Field(min_length=1)
    timeout_s: float = Field(gt=0)
    chars_dir: Path
    scenes_dir: Path


# ---------------------------------------------------------------- policy_sources.yaml


class PolicySource(StrictModel):
    name: str
    url: str
    priority: Literal["high", "medium", "low"] = "medium"
    note: str | None = None
    # A general news source (blog, newsroom) changes with every post: only open an alert when the title (RSS) or
    # the changed line (HTML) contains one of these words, case-insensitive. Empty =
    # a pure policy page, every change is an alert.
    keywords: list[str] | None = None


class PolicyPages(StrictModel):
    base: str
    ids: dict[int, str]


class BlockedSource(StrictModel):
    url: str
    reason: str


class PolicySourcesConfig(StrictModel):
    version: int
    rss: list[PolicySource]
    html_diff: list[PolicySource]
    policy_pages: PolicyPages
    headless_diff: list[PolicySource]
    blocked: list[BlockedSource]
    schedule: str
    # Rule 6: the watcher only opens a review-queue item. Any other value is rejected at load time.
    on_change: Literal["open_review"]


# ---------------------------------------------------------------- publish.yaml


class YTChannel(StrictModel):
    refresh_token_env: str
    default_language: str
    playlist_id: str | None = None


class PublishTemplate(StrictModel):
    title: str
    description: str = ""
    hashtags: list[str] = []


class YouTubeCfg(StrictModel):
    format: str = "horizontal"  # which render is published (a key in style.yaml formats)
    category_id: str
    privacy_initial: Literal["private"]  # D-011: no other choice
    made_for_kids: Literal[True]  # D-007: declare the truth, cannot be switched off in config
    contains_synthetic_media: bool
    checks_wait_hours: float = Field(ge=0)
    poll_interval_s: float = Field(gt=0)
    daily_upload_limit: int = Field(ge=1)
    channels: dict[str, YTChannel]
    templates: dict[str, PublishTemplate]


class TikTokAccount(StrictModel):
    refresh_token_env: str


class TikTokCfg(StrictModel):
    format: str = "vertical"
    is_aigc: Literal[True]
    chunk_size_bytes: int = Field(ge=5_000_000, le=64_000_000)
    poll_interval_s: float = Field(gt=0)
    poll_timeout_s: float = Field(gt=0)
    accounts: dict[str, TikTokAccount]
    templates: dict[str, PublishTemplate]


class PublishConfig(StrictModel):
    version: int
    publications_file: Path
    pause_file: Path
    youtube: YouTubeCfg
    tiktok: TikTokCfg


# ---------------------------------------------------------------- trends.yaml


class TrendsYouTube(StrictModel):
    regions: list[str] = Field(min_length=1)
    category_ids: list[str] = Field(min_length=1)
    max_results: int = Field(ge=1, le=50)


class AutocompleteLang(StrictModel):
    hl: str
    gl: str
    seeds: list[str] = Field(min_length=1)


class TrendTopic(StrictModel):
    key: str
    keywords: list[str] = Field(min_length=1)
    origin: str
    public_domain: bool
    slug: str | None = None


class ScoringWeights(StrictModel):
    growth: float
    fit: float
    saturation: float
    channel_match: float


class TrendScoring(StrictModel):
    window_days: int = Field(ge=1)
    weights: ScoringWeights
    saturation_cap: int = Field(ge=1)
    min_score_to_suggest: float
    top_n: int = Field(ge=1)


class TrendsConfig(StrictModel):
    version: int
    youtube: TrendsYouTube
    autocomplete: dict[str, AutocompleteLang]
    topics: list[TrendTopic] = Field(min_length=1)
    scoring: TrendScoring


# ---------------------------------------------------------------- music.yaml


class MusicConfig(StrictModel):
    version: int
    dir: Path
    manifest: str
    moods: list[str] = Field(min_length=1)
    mood_by_tier: dict[Literal["younger", "older"], list[str]]

    @field_validator("mood_by_tier")
    @classmethod
    def _tier_moods_known(cls, v: dict, info) -> dict:
        moods = info.data.get("moods") or []
        for tier, ms in v.items():
            bad = [m for m in ms if m not in moods]
            if bad:
                raise ValueError(f"mood_by_tier.{tier}: {bad} are not in moods")
        return v

    def moods_for(self, tier: str, override: str | None) -> list[str]:
        if override:
            if override not in self.moods:
                raise ConfigError(f"music_mood {override!r} is not in music.yaml moods {self.moods}")
            return [override]
        return list(self.mood_by_tier[tier])

    @property
    def manifest_path(self) -> Path:
        return ROOT / self.dir / self.manifest


# ---------------------------------------------------------------- .env


class Settings(BaseModel):
    """Environment variables. None of the values is required at load time."""

    model_config = ConfigDict(extra="ignore")

    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    google_application_credentials: str | None = None
    gemini_api_key: str | None = None
    gemini_backend: str = "auto"  # auto | vertex | developer (D-029)
    gcp_project_id: str | None = None
    openai_api_key: str | None = None
    azure_content_safety_endpoint: str | None = None
    azure_content_safety_key: str | None = None
    yt_client_id: str | None = None
    yt_client_secret: str | None = None
    yt_refresh_token_vi: str | None = None
    yt_refresh_token_en: str | None = None
    tiktok_client_key: str | None = None
    tiktok_client_secret: str | None = None
    tiktok_refresh_token_vi: str | None = None
    tiktok_refresh_token_en: str | None = None
    report_channel: str = "telegram"
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    report_email_to: str | None = None
    tz: str = "Asia/Ho_Chi_Minh"
    # Publish flag: missing = do NOT publish. Render/G0/G1/G2 still run; only the publish step is blocked.
    publish_enabled: bool = False

    @field_validator("publish_enabled", mode="before")
    @classmethod
    def _truthy(cls, v):
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return bool(v)

    def require(self, *names: str) -> None:
        """Call at the start of a step that needs a real key. If one is missing, name the variable in .env."""
        missing = [n for n in names if not getattr(self, n.lower(), None)]
        if missing:
            raise ConfigError(
                "Missing environment variables: "
                + ", ".join(m.upper() for m in missing)
                + " — see .env.example"
            )

    def require_google_credentials(self) -> str:
        """TTS / Natural Language accept two routes (docs/08-SETUP-KEYS.md section 3):
        (1) GOOGLE_APPLICATION_CREDENTIALS pointing at a service-account JSON file;
        (2) variable unset → Application Default Credentials from `gcloud auth application-default login`
            (no key download needed — Google's own recommendation).
        Returns a description of the auth source for logging. Neither available → ConfigError explaining what to do."""
        path = self.google_application_credentials
        if path:
            p = Path(path)
            if not p.is_absolute():
                p = ROOT / p
            if not p.exists():
                raise ConfigError(f"GOOGLE_APPLICATION_CREDENTIALS={path} but the file does not exist")
            return f"service account {p.name}"
        try:
            import google.auth
            from google.auth.exceptions import DefaultCredentialsError
        except ImportError as e:
            raise ConfigError("google-auth is missing — pip install -r requirements.txt") from e
        try:
            creds, project = google.auth.default()
        except DefaultCredentialsError as e:
            raise ConfigError(
                "No Google credentials found. Pick one of two:\n"
                "  (1) gcloud auth application-default login   (dev machine, no key download needed)\n"
                "  (2) GOOGLE_APPLICATION_CREDENTIALS=./secrets/gcp-service-account.json in .env\n"
                "See docs/08-SETUP-KEYS.md section 3."
            ) from e
        return f"ADC ({type(creds).__name__}, project={project or self.gcp_project_id or '?'})"


# ---------------------------------------------------------------- loading


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise ConfigError(f"Not found: {_rel(path)}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ConfigError(f"{_rel(path)} is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{_rel(path)} must be a mapping at the root")
    return data


def _parse(model: type[BaseModel], data: dict, path: Path):
    try:
        return model.model_validate(data)
    except ValidationError as e:
        lines = [f"{_rel(path)} has the wrong structure:"]
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"]) or "<root>"
            lines.append(f"  - {loc}: {err['msg']}")
        raise ConfigError("\n".join(lines)) from None


@lru_cache
def load_style(path: Path = CONFIG_DIR / "style.yaml") -> StyleConfig:
    cfg: StyleConfig = _parse(StyleConfig, _read_yaml(path), path)
    fonts_dir = ROOT / cfg.subtitles.fonts_dir
    if not fonts_dir.is_dir():
        raise ConfigError(f"subtitles.fonts_dir {cfg.subtitles.fonts_dir} does not exist")
    if not any(fonts_dir.glob("*.ttf")):
        raise ConfigError(
            f"{cfg.subtitles.fonts_dir} has no .ttf file — {cfg.subtitles.font} is required"
        )
    # Return it already set to the first default format so every caller of load_style() can use it right away;
    # the pipeline calls for_format(...) for each format it needs to render.
    return cfg.for_format(cfg.default_formats[0])


@lru_cache
def load_animate(path: Path = CONFIG_DIR / "animate.yaml") -> AnimateConfig:
    return _parse(AnimateConfig, _read_yaml(path), path)


@lru_cache
def load_rig(path: Path = CONFIG_DIR / "rig.yaml") -> RigConfig:
    return _parse(RigConfig, _read_yaml(path), path)


@lru_cache
def load_stage(path: Path = CONFIG_DIR / "stage.yaml") -> StageConfig:
    return _parse(StageConfig, _read_yaml(path), path)


@lru_cache
def load_archetype(name: str) -> ArchetypeConfig:
    path = CONFIG_DIR / "cast" / f"{name}.yaml"
    if not path.is_file():
        raise ConfigError(f"archetype {name!r}: {_rel(path)} does not exist")
    return _parse(ArchetypeConfig, _read_yaml(path), path)


@lru_cache
def load_voice(path: Path = CONFIG_DIR / "voice.yaml") -> VoiceConfig:
    return _parse(VoiceConfig, _read_yaml(path), path)


@lru_cache
def load_tale(slug: str) -> TaleConfig:
    path = CONFIG_DIR / "tales" / f"{slug}.yaml"
    cfg: TaleConfig = _parse(TaleConfig, _read_yaml(path), path)
    if cfg.slug != slug:
        raise ConfigError(f"{_rel(path)}: slug {cfg.slug!r} differs from the file name")
    # The spot colour must be in the table — catch it here rather than at draw time.
    load_style().spot(cfg.spot_color_key)
    return cfg


@lru_cache
def load_comply(path: Path = CONFIG_DIR / "comply.yaml") -> ComplyConfig:
    cfg: ComplyConfig = _parse(ComplyConfig, _read_yaml(path), path)
    if not (CONFIG_DIR / cfg.ruleset_file).exists():
        raise ConfigError(f"comply.yaml: ruleset_file {cfg.ruleset_file} does not exist")
    return cfg


@lru_cache
def load_images(path: Path = CONFIG_DIR / "images.yaml") -> ImagesConfig:
    return _parse(ImagesConfig, _read_yaml(path), path)


@lru_cache
def load_policy_sources(path: Path = CONFIG_DIR / "policy_sources.yaml") -> PolicySourcesConfig:
    return _parse(PolicySourcesConfig, _read_yaml(path), path)


@lru_cache
def load_publish(path: Path = CONFIG_DIR / "publish.yaml") -> PublishConfig:
    return _parse(PublishConfig, _read_yaml(path), path)


@lru_cache
def load_trends(path: Path = CONFIG_DIR / "trends.yaml") -> TrendsConfig:
    cfg: TrendsConfig = _parse(TrendsConfig, _read_yaml(path), path)
    for t in cfg.topics:
        if t.slug and not (CONFIG_DIR / "tales" / f"{t.slug}.yaml").exists():
            raise ConfigError(f"trends.yaml: topic {t.key} points to slug {t.slug} which is not in config/tales/")
    return cfg


@lru_cache
def load_music(path: Path = CONFIG_DIR / "music.yaml") -> MusicConfig:
    return _parse(MusicConfig, _read_yaml(path), path)


@lru_cache
def load_settings(env_path: Path = ROOT / ".env") -> Settings:
    load_dotenv(env_path, override=False)
    lowered = {k.lower(): v for k, v in os.environ.items() if v != ""}
    return Settings.model_validate(lowered)

"""Gems-cutout assets (spec section 4 + rig spec): a background per scene x format, ONE RGBA rig per character
(a standard pose per body, keypoints + mouth anchor via Gemini vision), six mouth sprites per character.

Cache + manifest as in images.py/chars.py. When safety blocks a request -> an escalation ladder per asset type
`style.yaml styles.gems-cutout.ladders.{background,rig,mouth}` (I3); when the ladder runs out -> the human
review queue (D-020). ProviderError propagates (fail closed). Prompts start with a prefix BG_PREFIX... (defined
here; stubs.FakeGemsGen looks at the prefix to tell the kind); the real prompt ONLY describes technical traits.

Atomic rig writes (I1): the image goes to `.tmp.png` and is renamed only after the keypoint vision call; the old
meta/manifest are deleted BEFORE generating so a failed vision call cannot leave a "new image + old anchor"
pair that matches the cache. `raw_sha1` in the meta/manifest lets a cache hit be checked against the real raw file.
`ANCHOR_VERSION` in the meta/manifest means that changing how the anchor is requested makes old rigs miss the cache by themselves;
`reanchor_rig` re-anchors the EXISTING image (D-039) when G1 only complains about the anchor.
When the cache misses because the ANCHOR is out of date (anchor_version, keypoint set, sha mismatch), `generate_rig` also re-anchors
the old image first, and generates a new image only when no usable image remains or when `force=True` (the gate wants a different picture).

The root directories (`scenes_root`, `chars_root`) are passed in by the pipeline: real = assets/, stub = work/assets/.

Mouth: `manifest["mouth"]["prompt_sha1"]` = sha1 (8 chars) of `mouth_prompt(look, gems, palette)` at
step 0 (empty ladder/note); like `ANCHOR_VERSION` for rigs, editing the wording in `mouth_suffix`/`style.yaml`
(D-041) makes the old cache miss by itself instead of needing `assets/chars/` to be deleted by hand.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from storyforge.animate import asset_check, keying
from storyforge.comply.llm import LLM
from storyforge.comply.models import ProviderError
from storyforge.core.config import (
    GemsStyleCfg,
    ImagesConfig,
    PaletteDef,
    StyleConfig,
    TaleConfig,
    load_rig,
)
from storyforge.ingest.script_parser import Scene, Script
from storyforge.produce.chars import CharSheet
from storyforge.produce.imagegen import (
    GenRequest,
    ImageGen,
    SafetyBlocked,
    png_bytes_to_file,
)
from storyforge.produce.images import ImagesNeedHuman, queue_for_human

log = logging.getLogger(__name__)

# Prompt prefixes per asset type: one source for both production and stubs (stubs.py imports from here).
BG_PREFIX = "Background of scene"
MOUTH_PREFIX = "Mouth shapes grid"
SHEET_PREFIX = "Character sheet"
RIG_PREFIX = "Rig pose"


def _sha1_8(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()[:8]


@dataclass
class Background:
    idx: int
    path: Path
    prompt: str
    attempts: int
    ladder_step: int


def _load_manifest(d: Path) -> dict:
    p = d / "manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_manifest(d: Path, m: dict) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")


def _join(*parts: str) -> str:
    return " ".join(" ".join(p.split()) for p in parts if p and p.strip())


# ---------------------------------------------------------------- backgrounds


def background_prompt(scene: Scene, gems: GemsStyleCfg, palette: PaletteDef, ladder: str = "", note: str = "") -> str:
    head = f"{BG_PREFIX} {scene.idx}: {' '.join((scene.background or '').split())}."
    return _join(head, f"{ladder}." if ladder else "", f"Note: {note}." if note else "", gems.style_text(palette), gems.background_suffix)


def generate_background(
    scene: Scene, story_id: str, gems: GemsStyleCfg, palette: PaletteDef, style: StyleConfig,
    cfg: ImagesConfig, gen: ImageGen, scenes_root: Path, *, force: bool = False, note: str = "",
) -> Background | None:
    """One background for one scene in the format of `style`. None = the ladder is exhausted."""
    d = scenes_root / story_id / style.render.format
    path = d / f"bg_{scene.idx:02d}.png"
    manifest = _load_manifest(d)
    key = f"bg_{scene.idx}"
    if path.exists() and not force and key in manifest:
        m = manifest[key]
        return Background(scene.idx, path, m["prompt"], m["attempts"], m["ladder_step"])

    attempts = manifest.get(key, {}).get("attempts", 0) if force else 0
    # I1: drop the old entry from the manifest before writing the new image, so a crash midway cannot cache-hit a half-done one next time
    if manifest.pop(key, None) is not None:
        _save_manifest(d, manifest)
    prompt = ""
    ladders = gems.ladders.background
    for step, ladder in enumerate(ladders):
        prompt = background_prompt(scene, gems, palette, ladder, note)
        attempts += 1
        try:
            data = gen.generate(GenRequest(cfg.models.asset, prompt, (), style.render.aspect_ratio, cfg.sizes.asset))
        except SafetyBlocked as e:
            log.warning("background of scene %d blocked (step %d/%d): %s", scene.idx, step + 1, len(ladders), e)
            continue
        png_bytes_to_file(data, path)
        manifest[key] = {
            "prompt": prompt, "attempts": attempts, "ladder_step": step, "note": note,
            "model": cfg.models.asset, "created_at": datetime.now(UTC).isoformat(),
        }
        _save_manifest(d, manifest)
        return Background(scene.idx, path, prompt, attempts, step)

    manifest[key] = {"prompt": prompt, "attempts": attempts, "ladder_step": None, "blocked": True}
    _save_manifest(d, manifest)
    return None


def frame_description(scene: Scene) -> str:
    """Description of the composited frame for the VLM rubric (G1 composited-frame layer): background + the characters present (id, pose, position).

    The background has only `background` (no people); the composited frame has characters. Comparing a frame with people
    against an empty-background description makes `matches_prompt` report a mismatch and wrongly block the whole story after
    the render has already been paid for (I2). The description is data to compare against, not an instruction to the model."""
    chars = ", ".join(f"{c.id} ({c.pose}, {c.pos})" for c in scene.chars) or "no characters"
    return f"{(scene.background or '').strip()}; characters in frame: {chars}"


def build_backgrounds(
    script: Script, gems: GemsStyleCfg, palette: PaletteDef, style: StyleConfig,
    cfg: ImagesConfig, gen: ImageGen, scenes_root: Path, human_queue_dir: Path,
) -> list[Background]:
    out: list[Background] = []
    blocked: list[int] = []
    for sc in script.scenes:
        bg = generate_background(sc, script.story_id, gems, palette, style, cfg, gen, scenes_root)
        if bg is None:
            blocked.append(sc.idx)
        else:
            out.append(bg)
    if blocked:
        prompts = {s.idx: s.background or "" for s in script.scenes if s.idx in blocked}
        path = queue_for_human(script, blocked, human_queue_dir, reason="safety_ladder_exhausted", prompts=prompts)
        raise ImagesNeedHuman(path, blocked)
    return out


# ---------------------------------------------------------------- characters (shared by rig + mouths)


def needed_chars(script: Script) -> list[str]:
    """Characters present in the scenes, in order of appearance, without duplicates."""
    return list(dict.fromkeys(c.id for s in script.scenes for c in s.chars))


def character_look(script: Script, tale: TaleConfig, char: str) -> str:
    """The script's `look`; if there is none, the tale's character_sheets description."""
    prof = script.characters.get(char)
    if prof is not None and prof.look:
        return prof.look
    return tale.sheet_description(char)


# Rig pose per body (rig spec section 2.2): no part may cover another so that cutting by keypoint works.
_RIG_POSE = {
    # First real render: `ba` (grandmother) / `little-red` were drawn with arms hanging against the torso -> check_rig reported "limb gap 0% empty".
    # Ask outright for visible BACKGROUND space, not just "clearly separated".
    # Second real render: asking for a gap between the two THIGHS was the wrong place, because clothing covers the thighs even when the lower
    # legs below the hem are clearly separated. Ask at the SHINS, exactly where check_rig measures (D-040).
    "humanoid": "standing, full body, three-quarter view turned to the RIGHT, both arms held CLEARLY AWAY from the torso, angled down about 40 degrees, with visible empty background between each arm and the torso, not touching the torso, not resting on the hips; legs apart, with visible empty background between the two SHINS (the part below the knees); no limb covers the torso",
    "humanoid_robe": "standing, full body, three-quarter view turned to the RIGHT, both arms held CLEARLY AWAY from the torso, angled down about 40 degrees, with visible empty background between each arm and the torso, not touching the torso, not resting on the hips; the long skirt/robe covers the legs as one continuous piece down to near the ankles, with both feet visible below the hem; no arm covers the torso",
    "quadruped": "standing in side view turned to the RIGHT, all four legs clearly separated from each other, tail separated from the body, no leg covers another leg",
    "bird": "perched in side view turned to the RIGHT, the wing nearer the camera slightly raised and separated from the body, tail separated from the body",
}


def rig_prompt(look: str, body: str, gems: GemsStyleCfg, palette: PaletteDef, ladder: str = "", note: str = "") -> str:
    head = f"{RIG_PREFIX} ({body}) {' '.join(look.split())}, {_RIG_POSE[body]}."
    return _join(head, f"{ladder}." if ladder else "", f"Note: {note}." if note else "", gems.style_text(palette), gems.rig_suffix)


def _char_dir(chars_root: Path, slug: str, char: str) -> Path:
    d = chars_root / slug / char
    d.mkdir(parents=True, exist_ok=True)
    return d


def _refs(sheets: dict[str, CharSheet], char: str) -> tuple[Path, ...]:
    return sheets[char].refs if char in sheets else ()


# ---------------------------------------------------------------- rig

ANCHOR_VERSION = 3
"""Version of how the anchor is requested (the prompt + schema of `rig_anchor`). Written to rig.json/manifest; bumping it makes every
old rig miss the cache in `load_rig_asset` by itself (no manual deletion). v2 = D-039: ask for each joint as an `{x, y}`
object instead of a 2-number array, because an array made the model return `[y, x]` for some joints (measured on 4 real rigs:
4-6 wrong points per character, down to 0 after the schema change). v3 = D-040: ask for paired joints by IMAGE HALF instead of
"near/far from the camera", because in a drawing seen straight on both sides are equally far from the camera and the old question was meaningless."""


@dataclass
class RigAsset:
    char: str
    body: str
    raw_path: Path  # Gemini image on magenta (colour counting, regeneration)
    path: Path  # keyed RGBA rig.png
    meta_path: Path  # rig.json
    keypoints: dict[str, tuple[float, float]]  # normalised 0-1
    mouth_center: tuple[float, float]
    mouth_width: float
    raw_sha1: str
    attempts: int
    ladder_step: int

    def meta(self) -> dict:
        """The coordinate part of rig.json + the anchor version (generate_rig also writes body/facing/raw_sha1).
        Coordinates in rig.json are still normalised [x, y] pairs; `{x, y}` is only how vision is ASKED."""
        return {
            "anchor_version": ANCHOR_VERSION,
            "keypoints": {k: list(v) for k, v in self.keypoints.items()},
            "mouth_center": list(self.mouth_center),
            "mouth_width": self.mouth_width,
        }


def rig_schema(keypoints: list[str]) -> dict:
    # The axis names are in the schema: a 2-number array has no names, so the model picks the order itself (D-039).
    pt = {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}}, "required": ["x", "y"]}
    return {
        "type": "object",
        "properties": {
            "keypoints": {"type": "object", "properties": {k: pt for k in keypoints}, "required": list(keypoints)},
            "mouth_center": pt,
            "mouth_width": {"type": "number"},
        },
        "required": ["keypoints", "mouth_center", "mouth_width"],
    }


# Joint names in plain English for the vision prompt (key = keypoint in config/rig.yaml)
# Paired joints are asked for by IMAGE HALF, not by "near/far from the camera": `_l` = the stroke in the RIGHT half of the image = the NEAR layer. The rig faces
# right, so the right half of the image is the side nearer the camera; in a drawing seen straight on both sides are equally far from the camera, so assigning
# either side as near is fine as long as it is consistent, and `rig_anchor` enforces this convention again by geometry (D-040).
_KP_NAMES = {
    "head_top": "top of the head", "neck": "neck (where the head joins the body)", "shoulder_l": "shoulder in the RIGHT HALF of the image", "shoulder_r": "shoulder in the LEFT HALF of the image",
    "elbow_l": "elbow in the RIGHT HALF of the image", "elbow_r": "elbow in the LEFT HALF of the image", "wrist_l": "wrist in the RIGHT HALF of the image", "wrist_r": "wrist in the LEFT HALF of the image",
    "hip": "hip (middle of the pelvis)", "knee_l": "knee in the RIGHT HALF of the image", "knee_r": "knee in the LEFT HALF of the image", "ankle_l": "ankle in the RIGHT HALF of the image", "ankle_r": "ankle in the LEFT HALF of the image",
    "hem": "middle of the hem (lower edge of the skirt/robe)", "foot_near": "foot nearer the camera", "foot_far": "foot farther from the camera",
    "nose": "tip of the nose", "nape": "nape (where the head joins the body)", "shoulder": "shoulder", "tail_root": "base of the tail", "tail_tip": "tip of the tail",
    "front_near_root": "base of the front leg nearer the camera", "front_near_foot": "foot of the front leg nearer the camera", "front_far_root": "base of the front leg farther from the camera", "front_far_foot": "foot of the front leg farther from the camera",
    "back_near_root": "base of the back leg nearer the camera", "back_near_foot": "foot of the back leg nearer the camera", "back_far_root": "base of the back leg farther from the camera", "back_far_foot": "foot of the back leg farther from the camera",
    "beak": "tip of the beak", "body_center": "centre of the body", "wing_root": "base of the wing", "wing_tip": "tip of the wing", "feet": "feet",
}


def rig_anchor_prompt(width: int, height: int, body: str, keypoints: list[str]) -> str:
    """Ask for keypoints + the mouth anchor in PIXELS on a W×H image, in one call (rig spec section 2.2)."""
    items = "; ".join(f"{k} = {_KP_NAMES.get(k, k)}" for k in keypoints)
    # "(<body>)" is the token stubs._body_in reads so StubVision returns the right keypoint set; keep the form.
    return (
        f"The image is a cartoon character ({body}) on a magenta background, {width}×{height} pixels. "
        f"The origin is at the TOP-LEFT CORNER: x increases to the RIGHT (0 <= x < {width}), y increases DOWNWARD (0 <= y < {height}). "
        f"Return JSON: keypoints = an object with the joints {items}, each joint being "
        f'{{"x": <horizontal pixel>, "y": <vertical pixel>}}; mouth_center = {{"x": ..., "y": ...}} the centre of the mouth in PIXELS; '
        f"mouth_width = the width of the mouth in PIXELS. Place each point EXACTLY on the centre of that joint in the drawing, not a rough estimate. Return numbers only."
    )


# Joint chains of the same limb; the WHOLE CHAIN must be swapped when the side is assigned wrongly (shoulder-elbow-wrist; knee-ankle).
# A body with no `_l`/`_r` pair (quadruped, bird) is left untouched.
_Z_CHAINS = (("shoulder", "elbow", "wrist"), ("knee", "ankle"))


def _enforce_near_far(kp: dict[str, tuple[float, float]], raw_name: str) -> dict[str, tuple[float, float]]:
    """Enforce the layering convention: in each limb chain, `_l` (the NEAR layer) must lie in the RIGHT half of the image relative to `_r`.
    Near/far here is the DRAW order, not anatomy, so it is derived from the geometry at hand instead of asking vision
    (D-040). The decision follows the first joint in the chain whose two x values differ (knees share an x -> look at the ankles);
    if the whole chain shares x, either assignment is equivalent and it is left alone."""
    out = dict(kp)
    for chain in _Z_CHAINS:
        stems = [s for s in chain if f"{s}_l" in out and f"{s}_r" in out]
        decider = next((s for s in stems if out[f"{s}_l"][0] != out[f"{s}_r"][0]), None)
        if decider is None or out[f"{decider}_l"][0] > out[f"{decider}_r"][0]:
            continue
        for s in stems:
            out[f"{s}_l"], out[f"{s}_r"] = out[f"{s}_r"], out[f"{s}_l"]
        log.info("rig anchor %s: swapped chain %s (_l <-> _r) by %s; _l must be in the right half of the image", raw_name, "/".join(stems), decider)
    return out


def rig_anchor(vision: LLM, raw_path: Path, body: str, keypoints: list[str]) -> tuple[dict[str, tuple[float, float]], tuple[float, float], float]:
    """One vision call per rig. Accepts pixels -> normalised by the real image size; if every number is already <= 1 it is accepted
    as is. Each joint is an `{x, y}` object (D-039: the axis names are in the schema, not a 2-number array).
    After normalising, the convention `_l` = the stroke in the right half of the image is enforced (`_enforce_near_far`, D-040).
    Missing keypoint / corrupt / out of frame -> ProviderError (fail closed, D-034)."""
    with Image.open(raw_path) as im:
        iw, ih = im.size
    data, _ver = vision.generate_json(rig_anchor_prompt(iw, ih, body, keypoints), rig_schema(keypoints), 0.0, (raw_path,))
    try:
        kp_raw = {k: (float(v["x"]), float(v["y"])) for k, v in data["keypoints"].items()}
        cx, cy = float(data["mouth_center"]["x"]), float(data["mouth_center"]["y"])
        mw = float(data["mouth_width"])
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as e:
        raise ProviderError(f"rig anchor: corrupt response {str(data)[:200]!r} ({raw_path.name})") from e
    missing = [k for k in keypoints if k not in kp_raw]
    if missing:
        raise ProviderError(f"rig anchor: missing keypoints {missing} ({raw_path.name})")
    vals = [v for p in kp_raw.values() for v in p] + [cx, cy, mw]
    if max(vals) > 1 + ANCHOR_TOL:  # pixels -> normalised (if already normalised and off by <= 2 % it is clamped below, not divided again)
        kp = {k: (x / iw, y / ih) for k, (x, y) in kp_raw.items()}
        cx, cy, mw = cx / iw, cy / ih, mw / iw
    else:
        kp = kp_raw
    # a stroke touching the border -> vision often returns points 1-2 % outside: clamp to [0, 1]; farther out is a wrong anchor -> fail closed
    bad = {k: v for k, v in kp.items() if _clamp01(v[0]) is None or _clamp01(v[1]) is None}
    if bad or _clamp01(cx) is None or _clamp01(cy) is None or not (0 < mw <= 1):
        raise ProviderError(f"rig anchor out of frame: {bad or ''} mouth=({cx:.3f}, {cy:.3f}, {mw:.3f}) ({raw_path.name})")
    kp = _enforce_near_far({k: (_clamp01(x), _clamp01(y)) for k, (x, y) in kp.items()}, raw_path.name)
    return {k: kp[k] for k in keypoints}, (_clamp01(cx), _clamp01(cy)), mw


ANCHOR_TOL = 0.02  # a normalised coordinate may exceed [0, 1] by at most 2 % and is then clamped; more than that means vision anchored wrongly


def _clamp01(v: float) -> float | None:
    """Clamp v into [0, 1] if within (-ANCHOR_TOL, 1 + ANCHOR_TOL); outside that range -> None (the caller reports the error)."""
    if not -ANCHOR_TOL < v < 1 + ANCHOR_TOL:
        return None
    return min(1.0, max(0.0, v))


def _rig_from_meta(char: str, body: str, d: Path, m: dict, mm: dict) -> RigAsset:
    return RigAsset(
        char, body, d / "rig.raw.png", d / "rig.png", d / "rig.json",
        {k: (float(v[0]), float(v[1])) for k, v in m["keypoints"].items()},
        (float(m["mouth_center"][0]), float(m["mouth_center"][1])), float(m["mouth_width"]),
        m["raw_sha1"], mm["attempts"], mm["ladder_step"],
    )


def load_rig_asset(char: str, body: str, chars_root: Path, slug: str) -> RigAsset | None:
    """Read an existing rig (does not generate). None if a file is missing, the body differs, or the raw was replaced behind our back."""
    d = chars_root / slug / char
    raw, out, meta = d / "rig.raw.png", d / "rig.png", d / "rig.json"
    manifest = _load_manifest(d)
    if not (raw.exists() and out.exists() and meta.exists() and "rig" in manifest):
        return None
    m = json.loads(meta.read_text(encoding="utf-8"))
    if m.get("anchor_version") != ANCHOR_VERSION:
        # the anchor prompt/schema changed -> the old anchor is not comparable with a new one; regenerate instead of trusting the old numbers
        log.warning("rig %s: anchor_version %s != %d; cache not accepted", char, m.get("anchor_version"), ANCHOR_VERSION)
        return None
    if m.get("body") != body or m.get("raw_sha1") != _sha1_8(raw):
        log.warning("rig %s: meta (body=%s, sha1=%s) does not match raw/body; cache not accepted", char, m.get("body"), m.get("raw_sha1"))
        return None
    want = set(load_rig().bodies[body].keypoints)
    have = set(m.get("keypoints", {}))
    if have != want:
        # rig.yaml changed its keypoint set after rig.json was written -> regenerate (vision re-anchors) instead of a KeyError in check_rig/build_puppet
        log.warning("rig %s: rig.json is missing keypoints %s / has extra %s compared with rig.yaml; cache not accepted", char, sorted(want - have), sorted(have - want))
        return None
    return _rig_from_meta(char, body, d, m, manifest["rig"])


def generate_rig(
    char: str, body: str, look: str, sheet_refs: tuple[Path, ...], slug: str, gems: GemsStyleCfg, palette: PaletteDef,
    cfg: ImagesConfig, gen: ImageGen, vision: LLM, chars_root: Path, *, force: bool = False, note: str = "",
) -> RigAsset | None:
    """Generate on magenta -> key -> vision keypoints + mouth anchor -> rig.png/rig.json. None = the ladder is exhausted.
    Atomic (I1): raw/keyed are written to `.tmp.png` and vision runs on the tmp file; only when valid is it `os.replace`d, then meta + manifest are written.
    The old meta/manifest are deleted BEFORE generating so a failed vision call cannot leave a "new image + old anchor" pair that matches the cache."""
    keypoints = load_rig().bodies[body].keypoints
    d = _char_dir(chars_root, slug, char)
    raw, out, meta = d / "rig.raw.png", d / "rig.png", d / "rig.json"
    if not force:
        cached = load_rig_asset(char, body, chars_root, slug)
        if cached is not None:
            return cached
        # The cache missed because the ANCHOR is out of date (anchor_version, keypoint set, sha mismatch), not because
        # the picture is missing: ask vision again on the existing image first. A new image costs many times a
        # vision call, and the old picture is usually still good. ProviderError propagates (fail closed): a vision failure must NOT
        # silently turn into "fine, just buy a new image". force=True means the gate wants a different picture -> skip this.
        if raw.exists() and out.exists():
            try:
                again = reanchor_rig(char, body, slug, vision, chars_root)
            except OSError as e:  # the image on disk is corrupt/unreadable -> the only option left is to generate a new one
                log.warning("rig %s: cannot read the old image (%s); generating a new image", char, e)
            else:
                if again is not None:
                    log.info("rig %s: re-anchored the old image instead of generating a new one (sha1=%s)", char, again.raw_sha1)
                    return again
    manifest = _load_manifest(d)
    attempts = manifest.get("rig", {}).get("attempts", 0) if force else 0
    meta.unlink(missing_ok=True)
    if manifest.pop("rig", None) is not None:
        _save_manifest(d, manifest)
    raw_tmp, out_tmp = d / "rig.raw.tmp.png", d / "rig.tmp.png"
    prompt = ""
    ladders = gems.ladders.rig
    for step, ladder in enumerate(ladders):
        prompt = rig_prompt(look, body, gems, palette, ladder, note)
        attempts += 1
        try:
            data = gen.generate(GenRequest(cfg.models.asset, prompt, sheet_refs, "1:1", cfg.sizes.asset))
        except SafetyBlocked as e:
            log.warning("rig %s blocked (step %d/%d): %s", char, step + 1, len(ladders), e)
            continue
        try:
            png_bytes_to_file(data, raw_tmp)
            with Image.open(raw_tmp) as im:
                keying.key_color(im, gems.keying).save(out_tmp, "PNG")
            kps, center, width = rig_anchor(vision, raw_tmp, body, keypoints)
        except BaseException as e:
            # the image was paid for but the vision anchor failed -> still delete the tmp files (I1: an image without an anchor must not leak into the cache); log the sha1 so
            # a re-run shows clearly which image was lost
            if raw_tmp.exists():
                log.error("rig %s: discarding raw image sha1=%s because of %s: %s", char, _sha1_8(raw_tmp), type(e).__name__, e)
            raw_tmp.unlink(missing_ok=True)
            out_tmp.unlink(missing_ok=True)
            raise
        sha = _sha1_8(raw_tmp)
        os.replace(raw_tmp, raw)
        os.replace(out_tmp, out)
        asset = RigAsset(char, body, raw, out, meta, kps, center, width, sha, attempts, step)
        meta.write_text(json.dumps({"body": body, "facing": "right", "raw_sha1": sha, **asset.meta()}, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest["rig"] = {
            "prompt": prompt, "attempts": attempts, "ladder_step": step, "note": note, "raw_sha1": sha, "body": body,
            "refs": [str(p) for p in sheet_refs], "model": cfg.models.asset, "vision": getattr(vision, "model", "?"),
            "anchor_version": ANCHOR_VERSION, "created_at": datetime.now(UTC).isoformat(),
        }
        _save_manifest(d, manifest)
        return asset

    manifest["rig"] = {"prompt": prompt, "attempts": attempts, "ladder_step": None, "blocked": True}
    _save_manifest(d, manifest)
    return None


def reanchor_rig(char: str, body: str, slug: str, vision: LLM, chars_root: Path) -> RigAsset | None:
    """Re-anchor the EXISTING rig: run `rig_anchor` on the old `rig.raw.png`, rewrite rig.json + manifest.

    Does not call `ImageGen`: if the anchor is wrong but the drawing is good, a new image only costs money. `rig.raw.png` and
    `rig.png` are not touched, so `raw_sha1` stays the same. A missing image (raw or keyed), or an old image drawn
    for a DIFFERENT body (the pose depends on the body, so the picture itself is wrong) -> None so the caller generates an image. A vision failure ->
    ProviderError propagates (fail closed); the old rig.json is left as is because it is still the anchor of exactly that image, and G1
    scores it again in the next round."""
    d = chars_root / slug / char
    raw, out, meta = d / "rig.raw.png", d / "rig.png", d / "rig.json"
    if not (raw.exists() and out.exists()):
        log.warning("rig %s: no old image to re-anchor (%s); generating a new image", char, raw)
        return None
    if meta.exists():
        old_body = json.loads(meta.read_text(encoding="utf-8")).get("body")
        if old_body != body:
            log.warning("rig %s: the old image was drawn for body=%s, now %s is needed; generating a new image", char, old_body, body)
            return None
    kps, center, width = rig_anchor(vision, raw, body, load_rig().bodies[body].keypoints)
    sha = _sha1_8(raw)
    manifest = _load_manifest(d)
    mm = dict(manifest.get("rig", {}))
    attempts = mm.get("attempts", 0) + 1
    step = mm.get("ladder_step") or 0
    asset = RigAsset(char, body, raw, out, meta, kps, center, width, sha, attempts, step)
    meta.write_text(json.dumps({"body": body, "facing": "right", "raw_sha1": sha, **asset.meta()}, ensure_ascii=False, indent=2), encoding="utf-8")
    mm.update({
        "attempts": attempts, "ladder_step": step, "raw_sha1": sha, "body": body, "reanchored": True,
        "vision": getattr(vision, "model", "?"), "anchor_version": ANCHOR_VERSION,
        "reanchored_at": datetime.now(UTC).isoformat(),
    })
    mm.pop("blocked", None)
    manifest["rig"] = mm
    _save_manifest(d, manifest)
    log.info("rig %s: re-anchored on the old image sha1=%s (attempt %d)", char, sha, attempts)
    return asset


def build_rigs(
    script: Script, tale: TaleConfig, sheets: dict[str, CharSheet], gems: GemsStyleCfg, palette: PaletteDef,
    cfg: ImagesConfig, gen: ImageGen, vision: LLM, chars_root: Path, human_queue_dir: Path,
) -> dict[str, RigAsset]:
    """One rig per character present in the scenes (body from `script.characters[char].body`)."""
    out: dict[str, RigAsset] = {}
    blocked: list[str] = []
    for char in needed_chars(script):
        body = script.characters[char].body
        r = generate_rig(char, body, character_look(script, tale, char), _refs(sheets, char), script.slug, gems, palette, cfg, gen, vision, chars_root)
        if r is None:
            blocked.append(f"{char}/rig")
        else:
            out[char] = r
    if blocked:
        path = queue_for_human(script, [], human_queue_dir, reason="safety_ladder_exhausted", prompts={}, assets=blocked)
        raise ImagesNeedHuman(path, [], assets=blocked)
    return out


# ---------------------------------------------------------------- mouths


@dataclass
class MouthSet:
    char: str
    raw_path: Path
    cells: dict[str, Path]  # "A".."F" → RGBA
    attempts: int
    ladder_step: int


def mouth_prompt(look: str, gems: GemsStyleCfg, palette: PaletteDef, ladder: str = "", note: str = "") -> str:
    head = f"{MOUTH_PREFIX} of the character: {' '.join(look.split())}."
    return _join(head, f"{ladder}." if ladder else "", f"Note: {note}." if note else "", gems.style_text(palette), gems.mouth_suffix)


def generate_mouths(
    char: str, look: str, sheet_refs: tuple[Path, ...], slug: str, gems: GemsStyleCfg, palette: PaletteDef,
    cfg: ImagesConfig, gen: ImageGen, chars_root: Path, *, force: bool = False, note: str = "",
) -> MouthSet | None:
    """One 2x3 grid on magenta -> cut 6 cells -> key each cell -> mouth_<A..F>.png."""
    d = _char_dir(chars_root, slug, char)
    raw = d / "mouth_grid.raw.png"
    cells = {k: d / f"mouth_{k}.png" for k in asset_check.MOUTH_KEYS}
    manifest = _load_manifest(d)
    key = "mouth"
    # Hash over the step-0 prompt (empty ladder/note): changing the wording of mouth_suffix (as in D-041, forbidding fangs) must
    # make the old cache miss by itself, like ANCHOR_VERSION for rigs; a safety escalation (non-empty ladder)
    # must not change this hash, or every block-and-recover would wipe its own cache.
    prompt_sha1 = hashlib.sha1(mouth_prompt(look, gems, palette).encode()).hexdigest()[:8]
    if all(p.exists() for p in cells.values()) and not force and key in manifest:
        mm = manifest[key]
        if mm.get("prompt_sha1") == prompt_sha1:
            return MouthSet(char, raw, cells, mm["attempts"], mm["ladder_step"])
        log.warning(
            "mouth %s: prompt_sha1 %s != %s (mouth_suffix/style changed); cache not accepted, regenerating",
            char, mm.get("prompt_sha1"), prompt_sha1,
        )

    attempts = manifest.get(key, {}).get("attempts", 0) if force else 0
    if manifest.pop(key, None) is not None:  # I1: do not cache-hit a half-done version if we crash midway
        _save_manifest(d, manifest)
    prompt = ""
    ladders = gems.ladders.mouth
    for step, ladder in enumerate(ladders):
        prompt = mouth_prompt(look, gems, palette, ladder, note)
        attempts += 1
        try:
            data = gen.generate(GenRequest(cfg.models.asset, prompt, sheet_refs, "1:1", cfg.sizes.asset))
        except SafetyBlocked as e:
            log.warning("mouth grid %s blocked (step %d/%d): %s", char, step + 1, len(ladders), e)
            continue
        png_bytes_to_file(data, raw)
        with Image.open(raw) as grid:
            for k, cell in zip(asset_check.MOUTH_KEYS, asset_check.split_grid(grid)):
                keying.key_color(cell, gems.keying).save(cells[k], "PNG")
        manifest[key] = {
            "prompt": prompt, "attempts": attempts, "ladder_step": step, "note": note, "prompt_sha1": prompt_sha1,
            "refs": [str(p) for p in sheet_refs], "model": cfg.models.asset, "created_at": datetime.now(UTC).isoformat(),
        }
        _save_manifest(d, manifest)
        return MouthSet(char, raw, cells, attempts, step)

    manifest[key] = {"prompt": prompt, "attempts": attempts, "ladder_step": None, "blocked": True}
    _save_manifest(d, manifest)
    return None


def build_mouths(
    script: Script, tale: TaleConfig, sheets: dict[str, CharSheet], gems: GemsStyleCfg, palette: PaletteDef,
    cfg: ImagesConfig, gen: ImageGen, chars_root: Path, human_queue_dir: Path,
) -> dict[str, MouthSet]:
    """Every character present in the scenes (including those who do not speak: stage 3 still needs the closed mouth A)."""
    out: dict[str, MouthSet] = {}
    blocked: list[str] = []
    for char in needed_chars(script):
        m = generate_mouths(char, character_look(script, tale, char), _refs(sheets, char), script.slug, gems, palette, cfg, gen, chars_root)
        if m is None:
            blocked.append(f"{char}/mouth")
        else:
            out[char] = m
    if blocked:
        path = queue_for_human(script, [], human_queue_dir, reason="safety_ladder_exhausted", prompts={}, assets=blocked)
        raise ImagesNeedHuman(path, [], assets=blocked)
    return out

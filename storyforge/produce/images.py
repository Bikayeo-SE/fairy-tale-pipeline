"""Per-scene picture generation: once for both languages (docs/01-SPEC.md step 03).

For each scene: prompt = image_prompt + prompt_suffix; reference images = the character sheets of
exactly the characters in the scene + style refs. When safety blocks a request, escalate along
`images.yaml.safety_ladder` (wide shot -> back turned); when the ladder runs out, go to the human
review queue. NEVER leave a job hanging.

Cache: assets/scenes/<story_id>/<format>/<idx>.png + manifest.json (final prompt, attempt count).
Each format (vertical/horizontal) has its own set of images, with aspect_ratio taken from style.render (already passed through for_format).
When G1 (gate_image) asks for a scene to be regenerated, call `generate_scene(..., force=True, note=...)`.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from storyforge.core.config import ROOT, ImagesConfig, StyleConfig
from storyforge.ingest.script_parser import Scene, Script
from storyforge.produce.chars import CharSheet, style_prompt, style_refs
from storyforge.produce.imagegen import (
    GenRequest,
    ImageGen,
    SafetyBlocked,
    png_bytes_to_file,
)

log = logging.getLogger(__name__)


class ImagesNeedHuman(RuntimeError):
    def __init__(self, path: Path, scenes: list[int], assets: list[str] = ()):
        what = f"assets {list(assets)}" if not scenes and assets else f"scenes {scenes}"
        super().__init__(f"{what} exhausted the safety ladder -> human review queue: {path}")
        self.path = path
        self.scenes = scenes
        self.assets = assets


@dataclass
class SceneImage:
    idx: int
    path: Path
    prompt: str
    attempts: int
    ladder_step: int


def scene_prompt(scene: Scene, style: StyleConfig, spot_hex: str, ladder: str = "", note: str = "") -> str:
    base = " ".join(scene.image_prompt.split())
    parts = [f"Illustration of scene {scene.idx}: {base}."]
    if ladder:
        parts.append(ladder + ".")
    if note:
        parts.append(f"Note: {note}.")
    parts.append(style_prompt(style, spot_hex))
    return " ".join(parts)


def _scene_dir(cfg: ImagesConfig, story_id: str, fmt: str) -> Path:
    d = ROOT / cfg.scenes_dir / story_id / fmt
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load_manifest(d: Path) -> dict:
    p = d / "manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_manifest(d: Path, m: dict) -> None:
    (d / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")


def generate_scene(
    scene: Scene,
    story_id: str,
    sheets: dict[str, CharSheet],
    spot_hex: str,
    style: StyleConfig,
    cfg: ImagesConfig,
    gen: ImageGen,
    *,
    force: bool = False,
    note: str = "",
) -> SceneImage | None:
    """Return a SceneImage, or None when the ladder is exhausted (the caller queues it for a human)."""
    d = _scene_dir(cfg, story_id, style.render.format)
    path = d / f"{scene.idx:02d}.png"
    manifest = _load_manifest(d)
    key = str(scene.idx)
    if path.exists() and not force and key in manifest:
        m = manifest[key]
        return SceneImage(scene.idx, path, m["prompt"], m["attempts"], m["ladder_step"])

    refs: list[Path] = []
    for ch in scene.char_ids:
        if ch in sheets:
            refs.extend(sheets[ch].refs)
    refs.extend(style_refs(cfg))

    attempts = manifest.get(key, {}).get("attempts", 0) if force else 0
    for step, ladder in enumerate(cfg.safety_ladder):
        prompt = scene_prompt(scene, style, spot_hex, ladder, note)
        attempts += 1
        try:
            data = gen.generate(GenRequest(cfg.models.scene, prompt, tuple(refs), style.render.aspect_ratio, cfg.sizes.scene))
        except SafetyBlocked as e:
            log.warning("scene %d blocked (step %d/%d): %s", scene.idx, step + 1, len(cfg.safety_ladder), e)
            continue
        png_bytes_to_file(data, path)
        manifest[key] = {
            "prompt": prompt, "attempts": attempts, "ladder_step": step, "note": note,
            "refs": [str(p) for p in refs], "model": cfg.models.scene,
            "created_at": datetime.now(UTC).isoformat(),
        }
        _save_manifest(d, manifest)
        return SceneImage(scene.idx, path, prompt, attempts, step)

    manifest[key] = {"prompt": prompt, "attempts": attempts, "ladder_step": None, "blocked": True}
    _save_manifest(d, manifest)
    return None


def generate_all(
    script: Script,
    sheets: dict[str, CharSheet],
    style: StyleConfig,
    cfg: ImagesConfig,
    gen: ImageGen,
    human_queue_dir: Path,
) -> list[SceneImage]:
    """Generate every scene; scenes that exhaust the ladder are collected and queued for a human ONCE."""
    out: list[SceneImage] = []
    blocked: list[int] = []
    for sc in script.scenes:
        # ProviderError propagates: an API error stops the run (fail closed); it is not a content block
        img = generate_scene(sc, script.story_id, sheets, script.spot_color, style, cfg, gen)
        if img is None:
            blocked.append(sc.idx)
        else:
            out.append(img)
    if blocked:
        path = queue_for_human(script, blocked, human_queue_dir, reason="safety_ladder_exhausted")
        raise ImagesNeedHuman(path, blocked)
    return out


def queue_for_human(
    script: Script, scenes: list[int], human_queue_dir: Path, reason: str,
    *, prompts: dict[int, str] | None = None, assets: list[str] | None = None,
) -> Path:
    """Human review queue for images: `scenes` = idx of the failed scenes (background/picture); `assets` = assets
    not tied to a scene ("little-red/standing", "wolf/mouth"). `prompts` overrides image_prompt (gems: background)."""
    d = human_queue_dir if human_queue_dir.is_absolute() else ROOT / human_queue_dir
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{script.story_id}-images.json"
    if prompts is None:
        prompts = {s.idx: s.image_prompt for s in script.scenes if s.idx in scenes}
    path.write_text(
        json.dumps(
            {
                "story_id": script.story_id, "reason": reason, "scenes": scenes,
                "assets": assets or [],
                "queued_at": datetime.now(UTC).isoformat(),
                "image_prompts": {str(k): v for k, v in prompts.items()},
            },
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )
    return path

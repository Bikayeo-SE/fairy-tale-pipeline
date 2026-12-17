"""Character sheets: built once per TALE and reused by every story of that tale.

Three views per character, drawn in the project style (docs/05-ART-DIRECTION.md):
prompt = the visual description in tales/<slug>.yaml + the view + prompt_suffix. Style anchor
images in assets/style/ (if any, chosen by a human) are sent along as style refs.

Cache: assets/chars/<tale>/<char>-<view>.png + manifest.json. When all files exist no API call is made.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from storyforge.core.config import ROOT, ImagesConfig, StyleConfig, TaleConfig
from storyforge.produce.imagegen import (
    GenRequest,
    ImageGen,
    SafetyBlocked,
    png_bytes_to_file,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CharSheet:
    char: str
    paths: dict[str, Path]  # view key -> file

    @property
    def refs(self) -> tuple[Path, ...]:
        return tuple(self.paths[k] for k in sorted(self.paths))


def style_prompt(style: StyleConfig, spot_hex: str) -> str:
    return " ".join(style.prompt_suffix.format(spot_hex=spot_hex, layout_hint=style.render.layout_hint).split())


def style_refs(cfg: ImagesConfig) -> tuple[Path, ...]:
    d = ROOT / cfg.style_refs_dir
    if not d.is_dir():
        return ()
    return tuple(sorted(d.glob("*.png"))[: cfg.max_style_refs])


def sheet_prompt(desc: str, view_prompt: str, style: StyleConfig, spot_hex: str, suffix: str | None = None) -> str:
    """`suffix` overrides the style tail (gems-cutout); None = textbook (style.prompt_suffix)."""
    tail = suffix if suffix is not None else style_prompt(style, spot_hex)
    return (
        f"Character sheet of a children's fairy-tale character: {' '.join(desc.split())}. "
        f"View: {view_prompt}. A single character, blank ivory paper background, no text. "
        f"{tail}"
    )


def build_sheets(
    tale: TaleConfig,
    chars: list[str],
    spot_hex: str,
    style: StyleConfig,
    cfg: ImagesConfig,
    gen: ImageGen,
    *,
    suffix: str | None = None,
    subdir: str = "",
    chars_root: Path | None = None,
    refs: tuple[Path, ...] | None = None,
    descriptions: dict[str, str] | None = None,
) -> dict[str, CharSheet]:
    """`subdir` splits the cache by style (gems -> assets/chars/<slug>/gems/); `chars_root`
    overrides the root (stubs/tests write into work); `refs` overrides the style anchor images:
    None = `style_refs(cfg)` (textbook); gems passes `()` because the anchors in assets/style/ are
    textbook and sending them along would pull the sheet off-style.
    `descriptions` overrides the visual description per character (gems: the script's `look`, the
    same description as the poses/mouths for which the sheet is the reference image, C2); a
    character that is missing falls back to `tale.character_sheets`.
    The manifest records `description_source` so a cached sheet can be traced to the description it came from."""
    out_dir = (chars_root or ROOT / cfg.chars_dir) / tale.slug / subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    refs = style_refs(cfg) if refs is None else refs

    sheets: dict[str, CharSheet] = {}
    for char in chars:
        if descriptions is not None and char in descriptions:
            desc, source = descriptions[char], "script.look"
        else:
            desc, source = tale.sheet_description(char), "tale.character_sheets"
        paths: dict[str, Path] = {}
        for view in cfg.views:
            path = out_dir / f"{char}-{view.key}.png"
            if path.exists():
                paths[view.key] = path
                continue
            prompt = sheet_prompt(desc, view.prompt, style, spot_hex, suffix)
            log.info("character sheet %s/%s %s", tale.slug, char, view.key)
            try:
                data = gen.generate(GenRequest(cfg.models.character_sheet, prompt, refs, "1:1", cfg.sizes.character_sheet))
            except SafetyBlocked as e:
                # A sheet is a blank background plus one character; a block means the DESCRIPTION is the problem -> a human fixes the right source
                where = f"the `look` of {char} in the script" if source == "script.look" else f"character_sheets in tales/{tale.slug}.yaml"
                raise SafetyBlocked(f"character sheet {char}/{view.key} was blocked ({e}); fix {where}") from e
            png_bytes_to_file(data, path)
            paths[view.key] = path
            manifest[f"{char}-{view.key}"] = {
                "prompt": prompt, "model": cfg.models.character_sheet, "description_source": source,
                "style_refs": [str(p) for p in refs], "created_at": datetime.now(UTC).isoformat(),
            }
        sheets[char] = CharSheet(char, paths)

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return sheets

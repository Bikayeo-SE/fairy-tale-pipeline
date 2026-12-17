"""Measure REAL gems-cutout assets with exactly the G1 asset-layer functions, so thresholds can be calibrated with data.

    python scripts/measure_assets.py little-red-riding-hood-gems-01 --fmt vertical [--json out/measure.json]
    python scripts/measure_assets.py little-red-riding-hood-gems-01 --rekey     # re-key from .raw.png, then measure

Prints: per background local_std; per rig (one image per character) alpha coverage / bbox touching the edge / colour count / keypoint and limb-gap
(asset_check.check_rig); per mouth cell the ink fraction, together with the current thresholds and OK/FAIL. Record the numbers in the comment of
`style.yaml asset_check` when adjusting thresholds (D-034).

By default it measures EXACTLY the files the gate reads: the keyed `rig.png`/`rig.json` and `mouth_<k>.png` on disk
(gate_assets.screen_assets), without re-keying from raw; a missing keyed file is reported as FAIL with a reason, never
skipped silently. `--rekey`: re-key IN PLACE `rig.raw.png` -> `rig.png` and `mouth_grid.raw.png` -> 6 cells with the
current `keying` (no API call; `rig.json`/manifest are kept because the raw does not change), then measure; use it after
editing `keying.*`.
Exit code: 0 measured · 1 no assets yet (not rendered).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from storyforge.animate import asset_check, keying
from storyforge.animate.keying import alpha_stats
from storyforge.comply.gate_image import count_dominant_colors
from storyforge.core.config import GemsStyleCfg, load_images, load_rig, load_style

MOUTH_GRID = "mouth_grid.raw.png"


def _char_dirs(chars_root: Path, slug: str) -> list[Path]:
    return sorted(d for d in (chars_root / slug).iterdir() if d.is_dir() and d.name != "gems")


def _rekey(chars_root: Path, slug: str, gems: GemsStyleCfg) -> int:
    """Re-key in place from the raw with the current keying: `rig.raw.png` -> `rig.png`, the mouth grid -> 6 cells.
    No API call; `rig.json`/manifest are kept (the mouth anchor + keypoints are computed on the raw, which does not change).
    Returns the number of files written."""
    n = 0
    for cdir in _char_dirs(chars_root, slug):
        raw = cdir / "rig.raw.png"
        if raw.exists():
            with Image.open(raw) as im:
                keying.key_color(im, gems.keying).save(cdir / "rig.png", "PNG")
            n += 1
        grid = cdir / MOUTH_GRID
        if grid.exists():
            with Image.open(grid) as im:
                for k, cell in zip(asset_check.MOUTH_KEYS, asset_check.split_grid(im)):
                    keying.key_color(cell, gems.keying).save(cdir / f"mouth_{k}.png", "PNG")
                    n += 1
    return n


def measure(story_id: str, slug: str, fmt: str, scenes_root: Path, chars_root: Path, gems: GemsStyleCfg) -> dict:
    a = gems.asset_check
    rep: dict = {"backgrounds": [], "rigs": [], "mouths": [], "thresholds": a.model_dump()}
    for p in sorted((scenes_root / story_id / fmt).glob("bg_*.png")):
        idx = int(p.stem.split("_")[1])
        reasons = asset_check.check_background(p, a)
        with Image.open(p) as im:
            std = asset_check.local_std(im, a.bg_block_px)
        rep["backgrounds"].append({"idx": idx, "path": str(p), "local_std": round(std, 2), "ok": not reasons, "reasons": reasons})
    for cdir in _char_dirs(chars_root, slug):
        raw, rgba, meta = cdir / "rig.raw.png", cdir / "rig.png", cdir / "rig.json"
        if raw.exists():
            if not (rgba.exists() and meta.exists()):
                rep["rigs"].append({"char": cdir.name, "ok": False, "reasons": ["missing rig.png/rig.json; run --rekey or render again"]})
            else:
                m = json.loads(meta.read_text(encoding="utf-8"))
                body = load_rig().bodies[m["body"]]
                kps = {k: tuple(v) for k, v in m["keypoints"].items()}
                reasons = asset_check.check_rig(raw, rgba, kps, body, a)
                with Image.open(rgba) as im:
                    st = alpha_stats(im.convert("RGBA"), a.pose_edge_margin_px)
                n = count_dominant_colors(raw, a.pose_quantize_colors, merge_distance=a.pose_merge_distance)
                rep["rigs"].append({
                    "char": cdir.name, "body": m["body"], "coverage": round(st.coverage, 3), "bbox": st.bbox,
                    "touches_edge": st.touches_edge, "colors": n - 1, "ok": not reasons, "reasons": reasons,
                })
        # mouths: read the keyed mouth_<k>.png on disk, exactly like gate_assets.screen_assets, without re-keying from raw
        cell_paths = {k: cdir / f"mouth_{k}.png" for k in asset_check.MOUTH_KEYS}
        if not (cdir / MOUTH_GRID).exists() and not any(p.exists() for p in cell_paths.values()):
            continue
        missing = [p.name for p in cell_paths.values() if not p.exists()]
        cells: dict[str, Image.Image] = {}
        for k, p in cell_paths.items():
            if p.exists():
                with Image.open(p) as im:  # close the file at once (--rekey just overwrote it, and Windows keeps an open file locked)
                    cells[k] = im.convert("RGBA")
        inks = {k: round(alpha_stats(c, 0).coverage, 3) for k, c in cells.items()}
        if missing:
            reasons = [f"missing {name}; run --rekey" for name in missing]
        else:
            reasons = asset_check.check_mouth_cells([cells[k] for k in asset_check.MOUTH_KEYS], a)
        rep["mouths"].append({"char": cdir.name, "cells": inks, "ok": not reasons, "reasons": reasons})
    return rep


def _t(t: dict, key: str, fmt: str = "{}") -> str:
    """Format one threshold, or "?" if it is missing (a fake rep["thresholds"] in a test lacks keys)."""
    return fmt.format(t[key]) if key in t else "?"


def _print(rep: dict) -> None:
    t = rep["thresholds"]
    print(f"BACKGROUNDS (local_std >= {_t(t, 'bg_min_local_std')}, {_t(t, 'bg_block_px')} px blocks)")
    for b in rep["backgrounds"]:
        print(f"  bg_{b['idx']:02d}  std={b['local_std']:<7} {'OK' if b['ok'] else 'FAIL: ' + '; '.join(b['reasons'])}")
    print(
        f"RIG (alpha {_t(t, 'pose_alpha_min', '{:.0%}')}-{_t(t, 'pose_alpha_max', '{:.0%}')}, "
        f"margin {_t(t, 'pose_edge_margin_px')} px, <= {_t(t, 'pose_max_colors')} colours)"
    )
    for p in rep["rigs"]:
        if "coverage" not in p:  # keyed file missing -> cannot be measured, only the reason is available
            print(f"  {p['char']:<10} FAIL: {'; '.join(p['reasons'])}")
            continue
        print(f"  {p['char']:<10} alpha={p['coverage']:.0%} colors={p['colors']:<3} edge={'!' if p['touches_edge'] else '-'} {'OK' if p['ok'] else 'FAIL: ' + '; '.join(p['reasons'])}")
    print(f"MOUTHS (ink {_t(t, 'mouth_min_ink_fraction', '{:.0%}')}-{_t(t, 'mouth_max_ink_fraction', '{:.0%}')} per cell)")
    for m in rep["mouths"]:
        cells = " ".join(f"{k}={v:.0%}" for k, v in m["cells"].items())
        print(f"  {m['char']:<10} {cells} {'OK' if m['ok'] else 'FAIL: ' + '; '.join(m['reasons'])}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("story_id")
    ap.add_argument("--slug", default=None, help="default: story_id without the -NN / -gems-NN suffix")
    ap.add_argument("--fmt", default="vertical")
    ap.add_argument("--assets-root", type=Path, default=ROOT / "assets")
    ap.add_argument("--json", type=Path, default=None)
    ap.add_argument("--rekey", action="store_true", help="re-key rig.png / mouth_<k>.png from .raw.png with the current keying, then measure (no API call)")
    args = ap.parse_args(argv)
    if args.slug:
        slug = args.slug
    elif "-gems-" in args.story_id:
        slug = args.story_id.split("-gems-", 1)[0]
    else:
        slug = args.story_id.rsplit("-", 1)[0]
    gems = load_style().gems("gems-cutout")
    cfg = load_images()
    scenes_root, chars_root = args.assets_root / cfg.scenes_dir.name, args.assets_root / cfg.chars_dir.name
    if not (chars_root / slug).is_dir():
        print(f"not rendered yet: no assets at {chars_root / slug}")
        return 1
    rekeyed = _rekey(chars_root, slug, gems) if args.rekey else None
    rep = measure(args.story_id, slug, args.fmt, scenes_root, chars_root, gems)
    if rekeyed is not None:
        rep["rekeyed"] = rekeyed
        print(f"re-keyed {rekeyed} files from .raw.png (keying hue {gems.keying.hue_center_deg:g}±{gems.keying.hue_tol_deg:g}, sat_min {gems.keying.sat_min:g})")
    _print(rep)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

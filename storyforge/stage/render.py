"""Call headless Blender to render one scene. Blender is the renderer; every decision is already in the plan.

The binary lookup order follows `lipsync.find_rhubarb`: config -> BLENDER_BIN (.env) -> PATH.
A CONFIGURED path with no file -> ConfigError (fail loud): silently falling back to "no render"
would produce a set with no characters and nobody would know.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from storyforge.core.config import ConfigError, StageConfig
from storyforge.stage.plan import ScenePlan3D

log = logging.getLogger(__name__)

BUILD_SCRIPT = Path(__file__).resolve().parent / "blender" / "build_scene.py"
OK_RE = re.compile(r"BUILD_SCENE_OK (\d+)")


class BlenderError(RuntimeError):
    pass


def find_blender(cfg_bin: str | None) -> str | None:
    """Order: stage.yaml `blender_bin` -> environment variable BLENDER_BIN -> PATH.

    A CONFIGURED path with no file -> ConfigError: the user said explicitly they want Blender there,
    and silently falling through to PATH (or None) would render with a completely different binary, or
    not render at all, without anyone knowing. Empty/None = not configured -> BLENDER_BIN; not set
    either -> PATH; not on PATH either -> None (the caller decides, e.g. raises BlenderError)."""
    for src, cand in (("stage.yaml blender_bin", cfg_bin), ("BLENDER_BIN", os.environ.get("BLENDER_BIN"))):
        if cand:
            if Path(cand).is_file():
                return cand
            raise ConfigError(
                f"blender: {src} points to {cand} but there is no such file - fix the path or leave it empty to use PATH"
            )
    return shutil.which("blender")


def blender_provenance(binary: str) -> dict:
    """Provenance string recorded in the plan and manifest (CLAUDE.md rule 7).

    Broken provenance must NOT block the whole build: if `blender --version` fails (broken binary, no
    permission, etc.) return a dict that says plainly it could not be obtained, and do not raise."""
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return {"blender": f"unavailable: {e}"}
    if out.returncode != 0:
        return {"blender": f"unavailable: exit code {out.returncode}"}
    first = (out.stdout or "").splitlines()[0].strip() if out.stdout else "unavailable: empty stdout"
    return {"blender": first}


def render_scene(
    plan: ScenePlan3D, plan_path: Path, assets_dir: Path, out_dir: Path, cfg: StageConfig
) -> list[Path]:
    """Render the PNG sequence of one scene. Return the file list in frame order.

    Check all three conditions before counting it a success: exit code, the `BUILD_SCENE_OK` line, and
    a PNG file count matching the number the Blender script printed itself. Any one missing ->
    `BlenderError` with the tail of stdout/stderr so it can be debugged - never silently return an
    empty list or one with missing frames."""
    binary = find_blender(cfg.blender_bin)
    if binary is None:
        raise BlenderError(
            "Blender not found: set blender_bin in config/stage.yaml or BLENDER_BIN in .env"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        binary, "-b", "--factory-startup", "-P", str(BUILD_SCRIPT), "--",
        str(plan_path), str(assets_dir), str(out_dir),
    ]
    log.info("blender: scene %d, %d frames", plan.scene_idx, round(plan.duration_s * plan.fps))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    tail = f"\n--- stdout ---\n{(proc.stdout or '')[-4000:]}\n--- stderr ---\n{(proc.stderr or '')[-4000:]}"
    if proc.returncode != 0:
        raise BlenderError(f"blender exited with code {proc.returncode}{tail}")
    m = OK_RE.search(proc.stdout or "")
    if m is None:
        raise BlenderError(f"blender finished but did not print BUILD_SCENE_OK - the scene may have been built wrong{tail}")
    want = int(m.group(1))
    frames = sorted(out_dir.glob("*.png"))
    if len(frames) != want:
        raise BlenderError(f"scene {plan.scene_idx}: expected {want} frames but found {len(frames)} PNG files{tail}")
    return frames

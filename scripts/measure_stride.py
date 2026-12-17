"""Measure `stride_m` of a mesh archetype and print the number to fill into `config/cast/<archetype>.yaml`.

    python scripts/measure_stride.py child_girl

Builds a minimal one-character plan from the cast config itself, runs headless Blender on
`storyforge/stage/blender/measure_stride.py`, then prints the result. Renders no frames.

Why a plan is needed: `build_scene.py` reads the plan from `sys.argv` at import time, and the measuring script
reuses `build_scene.refine_rig` to refine the rig with EXACTLY the code the render uses (the coarse rig has no
foot bone, see `storyforge/stage/blender/rig_refine.py`). Duplicating the bone-placement rule in the measuring
script would be the surest way for the measurement to drift from the render.

Exit codes: 0 measured, 1 Blender ran but did not print MEASURE_STRIDE_OK, 2 Blender could not be run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from storyforge.core.config import load_archetype, load_stage
from storyforge.stage import plan as P
from storyforge.stage.render import find_blender

EXIT_OK, EXIT_NOT_MEASURABLE, EXIT_BLENDER = 0, 1, 2

SCRIPT = ROOT / "storyforge" / "stage" / "blender" / "measure_stride.py"
DEFAULT_ASSETS = ROOT / "assets" / "cast" / "base"


def minimal_plan(archetype: str, out: Path) -> Path:
    """A plan with one character and one `walk` clip: enough for `build_scene` to import, not used to render."""
    a = load_archetype(archetype)
    scfg = load_stage()
    sp = P.ScenePlan3D(
        plan_version=P.PLAN_VERSION, story_id="measure-stride", lang="vi", fmt="vertical",
        scene_idx=1, fps=25, duration_s=1.0, output=(64, 64), camera_move="hold", focal_mm=40.0,
        engine="CYCLES", samples=1, outline_m=0.012, sensor_mm=36.0,
        device=scfg.device, release_width=64,
        camera=[P.CameraKey(0.0, (0.0, 0.0, 1.55), (1.3, 0.0, 0.0))], backdrop=[],
        cast=[P.CharPlan(
            char="do", archetype=archetype, mesh=a.mesh, height_m=a.height_m,
            materials=dict(a.defaults), accessories=[], clip_actions=dict(a.clips),
            bones=dict(a.bones), path=[P.PathKey(0.0, (0.0, 4.0), 90.0)],
            clips=[P.ClipRef("walk", 0.0, 1.0, 0.1, 1.0)], mouth=[],
            refine_bones=dict(a.refine_bones),
            atlas_grid=a.atlas_grid, atlas_columns=dict(a.atlas_columns),
        )],
        provenance={},
    )
    p = out / "scene_plan.json"
    sp.to_json(p)
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("archetype", help="archetype name in config/cast/ (e.g. child_girl)")
    ap.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    args = ap.parse_args(argv)

    binary = find_blender(load_stage().blender_bin)
    if binary is None:
        print("measure_stride: Blender not found: set blender_bin in config/stage.yaml "
              "or BLENDER_BIN in .env", file=sys.stderr)
        return EXIT_BLENDER

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        plan = minimal_plan(args.archetype, out)
        cmd = [binary, "-b", "--factory-startup", "-P", str(SCRIPT), "--",
               str(plan), str(args.assets), str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
        if proc.returncode != 0 or "MEASURE_STRIDE_OK" not in proc.stdout:
            sys.stderr.write(proc.stdout[-4000:])
            sys.stderr.write(proc.stderr[-4000:])
            print(f"measure_stride: Blender exited with code {proc.returncode} and did not print "
                  f"MEASURE_STRIDE_OK", file=sys.stderr)
            return EXIT_NOT_MEASURABLE
        d = json.loads((out / "stride.json").read_text(encoding="utf-8"))

    print(json.dumps(d, ensure_ascii=False, indent=2))
    print()

    # CROSS-CHECK: the stride implies a walking speed, which must be roughly the WALK_SPEED_MPS the project
    # uses to plan walking paths. The two numbers are independent (one chosen by whoever made the clip, one by
    # the project), so agreement is strong evidence that the measurement is right, while a large mismatch
    # suggests the wrong clip was measured (or the clip is not a normal gait). Only WARNS, never blocks: an
    # archetype that walks faster/slower than normal is legitimate, you just have to know and decide.
    v = d.get("speed_m_s")
    if v:
        deviation_pct = abs(v - P.WALK_SPEED_MPS) / P.WALK_SPEED_MPS * 100
        mark = "✓" if deviation_pct <= 25 else "!"
        print(f"{mark} cross-check: the stride implies {v:.3f} m/s, WALK_SPEED_MPS = {P.WALK_SPEED_MPS} m/s "
              f"(off by {deviation_pct:.1f}%)")
        if deviation_pct > 25:
            print("  Off by more than 25%: check that the `walk` clip is really a normal gait, and that the "
                  "clip cycle is exactly one full loop.", file=sys.stderr)
    print()
    print(f"Fill into config/cast/{args.archetype}.yaml:\n    stride_m: {d['stride_m']}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())

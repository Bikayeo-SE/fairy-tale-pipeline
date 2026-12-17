"""Measure a planned scene and check it against the acceptance thresholds (spec section 6.4: do the
feet/hands really move, rather than a green test suite merely claiming so).

    python scripts/measure_stage.py out/renders/<slug>/<chapter>/work/vi/vertical/stage/02/scene_plan.json

Runs headless Blender on `storyforge/stage/blender/measure_stage.py` (it rebuilds exactly the scene that will
be rendered, WITHOUT rendering), reads the `measure.json` it writes, then checks the thresholds with
`storyforge.stage.measure.check_thresholds`, a pure Python function kept apart from Blender.

Exit codes: 0 everything passes, 1 there are violations (including a missing measurement: a broken
instrument, see measure.py), 2 Blender could not be run (binary not found, or Blender exited with an error /
did not print MEASURE_OK).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from storyforge.core.config import load_stage
from storyforge.stage import measure
from storyforge.stage.render import find_blender

EXIT_OK, EXIT_VIOLATION, EXIT_BLENDER = 0, 1, 2

SCRIPT = ROOT / "storyforge" / "stage" / "blender" / "measure_stage.py"
DEFAULT_ASSETS = ROOT / "assets" / "cast" / "base"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("plan", type=Path, help="the planned scene_plan.json (ScenePlan3D)")
    ap.add_argument("--assets", type=Path, default=DEFAULT_ASSETS, help="CC0 mesh directory (default assets/cast/base)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    plan_path = args.plan.resolve()
    if not plan_path.is_file():
        print(f"measure_stage: plan not found: {plan_path}", file=sys.stderr)
        return EXIT_BLENDER

    cfg = load_stage()
    binary = find_blender(cfg.blender_bin)
    if binary is None:
        print("measure_stage: Blender not found: set blender_bin in config/stage.yaml or BLENDER_BIN in .env", file=sys.stderr)
        return EXIT_BLENDER

    out_dir = plan_path.parent
    out_json = out_dir / "measure.json"  # storyforge/stage/blender/measure_stage.py writes exactly here
    cmd = [
        binary, "-b", "--factory-startup", "-P", str(SCRIPT), "--",
        str(plan_path), str(args.assets), str(out_dir),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or "MEASURE_OK" not in (proc.stdout or ""):
        tail = f"\n--- stdout ---\n{(proc.stdout or '')[-4000:]}\n--- stderr ---\n{(proc.stderr or '')[-4000:]}"
        print(f"measure_stage: blender could not measure this scene (exit code {proc.returncode}){tail}", file=sys.stderr)
        return EXIT_BLENDER

    data = json.loads(out_json.read_text(encoding="utf-8"))
    viol = measure.check_thresholds(data)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    for v in viol:
        print("VIOLATION:", v)
    return EXIT_VIOLATION if viol else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())

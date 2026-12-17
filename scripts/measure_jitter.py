"""Measure one Ken Burns scene: render time, file size, and edge JITTER (the pan quantisation step).

    python scripts/measure_jitter.py                          # defaults from style.yaml
    python scripts/measure_jitter.py --preset veryfast --crf 20
    python scripts/measure_jitter.py --prescale 8000 --pix-fmt yuv420p --duration 12
    python scripts/measure_jitter.py --matrix medium,faster,veryfast   # preset comparison table
    python scripts/measure_jitter.py --engine zoompan --prescale 4320   # the old path, for comparison

How the jitter is measured: the test image has one vertical ink bar in the middle; after zoompan the bar
slides horizontally and linearly. Take one row from the middle of the frame at every frame (crop 1080x1 ->
rawvideo gray), compute the bar centre as the centroid of darkness (sub-pixel accurate), fit a quadratic
polynomial over time; the residual is the jitter. Estimated jitter step = std(residual)*sqrt(12) (uniform
quantisation noise) - comparable with the table in docs/01-SPEC.md step 06. No API needed, only ffmpeg.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storyforge.core.config import load_style
from storyforge.core.media import run_ffmpeg
from storyforge.produce import assemble

BAR_W = 6


def make_test_image(path: Path, w: int, h: int, paper: str, ink: str) -> Path:
    img = Image.new("RGB", (w, h), paper)
    d = ImageDraw.Draw(img)
    d.rectangle([w // 2 - BAR_W // 2, 0, w // 2 + BAR_W // 2, h], fill=ink)  # vertical bar for measuring the pan
    d.rectangle([0, h // 2 - BAR_W // 2, w, h // 2 + BAR_W // 2], fill=ink)  # horizontal bar for the eye
    img.save(path)
    return path


def ken_burns_filter(style, *, engine: str, prescale: int, pix_fmt: str, duration: float, zoom_in: bool) -> str:
    kb = style.ken_burns.model_copy(update={"prescale_width": prescale, "engine": engine})
    st = style.model_copy(update={"ken_burns": kb})
    frames = round(duration * style.render.fps)
    plan = assemble.ScenePlan(1, duration, duration, frames, zoom_in, zoom_in)
    f = assemble._zoompan(plan, st) if engine == "zoompan" else assemble._perspective(plan, st)
    if pix_fmt != "yuv444p":
        f = f.replace(f"format=yuv444p,{engine}", f"format={pix_fmt},{engine}")
    return f


def render(img: Path, out: Path, vf: str, *, preset: str, crf: int, fps: int, duration: float,
           filter_only: bool = False) -> float:
    args = ["-i", str(img), "-vf", vf, "-r", str(fps), "-t", f"{duration:.3f}"]
    if filter_only:
        args += ["-f", "null", "-"]
    else:
        args += ["-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p", str(out)]
    t0 = time.perf_counter()
    run_ffmpeg(args)
    return time.perf_counter() - t0


def edge_positions(video: Path, w: int, h: int) -> np.ndarray:
    """Centre of the vertical bar (px, sub-pixel) on the middle row of the frame, for every frame."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video),
         "-vf", f"format=gray,crop={w}:1:0:{h // 4}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True,
    )
    rows = np.frombuffer(proc.stdout, dtype=np.uint8).reshape(-1, w).astype(np.float64)
    dark = np.clip(255.0 - rows, 0, None)
    dark[dark < 32] = 0  # drop compression noise, keep the bar
    x = np.arange(w, dtype=np.float64)
    return (dark * x).sum(axis=1) / np.maximum(dark.sum(axis=1), 1e-9)


def jitter_stats(pos: np.ndarray) -> dict:
    t = np.arange(len(pos), dtype=np.float64)
    # position on screen = (centre - x(t))*zoom(t)*1080/iw: x and zoom are both linear -> quadratic in t
    coef = np.polyfit(t, pos, 2)
    resid = pos - np.polyval(coef, t)
    d = np.diff(pos)
    return {
        "frames": len(pos),
        "pan_px_per_frame": float(abs(np.median(d))) if len(d) else 0.0,
        "resid_std_px": float(resid.std()),
        "step_est_px": float(resid.std() * np.sqrt(12)),
        "max_abs_resid_px": float(np.abs(resid).max()),
    }


def measure(args, preset: str) -> dict:
    style = load_style()
    w, h = style.render.output
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    img = make_test_image(out_dir / "bar.png", w, h, style.palette.paper, style.palette.ink)
    vf = ken_burns_filter(style, engine=args.engine, prescale=args.prescale, pix_fmt=args.pix_fmt,
                          duration=args.duration, zoom_in=not args.zoom_out)
    out = out_dir / f"scene-{args.engine}-{args.prescale}-{args.pix_fmt}-{preset}-crf{args.crf}.mp4"
    row = {"engine": args.engine, "prescale": args.prescale if args.engine == "zoompan" else "-",
           "pix_fmt": args.pix_fmt, "preset": preset, "crf": args.crf, "duration_s": args.duration}
    if args.filter_only:
        row["filter_s"] = round(render(img, out, vf, preset=preset, crf=args.crf, fps=style.render.fps,
                                       duration=args.duration, filter_only=True), 1)
    row["render_s"] = round(render(img, out, vf, preset=preset, crf=args.crf, fps=style.render.fps,
                                   duration=args.duration), 1)
    row["size_mb"] = round(out.stat().st_size / 1e6, 2)
    if not args.skip_jitter:
        row.update({k: round(v, 3) if isinstance(v, float) else v
                    for k, v in jitter_stats(edge_positions(out, w, h)).items()})
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--engine", default=None, choices=["perspective", "zoompan"], help="default from style.yaml")
    ap.add_argument("--prescale", type=int, default=None, help="override ken_burns.prescale_width (zoompan only)")
    ap.add_argument("--pix-fmt", default="yuv444p", help="pixel format fed to zoompan/perspective (yuv444p | yuv420p)")
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--matrix", default=None, help="comma-separated list of presets, prints a table")
    ap.add_argument("--crf", type=int, default=None)
    ap.add_argument("--duration", type=float, default=12.0)
    ap.add_argument("--zoom-out", action="store_true", help="zoom-out scene (default is zoom-in)")
    ap.add_argument("--filter-only", action="store_true", help="also measure the time of running only the filter (-f null)")
    ap.add_argument("--skip-jitter", action="store_true")
    ap.add_argument("--out-dir", type=Path, default=Path("out") / "measure")
    args = ap.parse_args(argv)
    style = load_style()
    args.engine = args.engine or style.ken_burns.engine
    args.prescale = args.prescale or style.ken_burns.prescale_width
    args.crf = args.crf if args.crf is not None else style.render.crf

    presets = args.matrix.split(",") if args.matrix else [args.preset]
    rows = [measure(args, p.strip()) for p in presets]
    keys = list(rows[0])
    print(" | ".join(keys))
    for r in rows:
        print(" | ".join(str(r[k]) for k in keys))
    return 0


if __name__ == "__main__":
    sys.exit(main())

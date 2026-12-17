"""Compare the line quality of the two Ken Burns engines (D-028 "revisit if") on an image with real line work.

    python scripts/compare_engines.py [--frame 150] [--duration 12] [--out-dir out/measure]
    python scripts/compare_engines.py --image assets/style/anchor.png    # a real line-art image if available

The test image (when --image is not given): 1-3 px ink lines (curves, hatching, concentric circles),
small Be Vietnam Pro text, one flat patch of spot colour, in the style of a two-colour textbook illustration.
For each engine, take EXACTLY ONE frame (`select=eq(n,K)`) without going through x264 (PNG), then compare it with the
reference image: the Ken Burns window at frame K cropped from a 4x lanczos enlargement and scaled back to 1080x1920
with lanczos (position error <= 1/8 px). Measurements:
- PSNR against the reference. NOTE: a half-pixel position offset also lowers PSNR, so it does not necessarily mean blur
- edge_grad: mean gradient at the ink edge (high = sharp); crop_* are the same measurements on the --crop region
- mid_gray_pct: share of mid-grey pixels around the lines; LOWER than the reference = aliasing (no prefilter),
  HIGHER = blur
- filter_s: filter run time for a whole 12 s scene (-f null)
Writes a 3x enlarged crop of the variants side by side to <out-dir>/compare-crop.png for visual inspection.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from measure_jitter import ken_burns_filter

from storyforge.core.config import load_style
from storyforge.core.media import run_ffmpeg


def make_lineart(path: Path, w: int, h: int, paper: str, ink: str, spot: str) -> Path:
    img = Image.new("RGB", (w, h), paper)
    d = ImageDraw.Draw(img)
    # thin lines of 1, 2, 3 px: sine curves
    for k, width in enumerate((1, 2, 3)):
        pts = [(x, 300 + k * 120 + int(40 * np.sin(x / 60))) for x in range(60, w - 60)]
        d.line(pts, fill=ink, width=width)
    # 1 px diagonal hatching, 6 px apart: the part most prone to blur
    for x in range(80, 560, 6):
        d.line([(x, 720), (x + 120, 900)], fill=ink, width=1)
    # concentric 2 px circles
    for r in range(40, 220, 30):
        d.ellipse([800 - r, 810 - r, 800 + r, 810 + r], outline=ink, width=2)
    # a flat spot patch with sharp edges + an ink line over it
    d.polygon([(200, 1000), (700, 1050), (650, 1400), (150, 1350)], fill=spot)
    d.line([(150, 1350), (700, 1050)], fill=ink, width=2)
    # small and medium text
    for size, y in ((22, 1450), (32, 1500), (48, 1560)):
        font = ImageFont.truetype(str(ROOT / "assets/fonts/BeVietnamPro-Regular.ttf"), size)
        d.text((80, y), "Nghiêng ngả tựa hồ — cô bé quàng khăn đỏ", fill=ink, font=font)
    img.save(path)
    return path


def window(w: int, h: int, frames: int, k: int, zoom_min: float, zoom_max: float, zoom_in: bool = True):
    """Source window of frame k, using the same formula as assemble._motion (zoom in, pan left -> right)."""
    prog = k / (frames - 1)
    z = zoom_min + (zoom_max - zoom_min) * prog if zoom_in else zoom_max - (zoom_max - zoom_min) * prog
    return (w - w / z) * prog, (h - h / z) / 2, w / z, h / z


def reference_frame(src: Path, k: int, frames: int, style, scale: int = 4) -> Image.Image:
    w, h = style.render.output
    kb = style.ken_burns
    x, y, cw, ch = window(w, h, frames, k, kb.zoom_min, kb.zoom_max)
    big = Image.open(src).convert("RGB").resize((w * scale, h * scale), Image.LANCZOS)
    box = (round(x * scale), round(y * scale), round((x + cw) * scale), round((y + ch) * scale))
    return big.crop(box).resize((w, h), Image.LANCZOS)


def engine_frame(src: Path, out: Path, vf: str, k: int, fps: int, duration: float) -> float:
    t0 = time.perf_counter()
    run_ffmpeg(["-i", str(src), "-vf", f"{vf},select=eq(n\\,{k})", "-frames:v", "1", "-r", str(fps),
                "-t", f"{duration:.3f}", str(out)])
    return time.perf_counter() - t0


def metrics(img: Image.Image, ref: Image.Image, ink_thresh: int = 96) -> dict:
    a = np.asarray(img.convert("L"), dtype=np.float64)
    r = np.asarray(ref.convert("L"), dtype=np.float64)
    mse = float(((a - r) ** 2).mean())
    psnr = 10 * np.log10(255.0**2 / mse) if mse > 0 else float("inf")
    gy, gx = np.gradient(a)
    grad = np.hypot(gx, gy)
    ink = r < ink_thresh  # ink positions taken from the reference, so both engines are measured on the same set of pixels
    ring = np.zeros_like(ink)
    ring[1:, :] |= ink[:-1, :]
    ring[:-1, :] |= ink[1:, :]
    ring[:, 1:] |= ink[:, :-1]
    ring[:, :-1] |= ink[:, 1:]
    ring &= ~ink
    mid = (a > 60) & (a < 190)
    return {
        "psnr_db": round(psnr, 2),
        "edge_grad": round(float(grad[ring].mean()), 1) if ring.any() else 0.0,
        "mid_gray_pct": round(100 * float(mid[ring | ink].mean()), 1),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--image", type=Path, default=None, help="a 1080x1920 image with real line work; omit to draw a test image")
    ap.add_argument("--frame", type=int, default=150)
    ap.add_argument("--duration", type=float, default=12.0)
    ap.add_argument("--prescale", type=int, default=None, help="prescale for zoompan (default from style.yaml)")
    ap.add_argument("--persp-prescale", type=int, default=1620,
                    help="add a perspective row with this perspective_prescale_width (0 = omit)")
    ap.add_argument("--out-dir", type=Path, default=Path("out") / "measure")
    ap.add_argument("--crop", default="40,700,400,880", help="x0,y0,x1,y1 crop region (default: the 1 px hatching)")
    args = ap.parse_args(argv)
    style = load_style()
    w, h = style.render.output
    fps = style.render.fps
    frames = round(args.duration * fps)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    src = args.image or make_lineart(args.out_dir / "lineart.png", w, h, style.palette.paper, style.palette.ink,
                                     style.spot_colors[0].hex)
    if Image.open(src).size != (w, h):
        print(f"the image must be exactly {w}x{h}", file=sys.stderr)
        return 2

    ref = reference_frame(src, args.frame, frames, style)
    ref.save(args.out_dir / "frame-ref.png")
    x0, y0, x1, y1 = (int(v) for v in args.crop.split(","))

    def both(img):
        m = metrics(img, ref)
        c = metrics(img.crop((x0, y0, x1, y1)), ref.crop((x0, y0, x1, y1)))
        return {**m, "crop_edge_grad": c["edge_grad"], "crop_mid_gray_pct": c["mid_gray_pct"]}

    variants: list[tuple[str, object]] = [("perspective", style)]
    if args.persp_prescale:
        kb = style.ken_burns.model_copy(update={"perspective_prescale_width": args.persp_prescale})
        variants.append((f"perspective+prescale{args.persp_prescale}", style.model_copy(update={"ken_burns": kb})))
    variants.append(("zoompan", style))
    rows = [{"engine": "reference (lanczos 4x)", **both(ref)}]
    panels = [("reference", ref)]
    for label, st in variants:
        engine = "zoompan" if label == "zoompan" else "perspective"
        vf = ken_burns_filter(st, engine=engine, prescale=args.prescale or style.ken_burns.prescale_width,
                              pix_fmt="yuv444p", duration=args.duration, zoom_in=True)
        out = args.out_dir / f"frame-{label}.png"
        engine_frame(src, out, vf, args.frame, fps, args.duration)
        t0 = time.perf_counter()
        run_ffmpeg(["-i", str(src), "-vf", vf, "-r", str(fps), "-t", f"{args.duration:.3f}", "-f", "null", "-"])
        secs = time.perf_counter() - t0
        img = Image.open(out).convert("RGB")
        rows.append({"engine": label, **both(img), "filter_s": round(secs, 1)})
        panels.append((label, img))

    tiles = [im.crop((x0, y0, x1, y1)).resize(((x1 - x0) * 3, (y1 - y0) * 3), Image.NEAREST) for _, im in panels]
    sheet = Image.new("RGB", (tiles[0].width, sum(t.height for t in tiles)), "white")
    y = 0
    for t in tiles:
        sheet.paste(t, (0, y))
        y += t.height
    sheet.save(args.out_dir / "compare-crop.png")

    keys = ["engine", "psnr_db", "edge_grad", "mid_gray_pct", "crop_edge_grad", "crop_mid_gray_pct", "filter_s"]
    print(" | ".join(keys))
    for r in rows:
        print(" | ".join(str(r.get(k, "-")) for k in keys))
    print(f"crop: {args.out_dir / 'compare-crop.png'} ({' / '.join(n for n, _ in panels)}, top to bottom)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

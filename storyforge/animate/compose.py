"""Compose ONE gems-cutout scene with a single `filter_complex` (D-035; rig spec section 5.2).

Graph: colour canvas (lavfi) -> background covering the canvas -> overlay the RGBA PNG SEQUENCE of each
character (puppet_render has already drawn limbs, mouth and position at rig.fps == render.fps == 25 -
D-042; before D-042 frames were held at 12 fps "on twos/threes" up to render.fps) at fixed coordinates
(plus a parallax term in t when the camera pans) -> camera perspective (D-028) -> scale to the frame ->
yuv420p. There are no mouth overlays, rotate or enable any more: the filter chain is short (about 6 plus
one per speaking character). The graph is still written to a file and read with a flag chosen by ffmpeg
version (`media.filter_script_args`).

Local timing: the video of scene k lasts `ScenePlan.video_len_s`; the PNG sequence has ceil(vlen x rig.fps)
frames, `-t vlen` trims the excess; the overlay's `eof_action=repeat` holds the last frame if the sequence is
a few ms short.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from storyforge.animate import layout, presets
from storyforge.animate.puppet_render import SeqInfo
from storyforge.core.config import AnimateConfig, GemsStyleCfg, StyleConfig
from storyforge.core.media import filter_script_args, run_ffmpeg
from storyforge.ingest.script_parser import Scene
from storyforge.produce.assemble import ScenePlan
from storyforge.produce.gems_assets import Background

log = logging.getLogger(__name__)


@dataclass
class Layer:
    char: str
    seq_pattern: str  # …/%04d.png
    seq_fps: int
    x: int  # top-left corner of the box on the canvas
    y: int
    parallax: float


@dataclass
class SceneJob:
    idx: int
    out_path: Path
    vlen: float
    fps: int
    output: tuple[int, int]
    canvas: tuple[int, int]
    bg_path: Path
    bg_color: str  # hex without '#'
    layers: list[Layer]
    quad: dict[str, str]
    pan_offset_t: str  # X(t) - Xc when panning, "0" otherwise
    crf: int


def build_scene_job(
    k: int, scene: Scene, plan: ScenePlan, seqs: dict[str, SeqInfo],
    bgs: list[Background], style: StyleConfig, gems: GemsStyleCfg, acfg: AnimateConfig, out_dir: Path,
    layers_override: list[Layer] | None = None,
) -> SceneJob:
    """Character position and timing are already in the PNG sequence (puppet_render); compose only needs the plan
    (length, frame count) and the scene index k (the default camera alternates).

    `layers_override`: the 3D (stage) path. Blender (Phase 1) renders the WHOLE SCENE into a single PNG
    sequence - not one sequence per character like the 2D rig-cutout - so there are no per-`ch.id` `seqs` to
    look up; the pipeline passes the list of layers (one layer) straight in instead of building it from
    `scene.chars`. That layer uses `parallax = 1.0` ON PURPOSE: Phase 3 moves the camera fully into 3D, where
    parallax becomes a consequence of real depth (each character at a different Y on the floor), so building
    per-layer parallax in the compose stage now would be building something about to be deleted. The 2D path does not pass this parameter - the default None keeps the old behaviour
    bit-for-bit."""
    output = tuple(style.render.output)
    canvas = layout.canvas_size(output, acfg.canvas_scale)
    bg = next(b for b in bgs if b.idx == scene.idx)
    camera = scene.camera or presets.default_camera(k)
    layers = layers_override if layers_override is not None else [
        Layer(ch.id, seqs[ch.id].pattern, seqs[ch.id].fps, seqs[ch.id].x, seqs[ch.id].y, seqs[ch.id].parallax)
        for ch in scene.chars
    ]
    quad = presets.camera_quad(camera, plan.frames, output, canvas, acfg.camera)
    off = presets.camera_pan_offset_t(camera, plan.video_len_s, output, canvas, acfg.camera)
    out_dir.mkdir(parents=True, exist_ok=True)
    return SceneJob(
        idx=scene.idx, out_path=out_dir / f"{scene.idx:02d}.mp4", vlen=plan.video_len_s, fps=style.render.fps, output=output,
        canvas=canvas, bg_path=bg.path, bg_color=_palette_bg(gems), layers=layers, quad=quad, pan_offset_t=off, crf=acfg.crf,
    )


def _palette_bg(gems: GemsStyleCfg) -> str:
    """Canvas colour that shows when the background does not cover everything (it cannot happen, since the background is scaled to cover) - the lightest colour of the first palette."""
    return gems.palettes[0].colors[-1].lstrip("#")


def _q(expr: str) -> str:
    return f"'{expr}'"


def scene_filter(job: SceneJob) -> tuple[list[str], str]:
    """(the -i args in order, filter_complex). Input 0 = colour canvas, 1 = background, 2.. = each character's PNG sequence."""
    cw, ch = job.canvas
    w, h = job.output
    inputs: list[str] = ["-f", "lavfi", "-i", f"color=c=0x{job.bg_color}:s={cw}x{ch}:r={job.fps}:d={job.vlen:.3f}"]
    inputs += ["-loop", "1", "-framerate", str(job.fps), "-t", f"{job.vlen:.3f}", "-i", str(job.bg_path)]
    parts: list[str] = [
        "[0:v]format=rgba[base]",
        f"[1:v]scale={cw}:{ch}:force_original_aspect_ratio=increase:flags=lanczos,crop={cw}:{ch},format=rgba[bg]",
        "[base][bg]overlay=0:0:format=auto[l0]",
    ]
    cur = "[l0]"
    for i, layer in enumerate(job.layers, start=1):
        inputs += ["-framerate", str(layer.seq_fps), "-start_number", "1", "-i", layer.seq_pattern]
        parts.append(f"[{i + 1}:v]format=rgba[s{i}]")
        x = f"{layer.x}"
        opts = ""
        if job.pan_offset_t != "0" and layer.parallax != 1.0:
            x = f"{layer.x}{-(layer.parallax - 1):+.3f}*{job.pan_offset_t}"  # explicit sign: a far layer (0.8) -> "+0.200*", not "--"
            opts = ":eval=frame"
        parts.append(f"{cur}[s{i}]overlay=x={_q(x)}:y={_q(str(layer.y))}{opts}:eof_action=repeat:format=auto[l{i}]")
        cur = f"[l{i}]"
    q = job.quad
    parts.append(
        f"{cur}format=yuv444p,perspective=x0={_q(q['x0'])}:y0={_q(q['y0'])}:x1={_q(q['x1'])}:y1={_q(q['y1'])}"
        f":x2={_q(q['x2'])}:y2={_q(q['y2'])}:x3={_q(q['x3'])}:y3={_q(q['y3'])}:interpolation=cubic:eval=frame,"
        f"scale={w}:{h}:flags=lanczos,setsar=1,format=yuv420p[vout]"
    )
    return inputs, ";\n".join(parts)


def compose_scene(job: SceneJob, log_dir: Path) -> Path:
    inputs, graph = scene_filter(job)
    log_dir.mkdir(parents=True, exist_ok=True)
    script = log_dir / f"scene-{job.idx:02d}.filter.txt"
    script.write_text(graph, encoding="utf-8")
    args = [
        *inputs,
        *filter_script_args(script),
        "-map", "[vout]", "-an",
        "-c:v", "libx264", "-crf", str(job.crf), "-preset", "medium", "-pix_fmt", "yuv420p",
        "-r", str(job.fps), "-t", f"{job.vlen:.3f}",
        str(job.out_path),
    ]
    job.out_path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(args, log_path=log_dir / f"scene-{job.idx:02d}.ffmpeg.log")
    return job.out_path


def compose_all(jobs: list[SceneJob], workers: int, log_dir: Path) -> list[Path]:
    """Run ffmpeg for each scene in parallel; keep order; an error in any scene propagates (never a video with a missing scene).

    When one scene fails, the scenes still queued are cancelled (no extra ffmpeg minutes for a video that will
    be discarded): the `stop` flag blocks workers right in the thread that just failed, `cancel_futures`
    removes the ones not yet picked up. A scene already running runs to the end (ffmpeg is not killed)."""
    stop = threading.Event()

    def run(job: SceneJob) -> Path:
        if stop.is_set():
            raise RuntimeError(f"scene {job.idx} skipped because another scene failed")
        try:
            return compose_scene(job, log_dir)
        except BaseException:
            stop.set()
            raise

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = [ex.submit(run, job) for job in jobs]
        try:
            return [f.result() for f in futures]
        except BaseException:
            ex.shutdown(cancel_futures=True)
            raise


def extract_frame(video: Path, t: float, dst: Path) -> Path:
    """One PNG frame at t (seconds) - the G1 composed-frame layer scores the mid-scene frame."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1", str(dst)])
    return dst

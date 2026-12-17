"""compose: a job from the character PNG sequences, a plain filter_complex (no mouth/rotate/enable); a small e2e runs real ffmpeg."""

import shutil
from pathlib import Path

import pytest
from PIL import Image

from storyforge.animate import compose
from storyforge.animate.puppet_render import SeqInfo
from storyforge.core import media
from storyforge.core.config import load_animate, load_style
from storyforge.core.media import probe_video
from storyforge.ingest.script_parser import load_script
from storyforge.produce import assemble
from storyforge.produce.gems_assets import Background
from storyforge.produce.timeline import Cue, SceneSpan, Timeline
from conftest import require_tool

ROOT = Path(__file__).resolve().parents[1]
ACFG = load_animate()


@pytest.fixture
def world(tmp_path):
    style = load_style()
    gems = style.gems("gems-cutout")
    script = load_script(ROOT / "tests" / "fixtures" / "gems-script.json")
    st = style.for_format("vertical").model_copy(update={"render": style.for_format("vertical").render.model_copy(update={"fps": 10})})
    bgs = []
    for sc in script.scenes:
        p = tmp_path / f"bg_{sc.idx:02d}.png"
        Image.new("RGB", (108, 192), (200, 150, 80)).save(p)
        bgs.append(Background(sc.idx, p, "p", 1, 0))
    cues = [Cue(1, 0, "a.", 0.5, 1.5), Cue(2, 0, "c.", 3.65, 4.65), Cue(2, 1, "d?", 5.1, 6.1, "wolf"), Cue(3, 0, "g.", 9.7, 11.7, "grandma")]
    tl = Timeline(cues=cues, scenes=[SceneSpan(1, 0, 3.25), SceneSpan(2, 3.25, 9.3), SceneSpan(3, 9.3, 12.7)], total_s=12.7)
    plans = assemble.plan_scenes(tl, st)

    def seqs_for(k):
        out = {}
        for ch in script.scenes[k].chars:
            d = tmp_path / "puppets" / f"{k + 1:02d}" / ch.id
            d.mkdir(parents=True, exist_ok=True)
            n = int(plans[k].video_len_s * 12) + 1
            for i in range(n):
                im = Image.new("RGBA", (40, 80), (0, 0, 0, 0))
                im.paste((120, 80, 40, 255), (5 + i % 3, 5, 35, 75))
                im.save(d / f"{i + 1:04d}.png")
            out[ch.id] = SeqInfo(ch.id, str(d / "%04d.png"), 12, n, 30 + 10 * len(out), 100, 40, 80, 1.2 if ch.depth == "near" else 1.0)
        return out

    return {"script": script, "style": st, "gems": gems, "bgs": bgs, "tl": tl, "plans": plans, "tmp": tmp_path, "seqs_for": seqs_for}


def _job(w, k):
    sc = w["script"].scenes[k]
    return compose.build_scene_job(k, sc, w["plans"][k], w["seqs_for"](k), w["bgs"], w["style"], w["gems"], ACFG, w["tmp"] / "scenes")


def test_job_geometry_and_layers(world):
    j = _job(world, 1)
    assert j.canvas == (1296, 2304) and j.output == (1080, 1920) and j.fps == 10 and len(j.layers) == 2
    assert [l.char for l in j.layers] == ["little-red", "wolf"] and j.layers[1].parallax == 1.2 and j.layers[0].seq_fps == 12
    assert j.vlen == pytest.approx(world["plans"][1].video_len_s)


def test_scene_filter_shape_has_no_mouth_or_rotate(world):
    inputs, graph = compose.scene_filter(_job(world, 1))
    assert inputs.count("-i") == 4  # canvas + background + 2 sequences
    assert "-framerate" in inputs and "12" in inputs and "%04d.png" in " ".join(inputs)
    assert graph.count("overlay=") == 3 and "perspective=" in graph and "[vout]" in graph
    assert "enable=" not in graph and "rotate=" not in graph
    assert "overlay=x='30':y='100'" in graph  # a numeric position, not an expression


def test_layers_override_single_whole_scene_layer(world):
    """The 3D (stage) path: Blender draws the WHOLE SCENE into a single PNG sequence (not one sequence per character
    as in the 2D puppet_render), so the pipeline passes ONE `Layer` straight through `layers_override` instead of letting
    `build_scene_job` build layers from `scene.chars`/`seqs` (scene 1 in the world has 2 characters - job.layers
    must still hold exactly ONE layer, not 2). Verifies the canvas geometry, the output, and that job.vlen matches
    the computed plan. No real Blender/ffmpeg needed."""
    k = 1
    sc = world["script"].scenes[k]
    seq = SeqInfo(
        char="__stage__", pattern=str(world["tmp"] / "stage" / "%04d.png"),
        fps=world["style"].render.fps, frames=round(world["plans"][k].video_len_s * world["style"].render.fps),
        x=0, y=0, w=1296, h=2304, parallax=1.0,
    )
    layer = compose.Layer(seq.char, seq.pattern, seq.fps, seq.x, seq.y, seq.parallax)
    j = compose.build_scene_job(
        k, sc, world["plans"][k], {}, world["bgs"], world["style"], world["gems"], ACFG,
        world["tmp"] / "stage-scenes", layers_override=[layer],
    )
    assert j.layers == [layer]
    assert j.canvas == (1296, 2304) and j.output == (1080, 1920)
    assert j.vlen == pytest.approx(world["plans"][k].video_len_s)


def test_pan_adds_parallax_term(world):
    sc = world["script"].scenes[1].model_copy(update={"camera": "pan_left"})
    j = compose.build_scene_job(1, sc, world["plans"][1], world["seqs_for"](1), world["bgs"], world["style"], world["gems"], ACFG, world["tmp"] / "s")
    _, graph = compose.scene_filter(j)
    assert "eval=frame" in graph and "-0.200*" in graph  # near: -(1.2-1)*offset(t)
    far = {c: SeqInfo(s.char, s.pattern, s.fps, s.frames, s.x, s.y, s.w, s.h, 0.8) for c, s in world["seqs_for"](1).items()}
    j = compose.build_scene_job(1, sc, world["plans"][1], far, world["bgs"], world["style"], world["gems"], ACFG, world["tmp"] / "s")
    _, graph = compose.scene_filter(j)
    assert "+0.200*" in graph and "--" not in graph  # far: -(0.8-1) = +0.2, explicit sign, not "--"


def test_filter_script_flag_follows_ffmpeg_major(monkeypatch):
    # -filter_complex_script was dropped in ffmpeg 9; -/opt (loads a value from a file) exists since ffmpeg 7
    p = Path("x.txt")
    monkeypatch.setattr(media, "ffmpeg_major", lambda: 7)
    assert media.filter_script_args(p) == ["-/filter_complex", str(p)]
    monkeypatch.setattr(media, "ffmpeg_major", lambda: 6)
    assert media.filter_script_args(p) == ["-filter_complex_script", str(p)]


def test_ffmpeg_major_parses_real_binary_and_rejects_git_builds():
    require_tool("ffmpeg", shutil.which("ffmpeg"))
    assert media.ffmpeg_major() >= 4
    assert media._parse_ffmpeg_major("ffmpeg version 4.4.2-0ubuntu0.22.04.1 Copyright") == 4
    assert media._parse_ffmpeg_major("ffmpeg version n7.1 Copyright") == 7
    with pytest.raises(media.MediaError):
        media._parse_ffmpeg_major("ffmpeg version N-118000-gabc Copyright")


def test_camera_default_alternates_and_exit(world):
    assert compose.presets.default_camera(0) == "push_in" and compose.presets.default_camera(1) == "pull_out"
    j0, j2 = _job(world, 0), _job(world, 2)
    assert "on/" in j0.quad["x0"] and j0.quad["x0"] != j2.quad["x0"]  # push_in vs pull_out


def test_compose_scene_renders_correct_length(world):
    require_tool("ffmpeg", shutil.which("ffmpeg"))
    j = _job(world, 1)
    out = compose.compose_scene(j, world["tmp"] / "logs")
    info = probe_video(out)
    assert abs(info["duration"] - j.vlen) < 0.15 and info["width"] == 1080 and info["height"] == 1920


def test_compose_all_keeps_order_and_propagates_errors(world, monkeypatch):
    jobs = [_job(world, k) for k in range(3)]
    calls = []

    def fake(job, log_dir):
        calls.append(job.idx)
        if job.idx == 2:
            raise RuntimeError("boom")
        return job.out_path

    monkeypatch.setattr(compose, "compose_scene", fake)
    with pytest.raises(RuntimeError):
        compose.compose_all(jobs, 2, world["tmp"] / "logs")
    assert 2 in calls
    monkeypatch.setattr(compose, "compose_scene", lambda job, log_dir: job.out_path)
    assert [p.name for p in compose.compose_all(jobs, 2, world["tmp"] / "logs")] == ["01.mp4", "02.mp4", "03.mp4"]

"""render: locate the Blender binary following the find_rhubarb pattern; when it runs it must produce every frame."""

from pathlib import Path

import pytest

# tests/ is not a package; pytest adds the tests/ directory to sys.path itself so it can be imported directly.
from conftest import require_tool

from storyforge.core.config import ConfigError, load_stage
from storyforge.stage import render


def test_wrong_configured_path_raises_config_error(tmp_path):
    with pytest.raises(ConfigError, match="blender"):
        render.find_blender(str(tmp_path / "missing-file"))


def test_unconfigured_reads_the_environment_variable(monkeypatch, tmp_path):
    fake = tmp_path / "blender.exe"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setenv("BLENDER_BIN", str(fake))
    assert render.find_blender(None) == str(fake)


def test_wrong_environment_variable_also_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("BLENDER_BIN", str(tmp_path / "missing"))
    with pytest.raises(ConfigError, match="BLENDER_BIN"):
        render.find_blender(None)


def test_render_produces_every_frame(tmp_path):
    """Render-layer test: slow, needs a real Blender. Without Blender it skips - and that skip MUST show up."""
    binary = require_tool("blender", render.find_blender(load_stage().blender_bin))
    from pathlib import Path

    from storyforge.stage import plan as P

    cfg = load_stage()
    sp = P.ScenePlan3D(
        plan_version=P.PLAN_VERSION, story_id="t", lang="vi", fmt="vertical", scene_idx=1,
        fps=25, duration_s=0.4, output=(128, 128), camera_move="hold", focal_mm=cfg.focal_mm,
        engine=cfg.engine, samples=cfg.samples, outline_m=cfg.outline_m, sensor_mm=cfg.sensor_mm,
        device=cfg.device, release_width=128,
        camera=[P.CameraKey(0.0, (0.0, 0.0, 1.55), (1.3, 0.0, 0.0))], backdrop=[],
        cast=[], provenance={},
    )
    plan_path = tmp_path / "scene_plan.json"
    sp.to_json(plan_path)
    frames = render.render_scene(sp, plan_path, Path("assets/cast/base"), tmp_path / "frames", cfg)
    assert len(frames) == 10
    assert all(f.exists() for f in frames)
    prov = render.blender_provenance(binary)
    assert "blender" in prov  # makes use of the binary: confirm the provenance can be read from the very binary that just rendered


def test_require_tool_records_the_skip():
    """Guard the mechanism itself: a missing tool must both skip and RECORD it, never skip silently."""
    from conftest import SKIPPED_SUITES, require_tool

    before = SKIPPED_SUITES.get("fake-tool", 0)
    with pytest.raises(BaseException) as ei:
        require_tool("fake-tool", None)
    assert "Skipped" in type(ei.value).__name__
    assert SKIPPED_SUITES["fake-tool"] == before + 1
    SKIPPED_SUITES.pop("fake-tool", None)


def _dummy_plan(tmp_path, *, with_mouth: bool, cues=None, duration_s: float = 0.04, suffix: str = "",
                   w: int = 512, h: int | None = None):
    """A one-frame plan with one placeholder character standing still, facing the camera.

    `with_mouth=False` drops `mouth_slot` - `mouth.apply` then builds no mouth block, so the two
    renders differ only in the mouth geometry.
    """
    from storyforge.core.config import load_archetype, load_stage
    from storyforge.stage import figure
    from storyforge.stage import plan as P

    cfg = load_stage()
    arche = load_archetype("placeholder")
    height_m, fps = 1.20, 25
    cp = P.CharPlan(
        char="dummy", archetype="placeholder", mesh="builtin:blockman", height_m=height_m,
        materials=dict(arche.defaults), accessories=[],
        clip_actions=dict(arche.clips), bones=dict(arche.bones),
        # facing_deg = 0 -> the face turns to the camera; depth 4.60 m is `depth_m.mid` of config/stage.yaml.
        path=[P.PathKey(0.0, (0.0, 4.60), 0.0)],
        clips=[P.ClipRef("idle", 0.0, duration_s, 0.0, 1.0)],
        mouth=([P.MouthKey(*c) for c in cues] if cues else [P.MouthKey(0.0, 1.0, "E")]) if with_mouth else [],
        figure=figure.build_figure(height_m), actions=figure.build_actions(height_m, fps),
        stride_m=figure.walk_stride_m(height_m),
        mouth_slot="head" if with_mouth else None,
    )
    sp = P.ScenePlan3D(
        plan_version=P.PLAN_VERSION, story_id="t-mouth", lang="vi", fmt="vertical", scene_idx=1,
        fps=fps, duration_s=duration_s, output=(w, h or round(w / 0.5625)), camera_move="hold",
        focal_mm=cfg.focal_mm, engine=cfg.engine, samples=8, outline_m=cfg.outline_m,
        sensor_mm=cfg.sensor_mm, device=cfg.device, release_width=w,
        # The pitch angle is exactly that of the real plan build_scene_plan generates for the packaged stage.
        camera=[P.CameraKey(0.0, (0.0, 0.0, 1.55), (1.4909663410826592, 0.0, 0.0))],
        backdrop=[], cast=[cp], provenance={},
    )
    plan_path = tmp_path / f"plan_{suffix or ('with' if with_mouth else 'without')}.json"
    sp.to_json(plan_path)
    return sp, plan_path, cfg


def _count_dark_pixels(frame: Path) -> int:
    """The number of OPAQUE pixels darker than the skin colour - catches even a thin mouth block anti-aliased into a brown smear.

    `_count_ink_pixels` filters by "near grey" so it misses the `A` (closed) block: it is only ~0.007 m tall, and anti-aliasing
    with the skin colour yields brown, not grey. This is exactly the trap that made the first measurement on the video misread
    "mouth missing for 13 consecutive frames" when in fact only 1 frame was missing.
    """
    import numpy as np
    from PIL import Image

    a = np.asarray(Image.open(frame).convert("RGBA"), dtype=np.int16)
    return int(((a[..., :3].sum(axis=-1) < 430) & (a[..., 3] > 200)).sum())


def _count_ink_pixels(frame: Path) -> int:
    """The number of pixels with exactly the colour `build_scene.INK` (0.10 linear -> #595959 in sRGB)."""
    import numpy as np
    from PIL import Image

    a = np.asarray(Image.open(frame).convert("RGBA"), dtype=np.int16)
    rgb, alpha = a[..., :3], a[..., 3]
    near_ink = (np.abs(rgb - 89).max(axis=-1) <= 6) & (rgb.max(axis=-1) - rgb.min(axis=-1) <= 4)
    return int((near_ink & (alpha > 200)).sum())


def test_mouth_block_produces_pixels_on_the_frame(tmp_path):
    """The mouth block must PRODUCE PIXELS on the rendered frame, not merely exist in the scene.

    Bug of 2026-09-25: `build_scene.py` passed the OUTLINE SHELL material (`ink_material`) to `mouth.apply`.
    That material is deliberately TRANSPARENT on the front face - the outline shell must reveal the character's body inside it -
    while the mouth plane always faces STRAIGHT at the camera (`mouth.py` rotates 90 deg about X so the normal
    points to -y), i.e. always the FRONT face. Result: an invisible mouth, the character appeared with a blank
    face, and NO error raised an alarm. No test caught it at the time, because the mouth blocks were still built in full,
    all six, and still showed/hid on schedule - they just produced no pixel.

    Compare the NUMBER OF INK PIXELS between two renders that differ only in `mouth_slot`. Counting ink on ONE frame
    does not work, because the ink outline shares the `INK` colour so hundreds of ink pixels are always there whether the
    mouth shows or not - which is exactly what makes this bug invisible to a naive count.
    """
    from storyforge.stage import render

    cfg = load_stage()
    require_tool("blender", render.find_blender(cfg.blender_bin))

    counts = {}
    for with_mouth in (False, True):
        sp, plan_path, cfg = _dummy_plan(tmp_path, with_mouth=with_mouth)
        out_dir = tmp_path / ("frames_with" if with_mouth else "frames_without")
        frames = render.render_scene(sp, plan_path, Path("assets/cast/base"), out_dir, cfg)
        assert len(frames) == 1
        counts[with_mouth] = _count_ink_pixels(frames[0])

    # The ink outline is present in BOTH renders, so the comparison is a difference, not "is there ink or not".
    assert counts[False] > 0, "no ink pixel at all, not even the outline - the outline shell is broken, see add_outline"
    assert counts[True] - counts[False] > 20, (
        f"the mouth block produces no pixels: ink WITH mouth_slot = {counts[True]}, WITHOUT = {counts[False]}; "
        "almost certainly `mouth.apply` is receiving the outline shell material instead of the flat ink material"
    )


def test_no_frame_loses_the_mouth_block_entirely(tmp_path):
    """Between two cues the rest block `A` must always remain - no frame may have an EMPTY mouth.

    Bug of 2026-09-25, counted on the Step 0-bis render pass (scene 02): 6 frames of `little-red` and 13 frames
    of `soi` had no mouth block at all. `mouth.apply` hid `A` at `f0 - 1` while the new viseme block only
    showed from `f0`; show/hide is keyed with CONSTANT interpolation so the hide key at `f0 - 1` took effect immediately from that
    frame, leaving exactly one frame of a mouthless face before the other block switched on. It violated the REST-STATE CONTRACT
    written at the top of `mouth.py`, and no error raised an alarm - just a 40 ms blink on the video.

    Compare each frame against the OUTLINE-INK baseline (the `mouth_slot=None` version, with no mouth block built): every frame with a
    mouth must have more ink than the baseline. Comparing within one frame is impossible because the ink outline shares the `INK` colour.
    """
    from storyforge.stage import render

    cfg = load_stage()
    require_tool("blender", render.find_blender(cfg.blender_bin))

    # Two cues separated by a gap: f0=1..f1=4, then f0=8..f1=11 at 25 fps. Frames 4..7 are the gap,
    # where `A` must show; frame 7 (= f0 - 1 of the next cue) is exactly the frame that was punched out before the fix.
    # A width of 1296 px = the real canvas, since px/m is decided by the WIDTH and the `A` (closed) block is only
    # ~0.007 m tall: at 512 px it comes out at 0.87 px, below one pixel and so not countable. At 1296 px it is ~2.2 px,
    # which matches what the eye sees on the real video. To compensate the frame height is cut to 600 px (the camera aims at the
    # middle, the character's head sits right on the optical axis) so rendering 13 frames stays fast.
    cues = [(0.0, 0.12, "C"), (0.28, 0.40, "C")]
    sp, plan_path, cfg = _dummy_plan(tmp_path, with_mouth=True, cues=cues, duration_s=0.52,
                                     suffix="gap", w=1296, h=600)
    frames = render.render_scene(sp, plan_path, Path("assets/cast/base"), tmp_path / "gap", cfg)
    assert len(frames) == 13

    sp0, plan0, cfg = _dummy_plan(tmp_path, with_mouth=False, duration_s=0.04, suffix="base",
                                  w=1296, h=600)
    base_frames = render.render_scene(sp0, plan0, Path("assets/cast/base"), tmp_path / "base", cfg)
    baseline = _count_dark_pixels(base_frames[0])

    counts = [_count_dark_pixels(f) for f in frames]
    empty = [i for i, n in enumerate(counts) if n <= baseline]
    assert not empty, (
        f"frames {empty} have no mouth block (ink = outline baseline {baseline}); all: {counts} - "
        "see `mouth.apply`: `A` is hidden one frame too early compared with when the viseme block shows"
    )

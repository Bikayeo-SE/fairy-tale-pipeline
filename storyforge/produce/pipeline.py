"""Core of rendering one story, shared by scripts/render_one.py and produce/worker.py.

The order of steps follows CLAUDE.md: G0 -> chars -> [images -> G1] per format -> voice -> align
-> assemble per (lang, format). There is no sys.exit here; the result comes back as a `RenderOutcome`
and the caller decides the exit code.

gems-cutout (D-035, rig-cutout): after G1 the backgrounds get ground (vision measures the ground of each background, per format); after align comes
lipsync (once per lang) -> puppet_render for each scene in parallel (rig -> puppet -> frame -> PNG sequence)
-> compose each scene in parallel (per lang/format) -> G1 composited-frame layer (the middle frame of each scene, first lang only,
no regeneration) -> assemble takes the scene videos. Extra directories:
    out/work/<story_id>/<lang>/            mouth_cues.json ({"stub": bool, "cues": [...]})
    out/work/<story_id>/<lang>/<format>/   puppets/<idx>/<char>/%04d.png+meta.json (deleted after compose unless
                                           KEEP_PUPPETS=1), scenes/<idx>.mp4,
                                           logs/scene-XX.filter.txt, frames/<idx>.png
    each format's render_log.json also has `ground_fallback` (scenes that used the fixed grid) and `rig_fps`.
    each format's gate_status.json also has `lipsync_stub` (fake mouth shapes -> G2 must block when publishing is on).

Formats: each format
(vertical 9:16, horizontal 16:9) has its own set of scene images and its own G1 pass; the voice + timeline
+ WhisperX are shared by all formats of one lang. Directories:
    out/work/<story_id>/<lang>/            voice/, voice.wav, timeline.json, words.json
    out/work/<story_id>/<lang>/<format>/   subs-<lang>.ass, filter_complex.txt, render_log.json, gate_status.json
    out/renders/<slug>/<chapter>/<story_id>-<lang>-<format>.mp4
"""

from __future__ import annotations

import functools
import json
import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from storyforge.animate import (
    asset_check,
    compose,
    ground,
    lipsync,
    motion,
    puppet_render,
)
from storyforge.comply import gate_assets, gate_image, gate_script
from storyforge.comply.llm import LLM, build_llm
from storyforge.comply.ruleset import load_ruleset
from storyforge.core.config import (
    ROOT,
    ConfigError,
    GemsStyleCfg,
    ImagesConfig,
    PaletteDef,
    StyleConfig,
    load_animate,
    load_comply,
    load_images,
    load_music,
    load_rig,
    load_settings,
    load_stage,
    load_style,
    load_tale,
    load_voice,
)
from storyforge.ingest.script_parser import Scene, Script, load_script
from storyforge.produce import (
    align,
    assemble,
    casting,
    chars,
    gems_assets,
    images,
    music,
    stubs,
    voice,
)
from storyforge.produce.imagegen import FakeImageGen, GeminiImageGen, ImageGen
from storyforge.produce.stubs import FakeGemsGen, StubVision
from storyforge.stage import plan as stage_plan
from storyforge.stage import render as stage_render

log = logging.getLogger(__name__)

RENDERS_DIR = ROOT / "out" / "renders"  # <slug>/<chapter>/<story_id>-<lang>-<format>.mp4


def _amend_render_log(work_dir: Path, extra: dict) -> None:
    """Add the gems fields (ground_fallback, rig_fps) to the render_log.json that assemble just wrote."""
    p = work_dir / "render_log.json"
    rl = json.loads(p.read_text(encoding="utf-8"))
    p.write_text(json.dumps(rl | extra, ensure_ascii=False, indent=2), encoding="utf-8")


def _gems_regen_background(
    scene: Scene, note: str, *, script: Script, gems: GemsStyleCfg, palette: PaletteDef, style: StyleConfig,
    images_cfg: ImagesConfig, gen: ImageGen, scenes_root: Path,
) -> images.SceneImage | None:
    """A background regenerated at the request of the frame layer (VLM) must pass through the asset layer again (rule 2 for images, C2):
    check the texture locally at once; if it fails, regenerate with the reasons, at most `asset_check.max_attempts` attempts.
    None = the ladder was blocked OR it is still flat after every attempt; gate_image queues it for a human."""
    a = gems.asset_check
    cur_note = note
    for _ in range(a.max_attempts):
        b = gems_assets.generate_background(scene, script.story_id, gems, palette, style, images_cfg, gen, scenes_root, force=True, note=cur_note)
        if b is None:
            return None
        reasons = asset_check.check_background(b.path, a)
        if not reasons:
            return images.SceneImage(b.idx, b.path, b.prompt, b.attempts, b.ladder_step)
        cur_note = note + "; " + "; ".join(reasons)
    log.warning("background of scene %d regenerated from the frame layer is still flat after %d attempts", scene.idx, a.max_attempts)
    return None


@dataclass
class RenderOptions:
    script_path: Path
    langs: list[str] = field(default_factory=lambda: ["vi"])
    formats: list[str] | None = None  # None = style.default_formats
    stub_images: bool = False
    stub_voice: bool = False
    skip_gates: bool = False
    skip_g0: bool = False
    music: Path | None = None
    out: Path | None = None  # a file (one lang, one format) or a directory
    work_dir: Path | None = None
    prescale: int | None = None
    stage3d: bool = False  # build the characters with Blender 3D (a parallel path, replacing 2D puppet_render)


@dataclass
class RenderOutcome:
    status: str  # "done" | "human_queue"
    script: Script
    work_dir: Path
    outputs: dict[str, Path]  # "lang/format" -> mp4
    gate_status: dict
    human_queue_path: Path | None = None
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "done"

    @property
    def langs(self) -> list[str]:
        return sorted({k.split("/")[0] for k in self.outputs})


def output_name(script: Script, lang: str, fmt: str) -> str:
    return f"{script.story_id}-{lang}-{fmt}.mp4"


def _out_path(opts: RenderOptions, script: Script, lang: str, fmt: str) -> Path:
    name = output_name(script, lang, fmt)
    if opts.out is None:
        return RENDERS_DIR / script.slug / script.chapter / name
    single = len(opts.langs) == 1 and len(opts.formats or []) == 1
    if single and opts.out.suffix != "":
        return opts.out
    return opts.out / name


def render_story(opts: RenderOptions) -> RenderOutcome:
    t0 = time.monotonic()
    langs = opts.langs
    if any(lang not in ("vi", "en") for lang in langs):
        raise ConfigError(f"lang accepts only vi/en, got {langs}")
    if opts.skip_gates and opts.skip_g0:
        raise ConfigError("--skip-g0 and --skip-gates are mutually exclusive: --skip-g0 still runs G1, --skip-gates skips both")

    base_style = load_style()
    formats = list(opts.formats or base_style.default_formats)
    styles = {f: base_style.for_format(f) for f in formats}  # ConfigError for an unknown name
    opts.formats = formats
    if opts.prescale:
        for f, st in styles.items():
            kb = st.ken_burns.model_copy(update={"prescale_width": opts.prescale})
            styles[f] = st.model_copy(update={"ken_burns": kb})
    voice_cfg = load_voice()
    comply_cfg = load_comply()
    music_cfg = load_music()
    images_cfg = load_images()
    acfg = load_animate()
    load_settings()
    script = load_script(opts.script_path)
    # I4(a): a missing `en` (or a scene with no sentences) must fail here, before any step that costs money and before the work dir is created
    for lang in langs:
        script.sentence_units(lang)
    tale = load_tale(script.slug)

    spot = base_style.spot(tale.spot_color_key)
    if script.spot_color != spot.hex:
        raise ConfigError(
            f"spot_color {script.spot_color} in the script differs from the colour {spot.key} ({spot.hex}) that tales/{tale.slug}.yaml specifies"
        )
    if script.style_key not in base_style.known_styles():
        raise ConfigError(f"style_key {script.style_key!r} is not in style.yaml; available: {base_style.known_styles()}")
    # gems-cutout: gems/palette are used to build the asset prompts (branch below); check palette_key early,
    # before the work dir and any step that costs money, so ConfigError fires at once if palette_key is missing or unknown.
    gems = base_style.gems(script.style_key) if script.style_key in base_style.styles else None
    palette = gems.palette(script.palette_key) if gems is not None else None
    if opts.stage3d and gems is None:
        # The 3D path (stage) only REPLACES the source of the PNG sequences of the gems-cutout path (Blender draws instead of
        # puppet_render); it still needs every gems asset (backgrounds, ground, mouth_cues). Without a check here the failure
        # would surface late as a confusing KeyError when looking up `gems_bgs[fmt]`.
        raise ConfigError(
            f"--stage3d works only with the gems-cutout style, the script uses style_key={script.style_key!r}"
        )
    # I3: real voice + gems -> check Rhubarb RIGHT AWAY, before the work dir and every step that costs money (sheet, pose, background, TTS).
    # A wrongly configured path -> ConfigError propagates (fail loud); not found -> only a warning, and mouth_cues will be stubbed.
    if gems is not None and not opts.stub_voice:
        rb = lipsync.find_rhubarb(acfg.rhubarb_bin)
        if rb is None:
            log.warning("rhubarb not available (RHUBARB_BIN/PATH); mouth shapes are stubbed; this video must not be published")
        else:
            log.info("rhubarb: %s", rb)

    work = opts.work_dir or ROOT / "out" / "work" / script.story_id
    work.mkdir(parents=True, exist_ok=True)
    log.info("%s | %d scenes | lang=%s | format=%s", tale.title_vi, len(script.scenes), ",".join(langs), ",".join(formats))

    gate_status: dict = {
        "g0_passed": False, "g1_passed": dict.fromkeys(formats, False),
        "skip_gates": opts.skip_gates, "skip_g0": opts.skip_g0,
    }
    # gems-cutout: G1 composited-frame layer (after compose); textbook has no such layer, keep False
    gate_status["g1_frame_passed"] = dict.fromkeys(formats, False)
    g0deps = None
    run_g0 = not (opts.skip_gates or opts.skip_g0)
    if opts.skip_gates:
        log.warning("=" * 70)
        log.warning("SKIPPING G0/G1 (--skip-gates). This render has NOT PASSED MODERATION and must not be published.")
        log.warning("=" * 70)
    else:
        # G0 scores and rewrites scripts with dialogue (D-063): `Scene.text` carries a [speaker] label and the rewriter
        # returns `lines` for dialogue scenes. The old block ("stage 4") was removed.
        if opts.skip_g0:
            log.warning("=" * 70)
            log.warning("SKIPPING G0 (--skip-g0): the script is NOT checked; G1 still runs. g0_passed=false -> must not be published (D-036).")
            log.warning("=" * 70)
        g0deps = gate_script.build_deps(comply_cfg)

    # ---- G0
    if g0deps is not None and run_g0:
        outcome = gate_script.run(script, tale, langs, g0deps)
        if outcome.verdict == "error":
            raise ConfigError("G0 provider error -> fail closed, stopping. See out/screenings/screenings.jsonl")
        if outcome.verdict == "human_queue":
            log.error("G0: %d rewrite attempts did not pass -> human review queue: %s", outcome.attempts, outcome.human_queue_path)
            return RenderOutcome("human_queue", script, work, {}, gate_status, outcome.human_queue_path, time.monotonic() - t0)
        script = outcome.script
        # The rewrite may contain a new scene missing image_prompt (the rewriter builds `image_prompt=ip_new or ""`):
        # check again as when loading the file, before paying for image generation.
        script.check_visuals()
        gate_status["g0_passed"] = True
        (work / "script.gated.json").write_text(json.dumps(script.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
        log.info("G0 PASS after %d rewrite attempts", outcome.attempts)

    # ---- chars (shared by every format) + images + G1 per format
    sheets: dict = {}
    image_paths: dict[str, list[Path]] = {}
    gems_bgs: dict[str, list[gems_assets.Background]] = {}  # backgrounds per format (already past the gate if any) for compose
    grounds: dict[str, dict[int, ground.Ground]] = {}  # ground per format/scene (vision on the backgrounds that passed the gate) for plan_char
    ground_fallback: dict[str, list[int]] = {}  # scenes that used the fixed grid (vision failed); recorded in render_log, does not fail closed
    if gems is not None:
        # gems-cutout: gems sheet -> poses + mouths (shared by formats) -> backgrounds per format -> two-layer G1.
        # Characters are composed onto the background in the lang/format loop below (it needs the timeline); the composited-frame layer is scored after compose.
        assets_root = work / "assets" if opts.stub_images else ROOT / "assets"
        chars_root, scenes_root = assets_root / "chars", assets_root / "scenes"
        if opts.stub_images:
            gen = FakeGemsGen(palette, gems.key_color)
            vision: LLM = StubVision()
        else:
            gen = GeminiImageGen(images_cfg.timeout_s)
            vision = g0deps.llm if g0deps is not None else build_llm(comply_cfg.llm)
            suffix = f"{gems.style_text(palette)} {gems.sheet_suffix}"
            # refs=(): the anchor images in assets/style/ are two-colour textbook, and sending them along would pull the gems sheet off-style (I2).
            # descriptions: the sheet is the reference image for rig/mouths (build_rigs/build_mouths use character_look)
            # -> the same `look` description, not the textbook character_sheets of tales/*.yaml (C2).
            descriptions = {c: gems_assets.character_look(script, tale, c) for c in script.characters}
            sheets = chars.build_sheets(
                tale, list(script.characters), script.spot_color, base_style, images_cfg, gen,
                suffix=suffix, subdir="gems", chars_root=chars_root, refs=(), descriptions=descriptions,
            )
        if opts.stage3d:
            # stage3d only REPLACES the source of the character PNG sequences (Blender, not 2D puppet_render); the rig sheet
            # (2D pose) and the magenta mouth table are never opened: 2D puppet_render/compose is the only
            # place that reads them (rig -> PuppetCache -> frame; mouth table -> mouth overlay). Generating and scoring
            # them here (G1 asset layer, gate_assets) would cost Gemini money + time for assets
            # nobody uses (task-10, "Fix 6"). Backgrounds/ground/mouth_cues (mouth shapes from audio, unlike the
            # mouth image table) are still generated as usual below: Blender needs all three.
            rigs: dict = {}
            mouths: dict = {}
        else:
            # one rig per character (body from the script); vision anchors keypoints + mouth; the G1 asset layer runs check_rig
            rigs = gems_assets.build_rigs(script, tale, sheets, gems, palette, images_cfg, gen, vision, chars_root, comply_cfg.human_queue_dir)
            mouths = gems_assets.build_mouths(script, tale, sheets, gems, palette, images_cfg, gen, chars_root, comply_cfg.human_queue_dir)
        for fmt in formats:
            style = styles[fmt]
            bgs = gems_assets.build_backgrounds(script, gems, palette, style, images_cfg, gen, scenes_root, comply_cfg.human_queue_dir)
            if g0deps is not None:
                adeps = gate_assets.AssetGateDeps(g0deps.log, g0deps.rs, comply_cfg, gems, palette, images_cfg, gen, vision, style, scenes_root, chars_root)
                ga = gate_assets.run(script, tale, sheets, bgs, rigs, mouths, adeps)
                if ga.verdict == "human_queue":
                    log.error("G1 assets (%s): did not pass after %d attempts -> human review queue: %s", fmt, ga.attempts, ga.human_queue_path)
                    return RenderOutcome("human_queue", script, work, {}, gate_status, ga.human_queue_path, time.monotonic() - t0)
                bgs, rigs, mouths = ga.backgrounds, ga.rigs, ga.mouths
                # frame layer on the background: VLM rubric with the gems brief; no colour counting, no shading check. A background
                # regenerated goes through the asset layer again (C2). The COMPOSITED frame (characters on the background) is scored once more after compose.
                scene_images = [images.SceneImage(b.idx, b.path, b.prompt, b.attempts, b.ladder_step) for b in bgs]
                regen = functools.partial(
                    _gems_regen_background, script=script, gems=gems, palette=palette, style=style,
                    images_cfg=images_cfg, gen=gen, scenes_root=scenes_root,
                )
                g1deps = gate_image.build_deps(
                    g0deps, style, images_cfg, gen, check_colors=False, regenerate=regen,
                    style_brief=gems.vlm_brief(palette), regen_hint=gems.regen_hint,
                )
                g1 = gate_image.run(script, scene_images, sheets, g1deps)
                if g1.verdict == "error":
                    raise ConfigError(f"G1 ({fmt}) provider error -> fail closed, stopping. See out/screenings/screenings.jsonl")
                if g1.verdict == "human_queue":
                    log.error("G1 (%s): the background did not pass after %d regeneration attempts -> human review queue: %s", fmt, g1.attempts, g1.human_queue_path)
                    return RenderOutcome("human_queue", script, work, {}, gate_status, g1.human_queue_path, time.monotonic() - t0)
                # the background may have been regenerated at the frame layer -> keep the post-gate version for compose
                gems_bgs[fmt] = [gems_assets.Background(im.idx, im.path, im.prompt, im.attempts, im.ladder_step) for im in g1.images]
                gate_status["g1_passed"][fmt] = True
                log.info("G1 (%s) PASS: assets %d attempts, frame %d attempts", fmt, ga.attempts, g1.attempts)
            else:
                gems_bgs[fmt] = bgs
            image_paths[fmt] = [b.path for b in gems_bgs[fmt]]  # kept for comparison/logging as in textbook
            # the ground (horizon, floor, sit/lie surfaces) is asked of vision on the background that HAS passed the gate; cached as bg_XX.ground.json by background sha1
            grounds[fmt] = ground.build_grounds(gems_bgs[fmt], vision, scenes_root, script.story_id, fmt)
            fb = sorted(i for i, g in grounds[fmt].items() if g.fallback)
            if fb:
                log.warning("ground (%s): scenes %s use the fixed grid (vision failed / wrong geometry)", fmt, fb)
            ground_fallback[fmt] = fb
        (work / "gems_assets.json").write_text(json.dumps({
            "rigs": {c: {"path": str(r.path), "body": r.body, "raw_sha1": r.raw_sha1} for c, r in rigs.items()},
            "mouths": {c: {k: str(v) for k, v in m.cells.items()} for c, m in mouths.items()},
            "ground": {fmt: {str(i): g.to_dict() | {"fallback": g.fallback} for i, g in gs.items()} for fmt, gs in grounds.items()},
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        if opts.stub_images:
            gen = FakeImageGen(base_style.palette.paper, base_style.palette.ink, script.spot_color)
        else:
            gen = GeminiImageGen(images_cfg.timeout_s)
            sheets = chars.build_sheets(tale, list(script.characters), script.spot_color, base_style, images_cfg, gen)

        for fmt in formats:
            style = styles[fmt]
            if opts.stub_images:
                paths = stubs.stub_images(script, style, work / "scenes" / fmt)
                scene_images = [images.SceneImage(sc.idx, p, "stub", 0, 0) for sc, p in zip(script.scenes, paths)]
            else:
                scene_images = images.generate_all(script, sheets, style, images_cfg, gen, comply_cfg.human_queue_dir)

            if g0deps is not None:
                g1 = gate_image.run(script, scene_images, sheets, gate_image.build_deps(g0deps, style, images_cfg, gen))
                if g1.verdict == "error":
                    raise ConfigError(f"G1 ({fmt}) provider error -> fail closed, stopping. See out/screenings/screenings.jsonl")
                if g1.verdict == "human_queue":
                    log.error("G1 (%s): the image did not pass after %d regeneration attempts -> human review queue: %s", fmt, g1.attempts, g1.human_queue_path)
                    return RenderOutcome("human_queue", script, work, {}, gate_status, g1.human_queue_path, time.monotonic() - t0)
                scene_images = g1.images
                gate_status["g1_passed"][fmt] = True
                log.info("G1 (%s) PASS after %d regeneration attempts", fmt, g1.attempts)
            image_paths[fmt] = [im.path for im in scene_images]
    (work / "gate_status.json").write_text(json.dumps(gate_status, ensure_ascii=False), encoding="utf-8")

    # ---- background music: --music > rotating manifest (D-027) > sine stub; one track for every lang/format
    music_path = opts.music
    if music_path is None:
        avoid = load_ruleset(ROOT / "config" / comply_cfg.ruleset_file).variation_checks.same_music_track_max_streak
        track = music.pick_track(
            script.story_id,
            music.recent_tracks_from_work(work.parent, avoid * 2),
            tracks=music.load_manifest(music_cfg.manifest_path, moods=music_cfg.moods),
            moods=music_cfg.moods_for(tale.target_age_tier, tale.music_mood),
            avoid_recent=avoid,
        )
        if track is not None:
            music_path = track.path
            log.info("background music: %s (%s, %s)", track.file, track.mood, track.license)

    # ---- per language: voice + timeline + WhisperX ONCE; per format: subtitles + assemble
    outputs: dict[str, Path] = {}
    workers = acfg.effective_workers()
    if gems is not None:
        rcfg = load_rig()
        if not opts.stage3d:
            # PuppetCache builds 2D puppets from `rigs`; stage3d has no rig sheet (see above) and never
            # reads `puppets`; building it would still cost 2D images (if rigs is not empty) or be meaningless (if rigs is
            # empty), so it is dropped entirely instead of building a cache nobody uses.
            puppets = puppet_render.PuppetCache(rigs, rcfg)  # shared by every lang/format
    for lang in langs:
        wl = work / lang
        wl.mkdir(parents=True, exist_ok=True)
        units = script.sentence_units(lang)
        # Casting: real -> assets/voice/<slug>/cast.json (keeps voices across every episode); stub -> only in work
        cast_path = (wl if opts.stub_voice else ROOT / "assets" / "voice" / script.slug) / "cast.json"
        cast = casting.cast_story(script, lang, voice_cfg, cast_path)
        if cast_path != wl / "cast.json":
            # the assets file is shared by every lang, so the copy in work/<lang>/ contains both vi and en; this is deliberate, for comparison
            shutil.copyfile(cast_path, wl / "cast.json")
        for sp, ch in cast.items():
            log.info("[%s] cast %s -> %s rate %.2f", lang, sp, ch.name, ch.rate)
        if opts.stub_voice:
            clips = stubs.stub_voice(units, voice_cfg, wl / "voice")
        else:
            clips = voice.synthesize_sentences(units, lang, voice_cfg, wl / "voice", cast)
        voice_wav = wl / "voice.wav"
        timeline = voice.concat_voice(clips, voice_cfg.pauses, voice_cfg.sample_rate_hz, voice_wav)
        # align_whisperx only rewrites the cue times in place and does not change the order -> `clips` still pair up with timeline.cues
        timeline = align.align_timeline(timeline, wl, voice_wav=voice_wav, lang=lang, stub=opts.stub_voice)
        timeline.to_json(wl / "timeline.json")
        # gems-cutout: mouth shapes once per lang (shared by formats). A stub voice is a silent WAV -> Rhubarb is
        # meaningless, so stub too; a real voice without Rhubarb (not configured, not on PATH) -> mouth_cues stubs itself
        # and warns; the stub flag is written to each format's gate_status.json so G2 blocks when publishing is on (D-035).
        # A Rhubarb path that IS configured but wrong -> ConfigError fires here (fail loud).
        lipsync_stub = False
        if gems is not None:
            mcues = lipsync.mouth_cues(timeline, clips, acfg, stub=opts.stub_voice, out_json=wl / "mouth_cues.json")
            lipsync_stub = lipsync.lipsync_was_stub(wl / "mouth_cues.json")
        else:
            mcues = []
        by_idx_scene = {s.idx: s for s in script.scenes}

        for fmt in formats:
            style = styles[fmt]
            wf = wl / fmt
            wf.mkdir(parents=True, exist_ok=True)
            ass_path = align.write_subtitles(timeline, style, wf, lang=lang)
            music_wav = music_path or stubs.stub_music(timeline.total_s, voice_cfg.sample_rate_hz, wf / "music.wav")
            out_mp4 = _out_path(opts, script, lang, fmt)
            if opts.stage3d:
                scfg = load_stage()
                binary = stage_render.find_blender(scfg.blender_bin)
                if binary is None:
                    raise ConfigError("stage3d: Blender not found; set blender_bin in config/stage.yaml or BLENDER_BIN in .env")
                prov = stage_render.blender_provenance(binary)
                plans2d = assemble.plan_scenes(timeline, style)
                # Build the plan for EVERY scene first (sequentially): planning errors (a path that cannot be walked in time,
                # a missing archetype; build_scene_plan checks both) fire HERE, before spending minutes calling
                # Blender; the same invariant as specs_by_scene on the 2D path in the branch below.
                scene_plans = [
                    stage_plan.build_scene_plan(
                        k, sc, timeline.scenes[k], plans2d[k].video_len_s, timeline, clips, mcues, script,
                        grounds[fmt][sc.idx], scfg, style, acfg, lang, prov,
                    )
                    for k, sc in enumerate(script.scenes)
                ]
                jobs = []
                stage_dirs = []
                for k, sp in enumerate(scene_plans):
                    sdir = wf / "stage" / f"{sp.scene_idx:02d}"
                    stage_dirs.append(sdir)
                    pp = sdir / "scene_plan.json"
                    sp.to_json(pp)
                    frames = stage_render.render_scene(
                        sp, pp, ROOT / "assets" / "cast" / "base", sdir / "frames", scfg,
                    )
                    # The Blender sequence must cover EXACTLY the number of frames that compose/assemble will demand (plans2d[k], already
                    # padded for the crossfade; see the docstring of build_scene_plan). If it is shorter, the overlay in compose.py
                    # (eof_action=repeat) repeats the last frame right in the transition window: characters freeze
                    # at every xfade with nothing raising an alarm (task-10, "Fix 1"). Check here and name the
                    # scene, instead of just trusting `len()` going straight into SeqInfo.frames where nobody reads it again.
                    # The two frame counts can differ by exactly 1 frame because of rounding: Blender uses
                    # duration_s (rounded to 4 decimals) and then rounds again, while assemble uses the unrounded vlen. A difference of <= 1 frame equals 40 ms
                    # at 25 fps inside a 500 ms transition; invisible, so it is allowed, but an error is raised if it is off by more than 1 frame.
                    if len(frames) < plans2d[k].frames - 1:
                        raise stage_render.BlenderError(
                            f"scene {sp.scene_idx}: Blender built only {len(frames)} frames but "
                            f"{plans2d[k].frames} frames are needed ({plans2d[k].video_len_s:.2f}s padded for the crossfade); "
                            "the characters would freeze at the scene transition"
                        )
                    # The whole scene is ONE layer: Blender (Phase 1) draws one PNG sequence for the whole scene, not one
                    # sequence per character as 2D puppet_render does, so there is no per-layer parallax; use a
                    # single parallax = 1.0. This is deliberate, not an omission: Phase 3 brings the camera fully into
                    # 3D and then parallax is a CONSEQUENCE of real depth (each character at a different Y
                    # on the floor), so rebuilding per-layer parallax in the compose layer now would build
                    # something about to be deleted.
                    # The SeqInfo size is the CANVAS size (frame x canvas_scale), not the frame:
                    # build_scene_plan (Task 7) sets ScenePlan3D.output = canvas because compose.py still does
                    # pan/zoom (Ken Burns) on the canvas after receiving this PNG sequence, exactly like the 2D path.
                    seq = puppet_render.SeqInfo(
                        char="__stage__", pattern=str(sdir / "frames" / "%04d.png"),
                        fps=sp.fps, frames=len(frames), x=0, y=0,
                        w=sp.output[0], h=sp.output[1], parallax=1.0,
                    )
                    jobs.append(compose.build_scene_job(
                        k, script.scenes[k], plans2d[k], {}, gems_bgs[fmt], style, gems, acfg,
                        wf / "scenes", layers_override=[compose.Layer(
                            seq.char, seq.pattern, seq.fps, seq.x, seq.y, seq.parallax)],
                    ))
                scene_videos = compose.compose_all(jobs, workers, wf / "logs")
                log.info("[%s/%s] Blender built + composed %d scenes", lang, fmt, len(scene_videos))
                # The Blender PNG sequences have gone into the scene videos (compose_all just finished reading them via SeqInfo.pattern
                # above): delete them to save disk, ~2500 RGBA frames of 1296x2304 per lang x format, several GB.
                # Honour KEEP_PUPPETS exactly (no separate variable): the 2D path already uses that key for the meaning
                # "keep frames to inspect/reuse the cache"; the 3D path has no cache of its own so it only borrows the
                # meaning "keep to inspect"; no second key for the same idea.
                if os.environ.get("KEEP_PUPPETS") == "1":
                    log.info("[%s/%s] keeping stage/*/frames (KEEP_PUPPETS=1)", lang, fmt)
                else:
                    for sdir in stage_dirs:
                        shutil.rmtree(sdir / "frames", ignore_errors=True)
                    log.info("[%s/%s] deleted stage/*/frames (set KEEP_PUPPETS=1 to keep)", lang, fmt)
                # G1 composited-frame layer (stage3d spec section 3.2): identical to the 2D path below: the middle frame of each
                # scene, once per format (first lang), no regeneration (Blender does not "regenerate the background
                # and score again" as gems_assets does; the only outcome on failure is the human review queue). Without this step
                # `gate_status["g1_frame_passed"]` would never be set True by a real scoring, yet
                # `gate_upload` (G2) reads only g0_passed/g1_passed (already True from the asset/background layer); D-035
                # was safe ONLY because every gems render ran this frame layer; the 3D path would break that invariant
                # if it skipped it (task-10, "Fix 2"): an episode could go live without any rubric having looked at
                # a frame with characters in it.
                if g0deps is not None and lang == langs[0]:
                    frames3d = [
                        images.SceneImage(
                            j.idx, compose.extract_frame(v, j.vlen / 2, wf / "frames" / f"{j.idx:02d}.png"),
                            gems_assets.frame_description(by_idx_scene[j.idx]), 0, 0,
                        )
                        for j, v in zip(jobs, scene_videos)
                    ]
                    gf = gate_image.run(script, frames3d, sheets, gate_image.build_deps(
                        g0deps, style, images_cfg, gen, check_colors=False, regenerate=None,
                        style_brief=gems.vlm_brief(palette), regen_hint=gems.regen_hint, max_attempts=0,
                        prompt_for=gems_assets.frame_description,
                    ))
                    if gf.verdict == "error":
                        raise ConfigError(f"G1 composited frame ({fmt}) provider error -> fail closed, stopping.")
                    if gf.verdict == "human_queue":
                        log.error("G1 composited frame (%s): the frame did not pass -> human review queue: %s", fmt, gf.human_queue_path)
                        return RenderOutcome("human_queue", script, work, outputs, gate_status, gf.human_queue_path, time.monotonic() - t0)
                    gate_status["g1_frame_passed"][fmt] = True
                assemble.assemble(scene_videos, voice_wav, music_wav, ass_path, timeline, style,
                                   out_mp4, wf, scene_videos=True)
                # rig_fps (2D path) is meaningless here (no PuppetCache/rig.yaml fps); only carry
                # ground_fallback over; observe.enforcement reads this field whatever the build path.
                _amend_render_log(wf, {"ground_fallback": ground_fallback.get(fmt, [])})
            elif gems is None:
                assemble.assemble(image_paths[fmt], voice_wav, music_wav, ass_path, timeline, style, out_mp4, wf)
            else:
                # rig -> puppet -> build frames from timeline/mouth_cues/ground -> a PNG sequence per character (parallel by scene),
                # then compose only overlays the sequences onto the background + camera. Sequences are cached by key (rig, meta, rig.yaml, mouths, frame).
                plans = assemble.plan_scenes(timeline, style)
                # CharSpec for EVERY scene first (sequentially): a wrong actions.at / a walk that runs out of time -> ValueError here, before any PNG is drawn
                specs_by_scene = [
                    motion.scene_specs(k, sc, plans[k], timeline.scenes[k], timeline, clips, mcues, script, acfg, style, rcfg)[0]
                    for k, sc in enumerate(script.scenes)
                ]
                tasks = [
                    functools.partial(
                        puppet_render.render_scene, k, sc, plans[k], timeline.scenes[k], timeline, clips, mcues, script, rigs, mouths,
                        grounds[fmt][sc.idx], style, acfg, rcfg, puppets, wf / "puppets" / f"{sc.idx:02d}", specs_by_scene[k],
                        puppet_render.shadow_rgb(palette, rcfg.shadow.color_index),
                    )
                    for k, sc in enumerate(script.scenes)
                ]
                seqs = puppet_render.render_all(tasks, workers)
                log.info("[%s/%s] drew puppets for %d scenes at %d fps", lang, fmt, len(seqs), rcfg.fps)
                jobs = [
                    compose.build_scene_job(k, sc, plans[k], seqs[k], gems_bgs[fmt], style, gems, acfg, wf / "scenes")
                    for k, sc in enumerate(script.scenes)
                ]
                scene_videos = compose.compose_all(jobs, workers, wf / "logs")
                log.info("[%s/%s] composed %d scenes (workers=%d)", lang, fmt, len(scene_videos), workers)
                # the PNG sequences have gone into the scene videos: delete them to save disk (hundreds of MB per lang/format); KEEP_PUPPETS=1 keeps them
                # to inspect frames / reuse the cache on the next render.
                if os.environ.get("KEEP_PUPPETS") == "1":
                    log.info("[%s/%s] keeping puppets/ (KEEP_PUPPETS=1)", lang, fmt)
                else:
                    shutil.rmtree(wf / "puppets", ignore_errors=True)
                    log.info("[%s/%s] deleted puppets/ (set KEEP_PUPPETS=1 to keep)", lang, fmt)
                # G1 composited-frame layer: the middle frame of each scene, once per format (first lang), no regeneration.
                # The rubric compares the frame with the background description + the characters present (frame_description), not an empty background (I2).
                if g0deps is not None and lang == langs[0]:
                    frames = [
                        images.SceneImage(
                            j.idx, compose.extract_frame(v, j.vlen / 2, wf / "frames" / f"{j.idx:02d}.png"),
                            gems_assets.frame_description(by_idx_scene[j.idx]), 0, 0,
                        )
                        for j, v in zip(jobs, scene_videos)
                    ]
                    gf = gate_image.run(script, frames, sheets, gate_image.build_deps(
                        g0deps, style, images_cfg, gen, check_colors=False, regenerate=None,
                        style_brief=gems.vlm_brief(palette), regen_hint=gems.regen_hint, max_attempts=0,
                        prompt_for=gems_assets.frame_description,
                    ))
                    if gf.verdict == "error":
                        raise ConfigError(f"G1 composited frame ({fmt}) provider error -> fail closed, stopping.")
                    if gf.verdict == "human_queue":
                        log.error("G1 composited frame (%s): the frame did not pass -> human review queue: %s", fmt, gf.human_queue_path)
                        return RenderOutcome("human_queue", script, work, outputs, gate_status, gf.human_queue_path, time.monotonic() - t0)
                    gate_status["g1_frame_passed"][fmt] = True
                assemble.assemble(scene_videos, voice_wav, music_wav, ass_path, timeline, style, out_mp4, wf, scene_videos=True)
                _amend_render_log(wf, {"ground_fallback": ground_fallback.get(fmt, []), "rig_fps": rcfg.fps})
            # lipsync_stub: fake mouth shapes (stub voice or missing Rhubarb); G2 must refuse when publishing is on (D-035)
            (wf / "gate_status.json").write_text(json.dumps({
                "g0_passed": gate_status["g0_passed"], "g1_passed": gate_status["g1_passed"][fmt],
                "g1_frame_passed": gate_status["g1_frame_passed"][fmt],
                "skip_gates": opts.skip_gates, "skip_g0": opts.skip_g0, "format": fmt, "lipsync_stub": lipsync_stub,
            }), encoding="utf-8")
            outputs[f"{lang}/{fmt}"] = out_mp4
            log.info("[%s/%s] done -> %s", lang, fmt, out_mp4)

    # write again so g1_frame_passed is included (the composited-frame layer is scored after the first write, inside the lang/format loop)
    (work / "gate_status.json").write_text(json.dumps(gate_status, ensure_ascii=False), encoding="utf-8")
    return RenderOutcome("done", script, work, outputs, gate_status, None, time.monotonic() - t0)

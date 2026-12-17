"""G1 asset layer for gems-cutout (spec section 6) — local checks, no model, deterministic.

Runs BEFORE the frame layer (gate_image VLM). Backgrounds: must have texture; rig (one per character): alpha 15-70 %, not
touching the edge, <= N colours, every keypoint anchored by vision lies inside the alpha, the two bones in `gap_pairs` have a gap
(limb not stuck to the torso); mouth: all 6 cells have strokes. A rig that fails ONLY on anchoring (`ANCHOR_REASONS`) -> ask vision
again on the old image (`reanchor_rig`, once per rig per run) instead of paying for a new image, D-039.
On failure -> regenerate exactly that asset with a note giving the reason, at most
`asset_check.max_attempts` times, then the human queue (D-020). Every attempt writes screenings gate=G1
lang="asset" with ruleset_version + model_version (algorithm name + thresholds). If regeneration hits a
ProviderError -> write one record with verdict "error" and re-raise (fail closed, with a trace).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from storyforge.animate import asset_check
from storyforge.comply.llm import LLM
from storyforge.comply.models import LangScreening, ProviderError, Reason, Verdict
from storyforge.comply.ruleset import Ruleset
from storyforge.comply.screenings import ScreeningLog
from storyforge.core.config import (
    CONFIG_DIR,
    ComplyConfig,
    GemsStyleCfg,
    ImagesConfig,
    PaletteDef,
    StyleConfig,
    TaleConfig,
    load_rig,
)
from storyforge.ingest.script_parser import Script
from storyforge.produce import gems_assets
from storyforge.produce.chars import CharSheet
from storyforge.produce.gems_assets import Background, MouthSet, RigAsset
from storyforge.produce.imagegen import ImageGen
from storyforge.produce.images import queue_for_human

log = logging.getLogger(__name__)

GATE = "G1"
LANG = "asset"


@dataclass
class AssetGateDeps:
    log: ScreeningLog
    rs: Ruleset
    cfg: ComplyConfig
    gems: GemsStyleCfg
    palette: PaletteDef
    images_cfg: ImagesConfig
    gen: ImageGen
    vision: LLM
    style: StyleConfig  # already for_format — backgrounds per format
    scenes_root: Path
    chars_root: Path


@dataclass
class AssetGateOutcome:
    verdict: Verdict
    backgrounds: list[Background]
    rigs: dict[str, RigAsset]
    mouths: dict[str, MouthSet]
    attempts: int
    history: list[LangScreening] = field(default_factory=list)
    human_queue_path: Path | None = None

    @property
    def passed(self) -> bool:
        return self.verdict == "pass"


def _version(gems: GemsStyleCfg) -> dict[str, str]:
    a = gems.asset_check
    return {
        "asset_check": f"local_std{a.bg_min_local_std:g}/b{a.bg_block_px}-alpha{a.pose_alpha_min:g}-{a.pose_alpha_max:g}"
        f"-edge{a.pose_edge_margin_px}-colors{a.pose_max_colors}/q{a.pose_quantize_colors}/m{a.pose_merge_distance:g}"
        f"-mouth{a.mouth_min_ink_fraction:g}-{a.mouth_max_ink_fraction:g}-kp{a.kp_tol_px}-gap{a.limb_gap_min_frac:g}"
        f"-touch{a.limb_touch_max_frac:g}",
        "keying": f"hsv{gems.keying.hue_center_deg:g}±{gems.keying.hue_tol_deg:g}",
        # rig.yaml decides the keypoint set + gap_pairs that check_rig scores -> version + file sha1 (rule 7)
        "rig": f"v{load_rig().version}-{hashlib.sha1((CONFIG_DIR / 'rig.yaml').read_bytes()).hexdigest()[:8]}",
        # how anchoring is requested decides the keypoints that check_rig scores -> reproducible record (rule 7)
        "anchor_version": f"v{gems_assets.ANCHOR_VERSION}",
        # D-041: the wording of mouth_suffix decides what gets drawn (once it asked outright for "teeth" -> the wolf
        # came out with sharp fangs, and the G1 frame layer blocked fangs_drool) — editing the wording must change model_version so
        # old records are not mixed up with new ones (rule 7). Not hashed PER character (unlike `prompt_sha1` in the
        # mouth manifest, which also depends on `look`) because _version() is shared by one run that scores several
        # characters; we hash the shared configuration text instead.
        "mouth_suffix": hashlib.sha1(gems.mouth_suffix.encode()).hexdigest()[:8],
    }


# Reasons that belong to ANCHORING (vision placed points wrongly on a picture that may still be fine) — asking vision
# again is cheaper than a new image. Every other reason (alpha coverage, edge contact, colour count, limb gap) is a PICTURE
# defect: the image must be regenerated.
ANCHOR_REASONS = ("outside alpha", "missing keypoint")


def _anchor_only(details: list[str]) -> bool:
    return bool(details) and all(any(h in d for h in ANCHOR_REASONS) for d in details)


def screen_assets(
    bgs: list[Background], rigs: dict[str, RigAsset], mouths: dict[str, MouthSet],
    gems: GemsStyleCfg, rs: Ruleset, attempt: int,
) -> LangScreening:
    a = gems.asset_check
    bodies = load_rig().bodies
    reasons: list[Reason] = []
    for bg in bgs:
        for why in asset_check.check_background(bg.path, a):
            reasons.append(Reason("asset_bg", bg.idx, "asset_check", why))
    for char, r in rigs.items():
        for why in asset_check.check_rig(r.raw_path, r.path, r.keypoints, bodies[r.body], a):
            reasons.append(Reason("asset_rig", 0, f"{char}/rig", why))
    for char, m in mouths.items():
        cells = [Image.open(m.cells[k]) for k in asset_check.MOUTH_KEYS]
        for why in asset_check.check_mouth_cells(cells, a):
            reasons.append(Reason("asset_mouth", 0, f"{char}/mouth", why))
    verdict: Verdict = "blocked" if reasons else "pass"
    return LangScreening(LANG, attempt, verdict, reasons, {}, [], None, _version(gems), rs.ruleset_version)


def _texts(bgs, rigs, mouths) -> list[tuple[int | str, str]]:
    # One key per asset ("char/rig", "char/mouth") so they do not overwrite each other in
    # text_snapshot — previously every pose/mouth shared key 0, so only one survived.
    out = [(bg.idx, str(bg.path)) for bg in bgs]
    out += [(f"{char}/rig", str(r.path)) for char, r in rigs.items()]
    out += [(f"{char}/mouth", str(m.raw_path)) for char, m in mouths.items()]
    return out


def run(
    script: Script, tale: TaleConfig, sheets: dict[str, CharSheet],
    bgs: list[Background], rigs: dict[str, RigAsset], mouths: dict[str, MouthSet],
    deps: AssetGateDeps,
) -> AssetGateOutcome:
    max_attempts = deps.gems.asset_check.max_attempts
    history: list[LangScreening] = []
    attempt = 0
    cur_bg = {b.idx: b for b in bgs}
    cur_rigs = dict(rigs)
    cur_mouths = dict(mouths)
    by_idx = {s.idx: s for s in script.scenes}
    # Rigs already re-anchored once in this run: if the anchors are off again, the image is what has to change;
    # do not keep asking vision about the same broken picture.
    reanchored: set[str] = set()

    while True:
        try:
            s = screen_assets(list(cur_bg.values()), cur_rigs, cur_mouths, deps.gems, deps.rs, attempt)
            history.append(s)
            deps.log.write_screening(script.story_id, GATE, s, _texts(list(cur_bg.values()), cur_rigs, cur_mouths))
            if s.verdict == "pass":
                return AssetGateOutcome("pass", [cur_bg[i] for i in sorted(cur_bg)], cur_rigs, cur_mouths, attempt, history)

            failed_scenes = sorted({r.scene_idx for r in s.reasons if r.code == "asset_bg"})
            failed_assets = sorted({r.rule for r in s.reasons if r.code in ("asset_rig", "asset_mouth")})
            if attempt >= max_attempts:
                path = queue_for_human(
                    script, failed_scenes, deps.cfg.human_queue_dir, reason="gate_assets",
                    prompts={i: by_idx[i].background or "" for i in failed_scenes}, assets=failed_assets,
                )
                log.warning("G1 assets: %d regeneration attempts failed -> human queue: %s", attempt, path)
                return AssetGateOutcome("human_queue", list(cur_bg.values()), cur_rigs, cur_mouths, attempt, history, path)

            def note_for(pred, screening=s) -> str:
                return "the previous version was rejected because " + "; ".join(r.detail for r in screening.reasons if pred(r))

            for idx in failed_scenes:
                new = gems_assets.generate_background(
                    by_idx[idx], script.story_id, deps.gems, deps.palette, deps.style, deps.images_cfg, deps.gen,
                    deps.scenes_root, force=True, note=note_for(lambda r, i=idx: r.code == "asset_bg" and r.scene_idx == i),
                )
                if new is None:
                    path = queue_for_human(script, [idx], deps.cfg.human_queue_dir, reason="safety_ladder_exhausted", prompts={idx: by_idx[idx].background or ""})
                    return AssetGateOutcome("human_queue", list(cur_bg.values()), cur_rigs, cur_mouths, attempt, history, path)
                cur_bg[idx] = new
            for rule in failed_assets:
                char, what = rule.split("/", 1)
                look = gems_assets.character_look(script, tale, char)
                refs = sheets[char].refs if char in sheets else ()
                note = note_for(lambda r, ru=rule: r.rule == ru)
                if what == "mouth":
                    m = gems_assets.generate_mouths(char, look, refs, script.slug, deps.gems, deps.palette, deps.images_cfg, deps.gen, deps.chars_root, force=True, note=note)
                    if m is None:
                        path = queue_for_human(script, [], deps.cfg.human_queue_dir, reason="safety_ladder_exhausted", prompts={}, assets=[rule])
                        return AssetGateOutcome("human_queue", list(cur_bg.values()), cur_rigs, cur_mouths, attempt, history, path)
                    cur_mouths[char] = m
                else:  # "rig": re-anchor if only the anchors are off, otherwise regenerate the image — both go through the full check_rig again next round
                    body = cur_rigs[char].body
                    details = [x.detail for x in s.reasons if x.rule == rule]
                    r = None
                    if _anchor_only(details) and char not in reanchored:
                        r = gems_assets.reanchor_rig(char, body, script.slug, deps.vision, deps.chars_root)
                        if r is not None:
                            reanchored.add(char)
                            log.info("rig %s: only the anchors are off -> re-anchor the old image, no new image", char)
                    if r is None:
                        log.info("rig %s: regenerating the image (%s)", char, "re-anchoring is still off" if _anchor_only(details) else "picture defect")
                        r = gems_assets.generate_rig(char, body, look, refs, script.slug, deps.gems, deps.palette, deps.images_cfg, deps.gen, deps.vision, deps.chars_root, force=True, note=note)
                    if r is None:
                        path = queue_for_human(script, [], deps.cfg.human_queue_dir, reason="safety_ladder_exhausted", prompts={}, assets=[rule])
                        return AssetGateOutcome("human_queue", list(cur_bg.values()), cur_rigs, cur_mouths, attempt, history, path)
                    cur_rigs[char] = r
            attempt += 1
        except ProviderError as e:
            # Fail closed with a trace (rules 1 + 7): regeneration calls Gemini/vision and fails -> one record with verdict
            # "error", then re-raise; the pipeline stops, with no path for an unchecked asset to slip through.
            log.error("G1 assets attempt %d: provider error -> fail closed: %s", attempt, e)
            err = LangScreening(
                LANG, attempt, "error", [Reason("error", 0, "provider_error", str(e)[:300])],
                {}, [], None, _version(deps.gems), deps.rs.ruleset_version,
            )
            history.append(err)
            deps.log.write_screening(script.story_id, GATE, err, _texts(list(cur_bg.values()), cur_rigs, cur_mouths))
            raise

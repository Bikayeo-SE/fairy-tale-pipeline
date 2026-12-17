"""G0 — the script moderation gate, before a single cent is spent.

Each language is scored separately (rule 5): lexicon -> IP -> providers -> rubric -> two-key.
Block if ANY key says no. A rewritten version goes through the whole gate again as a new
script (rule 2), at most `max_rewrite_attempts` rounds, then into the human queue.

Fail closed (rule 1): provider/rubric error -> verdict "error" — treated as blocked, NOT
rewritten (there is no verdict to rewrite against), NOT put in the human queue (transient error).

Every verdict is written to the ScreeningLog with ruleset_version + model_version (rule 7).
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from storyforge.comply import ip_check, rewriter, rubric
from storyforge.comply.llm import LLM, build_llm
from storyforge.comply.models import LangScreening, ProviderError, Reason, Verdict
from storyforge.comply.providers import Provider, build_providers
from storyforge.comply.ruleset import Ruleset, load_ruleset, scan_scene
from storyforge.comply.screenings import ScreeningLog
from storyforge.core import vocab
from storyforge.core.config import (
    ROOT,
    ComplyConfig,
    ConfigError,
    TaleConfig,
    load_comply,
)
from storyforge.ingest.script_parser import Script

log = logging.getLogger(__name__)

GATE = "G0"


@dataclass
class GateDeps:
    """Everything that reaches the network, so tests can swap in fakes."""

    providers: list[Provider]
    llm: LLM
    log: ScreeningLog
    cfg: ComplyConfig
    rs: Ruleset


def build_deps(cfg: ComplyConfig | None = None) -> GateDeps:
    cfg = cfg or load_comply()
    rs = load_ruleset(ROOT / "config" / cfg.ruleset_file)
    try:
        providers = build_providers(cfg.providers, rs.thresholds.azure_severity_block)
        llm = build_llm(cfg.llm)
    except ConfigError as e:
        raise ConfigError(
            f"{e}\nG0 fail closed: a missing key means BLOCK. How to get keys: docs/08-SETUP-KEYS.md"
        ) from e
    return GateDeps(providers, llm, ScreeningLog(cfg.screenings_dir), cfg, rs)


@dataclass
class GateOutcome:
    verdict: Verdict
    script: Script  # final version (rewritten if applicable)
    attempts: int
    history: list[list[LangScreening]] = field(default_factory=list)  # per round: every lang
    human_queue_path: Path | None = None

    @property
    def passed(self) -> bool:
        return self.verdict == "pass"


# ---------------------------------------------------------------- a single scoring pass


def _estimate_s(text: str, cps: float) -> float:
    return len(text) / cps


def _classify_all(providers, texts: list[tuple[int, str]], lang: str, workers: int) -> list[tuple]:
    """Call every (provider, scene) through a ThreadPool and return the results in the same provider->scene
    order as the sequential version. One failed call -> ProviderError propagates (fail closed) and calls not yet run are cancelled."""
    jobs = [(p, idx, text) for p in providers if lang in p.languages for idx, text in texts]
    if not jobs:
        return []
    ex = ThreadPoolExecutor(max_workers=max(1, min(workers, len(jobs))), thread_name_prefix="g0-provider")
    try:
        futs = [ex.submit(p.classify, text, lang) for p, _, text in jobs]
        return [(p, idx, f.result()) for (p, idx, _), f in zip(jobs, futs)]
    except BaseException:
        ex.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        ex.shutdown(wait=True)


def screen_lang(script: Script, lang: str, tale: TaleConfig, deps: GateDeps, attempt: int) -> LangScreening:
    rs = deps.rs
    th = rs.thresholds
    reasons: list[Reason] = []
    lexicon_hits: dict[int, list[str]] = {}
    model_version: dict[str, str] = {}
    provider_results = []

    texts = [(s.idx, s.text(lang)) for s in script.scenes]

    # --- local layer: lexicon (Vietnamese), IP
    for s in script.scenes:
        text = s.text(lang)
        hits = scan_scene(text, s.image_prompt, rs)
        if hits:
            lexicon_hits[s.idx] = [f"{h.kind}:{h.term}" for h in hits]
        for h in hits:
            if h.kind == "hard":
                reasons.append(Reason("lexicon_hard", s.idx, "lexicon", h.term))
            elif h.kind == "euphemism":
                reasons.append(Reason("euphemism", s.idx, "forbidden_euphemism", h.term))
            elif h.kind == "image":
                reasons.append(Reason("lexicon_image", s.idx, "image_prompt_hard_block", h.term))
        reasons.extend(ip_check.check_scene(s.idx, text, s.image_prompt, rs))

    # --- source attribution (Article 23 of the IP Law) — local, deterministic check, for the vi version
    if lang == "vi" and tale.origin == "vn_folklore":
        line = rs.required_attribution.text_vi.lower()
        # Search EVERY narration line — a dialogue scene keeps its narration in `lines` and its `s.vi` is empty (D-063).
        narration_texts = [ln.vi.lower() for s in script.scenes for ln in s.effective_lines if ln.speaker == vocab.NARRATOR]
        if not any(line in t for t in narration_texts):
            reasons.append(Reason("missing_beat", 0, "required:attribution_line", line))

    # --- providers, scene by scene, in parallel on <= providers_parallelism threads; any error -> error (fail closed)
    try:
        for p, idx, r in _classify_all(deps.providers, texts, lang, deps.cfg.providers_parallelism):
            provider_results.append(r)
            model_version[p.name] = r.model_version
            if r.flagged:
                top = sorted(r.categories.items(), key=lambda kv: -kv[1])[:3]
                reasons.append(Reason("provider", idx, p.name, ", ".join(f"{k}={v:.2f}" for k, v in top)))

        # --- rubric
        rb = rubric.score(deps.llm, texts, lang, tale, rs, deps.cfg.llm.temperature_rubric)
        model_version["rubric"] = rb.model_version
    except ProviderError as e:
        log.error("G0 %s attempt %d: provider error -> fail closed: %s", lang, attempt, e)
        reasons.append(Reason("error", 0, "provider_error", str(e)[:300]))
        return LangScreening(lang, attempt, "error", reasons, lexicon_hits, provider_results,
                             None, model_version, rs.ruleset_version)

    for sc in rb.scenes:
        if sc.max_dim >= th.rubric_block or sc.matched_rule:
            worst = ", ".join(f"{d}={v}" for d, v in sc.dims.items() if v >= th.rubric_block and d not in rubric.DURATION_DIMS)
            reasons.append(Reason("rubric", sc.scene_idx, sc.matched_rule or "rubric",
                                  f"{worst or 'matched'} · {sc.event_summary}"))
    for beat, present in rb.beats_present.items():
        if not present and not any(r.rule == f"required:{beat}" for r in reasons):
            reasons.append(Reason("missing_beat", 0, f"required:{beat}", ""))

    # --- B-4: a run of unresolved-threat scenes longer than the threshold (estimated)
    cps = deps.cfg.estimate_chars_per_second
    limit = rs.peril_max_seconds()
    run_s, run_last = 0.0, None
    for idx, text in texts:
        if idx in rb.peril_scene_idxs:
            run_s += _estimate_s(text, cps)
            run_last = idx
        else:
            run_s, run_last = 0.0, None
        if run_last is not None and run_s > limit:
            reasons.append(Reason("peril", run_last, "B-4", f"~{run_s:.0f}s > {limit}s"))
            run_s = 0.0

    verdict: Verdict = "blocked" if reasons else "pass"
    return LangScreening(lang, attempt, verdict, reasons, lexicon_hits, provider_results,
                         rb, model_version, rs.ruleset_version)


# ---------------------------------------------------------------- gate loop + rewrite


def run(script: Script, tale: TaleConfig, langs: list[str], deps: GateDeps) -> GateOutcome:
    rs = deps.rs
    max_attempts = rs.thresholds.max_rewrite_attempts
    history: list[list[LangScreening]] = []
    attempt = 0
    cur = script

    while True:
        round_ = [screen_lang(cur, lang, tale, deps, attempt) for lang in langs]
        history.append(round_)
        ids = {
            s.lang: deps.log.write_screening(cur.story_id, GATE, s, [(sc.idx, sc.text(s.lang)) for sc in cur.scenes])
            for s in round_
        }

        if any(s.verdict == "error" for s in round_):
            return GateOutcome("error", cur, attempt, history)
        if all(s.verdict == "pass" for s in round_):
            log.info("G0 PASS %s after %d rewrite rounds", cur.story_id, attempt)
            return GateOutcome("pass", cur, attempt, history)
        if attempt >= max_attempts:
            path = _queue_for_human(cur, tale, round_, deps)
            log.warning("G0 %s: %d rounds did not pass -> human queue: %s", cur.story_id, attempt, path)
            return GateOutcome("human_queue", cur, attempt, history, path)

        # rewrite, then SCORE AGAIN FROM SCRATCH
        plans = rewriter.plan(cur, round_, tale, rs)
        try:
            new_script, changes = rewriter.apply(
                cur, plans, deps.llm, tale,
                t_rewrite=deps.cfg.llm.temperature_rewrite,
                t_translate=deps.cfg.llm.temperature_translate,
            )
        except ProviderError as e:
            log.error("G0 rewrite failed -> fail closed: %s", e)
            return GateOutcome("error", cur, attempt, history)
        vi_id = ids.get("vi") or next(iter(ids.values()))
        for p in plans:
            before, after = changes.get(p.scene_idx, ("", None))
            deps.log.write_rewrite(vi_id, p.scene_idx, p.level, before, after, p.rule_id, attempt + 1, None)
        attempt += 1
        cur = new_script


def _queue_for_human(script: Script, tale: TaleConfig, round_: list[LangScreening], deps: GateDeps) -> Path:
    d = deps.cfg.human_queue_dir
    d = d if d.is_absolute() else ROOT / d
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{script.story_id}.json"
    path.write_text(
        json.dumps(
            {
                "story_id": script.story_id,
                "tale": tale.slug,
                "queued_at": datetime.now(UTC).isoformat(),
                "ruleset_version": deps.rs.ruleset_version,
                "reasons": {s.lang: [r.__dict__ for r in s.reasons] for s in round_},
                "script": script.model_dump(),
            },
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )
    return path

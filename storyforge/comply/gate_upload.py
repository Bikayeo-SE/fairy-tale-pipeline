"""G2 — before publishing (docs/03-COMPLIANCE.md). A soft block that still fails closed.

Three checks; block if any one of them fails:
1. The build must already have passed G0 and G1 (`gate_status.json`). A `--skip-gates` build must NEVER
   be published — this is the last latch that guarantees it.
2. The subtitles must equal the approved text: re-read the `.ass`, join the cues, and compare with the
   `script.gated.json` of the same language. A local assertion — NEVER transcribe the audio.
3. Sample 4 frames -> OpenAI image moderation (catches compositing errors: stray frames, broken text).

Every verdict is written to screenings.jsonl with gate=G2.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from storyforge.comply.models import (
    LangScreening,
    ProviderError,
    ProviderResult,
    Reason,
    Verdict,
)
from storyforge.comply.providers import ImageModerator
from storyforge.comply.ruleset import Ruleset
from storyforge.comply.screenings import ScreeningLog
from storyforge.core import vocab
from storyforge.core.media import probe_video, run_ffmpeg
from storyforge.ingest.script_parser import Script
from storyforge.produce.align import DIALOGUE_PREFIX

log = logging.getLogger(__name__)

GATE = "G2"
SAMPLE_FRACTIONS = (0.2, 0.4, 0.6, 0.8)


@dataclass
class UploadCandidate:
    story_id: str
    lang: str
    mp4: Path
    work_dir: Path  # out/work/<story_id>
    script: Script  # the version that passed G0 (script.gated.json)
    format: str = "vertical"  # which format this build is for (out/work/<story_id>/<lang>/<format>/)

    @property
    def format_dir(self) -> Path:
        return self.work_dir / self.lang / self.format

    @property
    def ass_path(self) -> Path:
        return self.format_dir / f"subs-{self.lang}.ass"

    @property
    def gate_status_path(self) -> Path:
        # gate_status of this exact (lang, format) build: g1_passed belongs to that format's image set
        return self.format_dir / "gate_status.json"


@dataclass
class UploadGateDeps:
    moderator: ImageModerator | None
    log: ScreeningLog
    rs: Ruleset


@dataclass
class UploadGateOutcome:
    verdict: Verdict
    screening: LangScreening
    frames: list[Path] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.verdict == "pass"


# ---------------------------------------------------------------- check 2: subtitles == approved text


_ASS_TAG = re.compile(r"\{[^}]*\}")


def ass_text(ass_path: Path) -> str:
    """Join the text of every Dialogue line in time order, dropping tags and line breaks."""
    cues: list[tuple[str, str]] = []
    for ln in ass_path.read_text(encoding="utf-8-sig").splitlines():
        if not ln.startswith("Dialogue:"):
            continue
        parts = ln.split(",", 9)
        if len(parts) < 10:
            continue
        cues.append((parts[1].strip(), parts[9]))
    cues.sort(key=lambda c: c[0])
    text = " ".join(_ASS_TAG.sub("", t).replace("\\N", " ").replace("\\n", " ") for _, t in cues)
    return _norm(text)


def _norm(text: str) -> str:
    text = text.replace("(", "{").replace(")", "}")  # write_ass replaces {} with () — reverse that to compare
    return " ".join(text.split()).strip()


def approved_text(script: Script, lang: str) -> str:
    """The approved text, built from EXACTLY the units that generate subtitles (sentence_units -> cue), not from `Scene.text()`:
    text() adds a `[speaker]` label for G0, while the .ass writes dialogue with the prefix `– ` (align.split_cues)."""
    return _norm(" ".join(
        (DIALOGUE_PREFIX if u.speaker != vocab.NARRATOR else "") + u.text.replace("(", "{").replace(")", "}")
        for units in script.sentence_units(lang)
        for u in units
    ))


def subtitles_match(script: Script, lang: str, ass_path: Path) -> tuple[bool, str]:
    got, want = ass_text(ass_path), approved_text(script, lang)
    if got == want:
        return True, ""
    # point at the first mismatch
    i = next((k for k, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
    return False, f"mismatch at character {i}: ass=…{got[max(0, i - 30):i + 30]!r} / approved=…{want[max(0, i - 30):i + 30]!r}"


# ---------------------------------------------------------------- check 3: sampled frames


def sample_frames(mp4: Path, out_dir: Path, fractions=SAMPLE_FRACTIONS) -> list[Path]:
    dur = probe_video(mp4)["duration"]
    out: list[Path] = []
    for k, f in enumerate(fractions):
        p = out_dir / f"frame-{k}.png"
        run_ffmpeg(["-ss", f"{dur * f:.3f}", "-i", str(mp4), "-frames:v", "1", str(p)])
        out.append(p)
    return out


# ---------------------------------------------------------------- orchestration


def run(c: UploadCandidate, deps: UploadGateDeps) -> UploadGateOutcome:
    reasons: list[Reason] = []
    provider_results: list[ProviderResult] = []
    model_version: dict[str, str] = {}
    frames: list[Path] = []

    # 1. passed G0/G1?
    try:
        st = json.loads(c.gate_status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        st = {}
    if not (st.get("g0_passed") and st.get("g1_passed")):
        reasons.append(Reason("gate_status", 0, "not_gated", f"gate_status={st or 'missing'} — a build that has not passed G0/G1 must not be published"))

    # 2. subtitles == approved text
    if not c.ass_path.exists():
        reasons.append(Reason("subtitles", 0, "missing_ass", str(c.ass_path)))
    else:
        ok, why = subtitles_match(c.script, c.lang, c.ass_path)
        if not ok:
            reasons.append(Reason("subtitles", 0, "subtitle_mismatch", why))

    # 3. sampled frames -> moderation (fail closed)
    if not c.mp4.exists():
        reasons.append(Reason("render", 0, "missing_mp4", str(c.mp4)))
    elif deps.moderator is not None:
        try:
            tmp = Path(tempfile.mkdtemp(prefix="g2-"))
            frames = sample_frames(c.mp4, tmp)
            for k, fr in enumerate(frames):
                r = deps.moderator.classify_image(fr)
                provider_results.append(r)
                model_version[deps.moderator.name] = r.model_version
                if r.flagged:
                    top = sorted(r.categories.items(), key=lambda kv: -kv[1])[:3]
                    reasons.append(Reason("provider", k + 1, deps.moderator.name, ", ".join(f"{a}={b:.2f}" for a, b in top)))
        except ProviderError as e:
            log.error("G2 provider error -> fail closed: %s", e)
            reasons.append(Reason("error", 0, "provider_error", str(e)[:300]))
            s = LangScreening(c.lang, 0, "error", reasons, {}, provider_results, None, model_version, deps.rs.ruleset_version)
            deps.log.write_screening(c.story_id, GATE, s, [(0, str(c.mp4))])
            return UploadGateOutcome("error", s, frames)

    verdict: Verdict = "blocked" if reasons else "pass"
    s = LangScreening(c.lang, 0, verdict, reasons, {}, provider_results, None, model_version, deps.rs.ruleset_version)
    deps.log.write_screening(c.story_id, GATE, s, [(0, str(c.mp4))])
    return UploadGateOutcome(verdict, s, frames)

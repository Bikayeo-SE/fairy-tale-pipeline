"""The content ruleset: loads `config/rules/ruleset-v1.yaml` and provides the keyword filter.

This is the cheapest layer and runs before any API. It only finds WORDS; scoring the EVENT
belongs to the rubric (rule 3). A banned word is not a final verdict by itself — it is one of the
keys of the two-key scheme and an input for the rewriter when it picks level R1/R2.

Rule 6: this file only READS the ruleset. Nothing here writes to config/rules/.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import ConfigDict, Field

from storyforge.core.config import CONFIG_DIR, StrictModel, _parse, _read_yaml


class Thresholds(StrictModel):
    azure_severity_block: int = Field(ge=0, le=7)
    rubric_block: int = Field(ge=1, le=3)
    max_rewrite_attempts: int = Field(ge=1)
    fail_closed: bool
    two_key: bool


class TierARule(StrictModel):
    id: str
    key: str
    note: str | None = None


class TierBRule(StrictModel):
    id: str
    key: str
    rule: str | None = None
    max_seconds: int | None = None
    note: str | None = None


class Lexicon(StrictModel):
    narration_hard_block: list[str]
    narration_soft_rewrite: list[str]
    image_prompt_hard_block: list[str]
    audio_block: list[str]


class Substitution(StrictModel):
    from_: list[str] = Field(alias="from")
    to: list[str] | None
    level: Literal["R1", "R2", "R3"]
    valid_when: str | None = None
    requires_beat: str | None = None
    note: str | None = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class IPDenylist(StrictModel):
    studios: list[str]
    characters: list[str]
    titles: list[str]
    visual_combinations: list[list[str]]
    allowed_note: str | None = None


class RequiredAttribution(StrictModel):
    when: str
    text_vi: str
    placement: list[str]
    note: str | None = None


class VariationChecks(StrictModel):
    same_spot_color_max_streak: int
    duration_stddev_min_seconds: int
    beat_template_overlap_max: float
    same_music_track_max_streak: int


class TargetCeiling(StrictModel):
    tiktok: list[str]
    youtube_kids_tier: str


class Ruleset(StrictModel):
    version: int
    effective_from: object  # yaml parses it as a date
    approved_by: str | None
    target_ceiling: TargetCeiling
    default_age_tier: Literal["preschool", "younger", "older"]
    thresholds: Thresholds
    rubric_dimensions: list[str] = Field(min_length=1)
    tier_a_block: list[TierARule]
    tier_b_rewrite: list[TierBRule]
    lexicon: Lexicon
    required_beats: list[str]
    forbidden_euphemisms: list[str]
    substitutions: list[Substitution]
    ip_denylist: IPDenylist
    required_attribution: RequiredAttribution
    variation_checks: VariationChecks

    @property
    def ruleset_version(self) -> str:
        return f"v{self.version}"

    def tier_a(self, key: str) -> TierARule | None:
        return next((r for r in self.tier_a_block if r.key == key), None)

    def tier_b(self, key: str) -> TierBRule | None:
        return next((r for r in self.tier_b_rewrite if r.key == key), None)

    def peril_max_seconds(self) -> int:
        b4 = self.tier_b("peril_duration")
        return b4.max_seconds if b4 and b4.max_seconds else 30


@lru_cache
def load_ruleset(path: Path = CONFIG_DIR / "rules" / "ruleset-v1.yaml") -> Ruleset:
    return _parse(Ruleset, _read_yaml(path), path)


# ---------------------------------------------------------------- lexicon


@dataclass(frozen=True)
class LexiconHit:
    term: str
    kind: Literal["hard", "soft", "image", "euphemism"]
    field: Literal["narration", "image_prompt"]
    span: tuple[int, int]


def _term_regex(term: str) -> re.Pattern:
    """Match a phrase on syllable boundaries: 'lò' does not match 'lòng', and 'đâm' does not match 'đâm' inside a longer compound."""
    parts = [re.escape(p) for p in term.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)", re.IGNORECASE | re.UNICODE)


@lru_cache(maxsize=512)
def _compiled(term: str) -> re.Pattern:
    return _term_regex(term)


def find_terms(text: str, terms: list[str]) -> list[tuple[str, tuple[int, int]]]:
    out = []
    for t in terms:
        for m in _compiled(t).finditer(text):
            out.append((t, (m.start(), m.end())))
    return sorted(out, key=lambda x: x[1])


def scan_scene(narration: str, image_prompt: str, rs: Ruleset) -> list[LexiconHit]:
    lx = rs.lexicon
    hits: list[LexiconHit] = []
    for t, sp in find_terms(narration, lx.narration_hard_block):
        hits.append(LexiconHit(t, "hard", "narration", sp))
    for t, sp in find_terms(narration, lx.narration_soft_rewrite):
        hits.append(LexiconHit(t, "soft", "narration", sp))
    for t, sp in find_terms(narration, rs.forbidden_euphemisms):
        hits.append(LexiconHit(t, "euphemism", "narration", sp))
    for t, sp in find_terms(image_prompt, lx.image_prompt_hard_block):
        hits.append(LexiconHit(t, "image", "image_prompt", sp))
    return hits


def substitution_for(term: str, rs: Ruleset) -> Substitution | None:
    for s in rs.substitutions:
        if any(f.lower() == term.lower() for f in s.from_):
            return s
    return None

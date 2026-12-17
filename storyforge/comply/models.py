"""Data types shared across the compliance layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Verdict = Literal["pass", "blocked", "error", "human_queue"]


class ProviderError(RuntimeError):
    """The moderation API failed or timed out. Rule 1: treat as BLOCKED."""


@dataclass(frozen=True)
class ProviderResult:
    provider: str
    model_version: str
    flagged: bool
    categories: dict[str, float]  # name -> score/level
    raw: dict


@dataclass
class SceneScore:
    scene_idx: int
    dims: dict[str, int]  # 9 dimensions, 0-3
    matched_rule: str | None = None  # "A-7", "B-2"... or None
    matched_beat_id: str | None = None  # id in tales/<slug>.yaml.forbidden_beats
    event_summary: str = ""  # the event being narrated, according to the model
    note: str = ""

    @property
    def max_dim(self) -> int:
        """Highest score among the dimensions that block ON THEIR OWN; the duration dimension (unresolved_peril) is aggregated through B-4 (D-030)."""
        from storyforge.comply.rubric import DURATION_DIMS

        vals = [v for k, v in self.dims.items() if k not in DURATION_DIMS]
        return max(vals) if vals else 0


@dataclass
class RubricResult:
    model_version: str
    scenes: list[SceneScore]
    beats_present: dict[str, bool]  # required_beats -> present/absent
    peril_scene_idxs: list[int] = field(default_factory=list)  # scenes with an unresolved threat
    raw: dict = field(default_factory=dict)


@dataclass
class Reason:
    """One blocking reason, tied to a scene (0 = story level) and a rule."""

    code: str  # "lexicon_hard", "provider", "rubric", "missing_beat", "ip", "peril", "euphemism", "error"
    scene_idx: int
    rule: str | None = None  # "A-7", "B-4", "required:resolution"...
    detail: str = ""

    def key(self) -> str:
        return f"{self.code}:{self.rule or '-'}@{self.scene_idx}"


@dataclass
class LangScreening:
    lang: str
    attempt: int
    verdict: Verdict
    reasons: list[Reason]
    lexicon_hits: dict[int, list[str]]  # scene_idx -> terms
    providers: list[ProviderResult]
    rubric: RubricResult | None
    model_version: dict[str, str]
    ruleset_version: str

    @property
    def blocked_by(self) -> list[str]:
        return sorted({r.key() for r in self.reasons})

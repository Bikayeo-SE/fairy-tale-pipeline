"""The moderation log — rule 7.

There is no DB yet, so this writes JSONL to `out/screenings/`, using the columns of the two tables
`screenings` and `rewrites` in docs/01-SPEC.md so that moving to Postgres
needs no structural change. Every record carries ruleset_version, model_version, and a snapshot
of the text that was scored (the original and the rewritten version).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from storyforge.comply.models import LangScreening
from storyforge.core.config import ROOT


class ScreeningLog:
    def __init__(self, base_dir: Path):
        self.dir = base_dir if base_dir.is_absolute() else ROOT / base_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.screenings = self.dir / "screenings.jsonl"
        self.rewrites = self.dir / "rewrites.jsonl"

    def _append(self, path: Path, rec: dict) -> None:
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def write_screening(
        self, story_id: str, gate: str, s: LangScreening, texts: list[tuple[int | str, str]]
    ) -> str:
        # The key can be a scene index (int) or an asset key "char/pose" (str) — the G1 asset
        # layer uses the "char/pose" key so that each pose/mouth gets its own row in the log.
        sid = str(uuid.uuid4())
        rec = {
            "id": sid,
            "story_id": story_id,
            "lang": s.lang,
            "gate": gate,
            "ruleset_version": s.ruleset_version,
            "model_version": s.model_version,
            "verdict": s.verdict,
            "scores": {
                "rubric": [asdict(sc) for sc in s.rubric.scenes] if s.rubric else None,
                "beats": s.rubric.beats_present if s.rubric else None,
                "providers": [
                    {"provider": p.provider, "model_version": p.model_version,
                     "flagged": p.flagged, "categories": p.categories}
                    for p in s.providers
                ],
                "lexicon": {str(k): v for k, v in s.lexicon_hits.items()},
            },
            "blocked_by": s.blocked_by,
            "reasons": [asdict(r) for r in s.reasons],
            "attempt": s.attempt,
            "text_snapshot": {str(i): t for i, t in texts},
            "created_at": datetime.now(UTC).isoformat(),
        }
        self._append(self.screenings, rec)
        return sid

    def write_rewrite(
        self, screening_id: str, scene_idx: int, level: str, text_before: str,
        text_after: str | None, rule_id: str | None, attempt: int, accepted: bool | None,
    ) -> None:
        self._append(
            self.rewrites,
            {
                "id": str(uuid.uuid4()),
                "screening_id": screening_id,
                "scene_id": scene_idx,
                "level": level,
                "text_before": text_before,
                "text_after": text_after,
                "rule_id": rule_id,
                "attempt": attempt,
                "accepted": accepted,
                "created_at": datetime.now(UTC).isoformat(),
            },
        )

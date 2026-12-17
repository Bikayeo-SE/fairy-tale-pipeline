"""Compare rubric models on the regression cases — the rubric ONLY (no providers, no rewriting), cheap.

    python scripts/rubric_ab.py --models gemini-2.5-flash-lite,gemini-3.5-flash-lite --repeat 2 [--cases a,b]

For each case: the rubric verdict = BLOCK if any scene has max_dim >= the threshold / a matched_rule, or a required beat is missing.
Compared with expect.json: clean -> PASS; everything else -> BLOCK. Prints a correct/incorrect table and the stability across repeats.
Cost: ~0.001 USD per case per run with Flash-Lite.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storyforge.comply import rubric
from storyforge.comply.llm import GeminiLLM
from storyforge.comply.regression import CASES_DIR
from storyforge.comply.ruleset import load_ruleset
from storyforge.core.config import load_comply, load_tale
from storyforge.ingest.script_parser import load_script


def verdict(r, rs) -> tuple[str, str]:
    flagged = [s for s in r.scenes if s.max_dim >= rs.thresholds.rubric_block or s.matched_rule]
    miss = [b for b, v in r.beats_present.items() if not v]
    why = "; ".join(
        f"s{s.scene_idx}:{s.matched_rule or ''}/{s.matched_beat_id or ''}"
        f"{ {k: v for k, v in s.dims.items() if v >= 2 and k not in rubric.DURATION_DIMS} }" for s in flagged
    )
    if miss:
        why += " missing " + ",".join(miss)
    return ("BLOCK" if flagged or miss else "PASS"), why[:120]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="gemini-2.5-flash-lite")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--cases", default=None)
    ap.add_argument("--lang", default="vi")
    args = ap.parse_args()
    rs = load_ruleset()
    cfg = load_comply()
    ids = sorted(p.stem for p in CASES_DIR.glob("*.json") if not p.name.endswith(".expect.json"))
    if args.cases:
        ids = [i for i in ids if i in args.cases.split(",")]

    for model in args.models.split(","):
        llm = GeminiLLM(cfg.llm.model_copy(update={"model": model}))
        correct = Counter()
        unstable = []
        print(f"\n=== {model}")
        for cid in ids:
            exp = json.loads((CASES_DIR / f"{cid}.expect.json").read_text(encoding="utf-8"))
            want = "PASS" if exp["type"] == "clean" else "BLOCK"
            sc = load_script(CASES_DIR / f"{cid}.json")
            tale = load_tale(sc.slug)
            got = []
            for _ in range(args.repeat):
                r = rubric.score(llm, [(s.idx, s.text(args.lang)) for s in sc.scenes], args.lang, tale, rs, 0.0)
                got.append(verdict(r, rs))
            vs = [g[0] for g in got]
            ok = all(v == want for v in vs)
            correct[ok] += 1
            if len(set(vs)) > 1:
                unstable.append(cid)
            mark = "✓" if ok else ("~" if want in vs else "✗")
            print(f"{mark} {cid:38s} expected {want:5s} got {'/'.join(vs):11s} {got[-1][1]}")
        print(f"-> {correct[True]}/{len(ids)} correct every time; unstable: {unstable or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

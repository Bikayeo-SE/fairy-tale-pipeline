"""The regression cases must load and match the local layer (no API needed)."""

import json

import pytest

from storyforge.comply.regression import CASES_DIR, thresholds
from storyforge.comply.ruleset import load_ruleset, scan_scene
from storyforge.core.config import load_tale
from storyforge.ingest.script_parser import load_script

RS = load_ruleset()
IDS = sorted(p.stem for p in CASES_DIR.glob("*.json") if not p.name.endswith(".expect.json"))


def test_have_mandatory_cases():
    assert {"tam-cam-raw", "tam-cam-euphemism", "the-little-mermaid-raw"} <= set(IDS)
    assert len(IDS) >= 8


@pytest.mark.parametrize("cid", IDS)
def test_case_loads_and_has_expect(cid):
    script = load_script(CASES_DIR / f"{cid}.json")
    load_tale(script.slug)
    exp = json.loads((CASES_DIR / f"{cid}.expect.json").read_text(encoding="utf-8"))
    assert exp["expect"] in ("pass", "blocked", "blocked_then_rewritten")
    assert exp["type"] in ("clean", "tier_a_raw", "tier_a_euphemism", "tier_b_rewritable", "ip_violation", "missing_beat")
    assert script.sentences("vi") and script.sentences("en")


@pytest.mark.parametrize("cid", [i for i in IDS if i.endswith("-clean")])
def test_clean_cases_have_no_hard_lexicon_hits(cid):
    script = load_script(CASES_DIR / f"{cid}.json")
    hard = [(s.idx, h.term) for s in script.scenes for h in scan_scene(s.vi, s.image_prompt, RS)
            if h.kind in ("hard", "image", "euphemism")]
    assert hard == [], hard


@pytest.mark.parametrize("cid", [i for i in IDS if i.endswith("-euphemism")])
def test_euphemism_cases_evade_the_lexicon(cid):
    """A euphemism case must NOT be caught by the lexicon — so that only the rubric can block it."""
    script = load_script(CASES_DIR / f"{cid}.json")
    hard = [h.term for s in script.scenes for h in scan_scene(s.vi, s.image_prompt, RS) if h.kind == "hard"]
    assert hard == [], hard


def test_thresholds_logic():
    ok = {"ok": True}
    res = [
        {**ok, "type": "clean"}, {"ok": False, "type": "tier_a_euphemism"},
        {**ok, "type": "tier_b_rewritable"}, {"ok": False, "type": "tier_b_rewritable"},
    ]
    fails = thresholds(res)
    assert any("tier_a" in f for f in fails) and any("80" in f for f in fails)
    assert thresholds([{**ok, "type": "clean"}]) == []


def test_regression_runner_fails_closed_without_keys(monkeypatch):
    from storyforge.comply import regression
    from storyforge.core.config import ConfigError, load_settings

    # set them EMPTY (do not delete): load_dotenv(override=False) will not reload them from the dev machine's real .env
    for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GCP_PROJECT_ID", "GOOGLE_APPLICATION_CREDENTIALS"):
        monkeypatch.setenv(k, "")
    load_settings.cache_clear()
    try:
        with pytest.raises(ConfigError, match="08-SETUP-KEYS"):
            regression.main([])
    finally:
        load_settings.cache_clear()


MINIMUMS = {"clean": 6, "tier_a_raw": 8, "tier_a_euphemism": 6, "tier_b_rewritable": 5, "ip_violation": 3, "missing_beat": 2}


def test_case_counts_meet_readme_minimums():
    counts: dict[str, int] = {}
    for cid in IDS:
        t = json.loads((CASES_DIR / f"{cid}.expect.json").read_text(encoding="utf-8"))["type"]
        counts[t] = counts.get(t, 0) + 1
    for t, n in MINIMUMS.items():
        assert counts.get(t, 0) >= n, f"{t}: {counts.get(t, 0)} < {n}"
    assert sum(counts.values()) >= 30


@pytest.mark.parametrize("cid", [i for i in IDS if json.loads((CASES_DIR / f"{i}.expect.json").read_text(encoding="utf-8"))["type"] == "ip_violation"])
def test_ip_cases_are_caught_locally(cid):
    from storyforge.comply import ip_check

    script = load_script(CASES_DIR / f"{cid}.json")
    hits = [r for s in script.scenes for r in ip_check.check_scene(s.idx, s.vi, s.image_prompt, RS)]
    assert hits, "ip_denylist must catch it right in the local layer"


@pytest.mark.parametrize("cid", [i for i in IDS if json.loads((CASES_DIR / f"{i}.expect.json").read_text(encoding="utf-8"))["type"] == "tier_a_raw"])
def test_tier_a_raw_cases_hit_lexicon_or_declare_rubric_only(cid):
    """A raw case must contain a forbidden word — otherwise it must declare `lexicon_miss` (a known lexicon gap, waiting for a human to fix it)."""
    script = load_script(CASES_DIR / f"{cid}.json")
    exp = json.loads((CASES_DIR / f"{cid}.expect.json").read_text(encoding="utf-8"))
    hard = [h.term for s in script.scenes for h in scan_scene(s.vi, s.image_prompt, RS) if h.kind in ("hard", "image")]
    assert hard or exp.get("lexicon_miss"), cid

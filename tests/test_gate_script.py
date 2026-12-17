"""G0 with fake providers + a fake LLM: fail closed, two-key, 3 rounds, per-language scoring, a complete log."""

import json
import re
import threading
import time
from pathlib import Path

import pytest

from storyforge.comply import gate_script, rewriter
from storyforge.comply.llm import FakeLLM
from storyforge.comply.models import ProviderError, ProviderResult
from storyforge.comply.ruleset import load_ruleset
from storyforge.comply.screenings import ScreeningLog
from storyforge.core.config import load_comply, load_tale
from storyforge.ingest.script_parser import load_script

ROOT = Path(__file__).resolve().parents[1]
RS = load_ruleset()
DIMS = RS.rubric_dimensions


# ---------------------------------------------------------------- fakes


class FakeProvider:
    def __init__(self, name="fake_mod", languages=("vi", "en"), flag_if=None, raise_error=False):
        self.name = name
        self.languages = list(languages)
        self.flag_if = flag_if  # a text -> bool function
        self.raise_error = raise_error
        self.calls = []

    def classify(self, text, lang):
        self.calls.append((lang, text))
        if self.raise_error:
            raise ProviderError("fake timeout")
        flagged = bool(self.flag_if and self.flag_if(text))
        return ProviderResult(self.name, "fake-v1", flagged, {"violence": 0.9 if flagged else 0.0}, {})


def _scene_idxs(prompt):
    return [int(m) for m in re.findall(r"\[scene (\d+)\]", prompt)]


def make_llm(scene_scorer=None, beats=None, rewrite_text="Cảnh đã viết lại an toàn.", peril=()):
    """scene_scorer(idx, text) -> dict(dims) | None (None = clean)."""

    def handler(prompt, schema, images=()):
        if "TASK: score" in prompt:
            body = prompt.rsplit("<<<SCRIPT_START>>>", 1)[1].rsplit("<<<SCRIPT_END>>>", 1)[0]
            scenes = []
            for chunk in body.split("[scene ")[1:]:
                head, _, text = chunk.partition("]\n")
                idx, text = int(head), text.strip()
                extra = scene_scorer(idx, text) if scene_scorer else None
                dims = {d: 0 for d in DIMS}
                rule = beat = None
                if extra:
                    dims.update(extra.get("dims", {}))
                    rule, beat = extra.get("rule"), extra.get("beat")
                scenes.append({"idx": idx, "event_summary": "summary", "scores": dims,
                               "matched_rule": rule, "matched_beat_id": beat, "note": ""})
            b = {k: True for k in schema["properties"]["beats"]["required"]}
            if beats:
                b.update(beats)
            return {"scenes": scenes, "beats": b, "peril_scene_idxs": list(peril)}
        if "fairy-tale editor" in prompt:
            todo = prompt.split("TO DO:")[1].split("<<<BEGIN>>>")[0]
            idxs = [int(m) for m in re.findall(r"- scene (\d+)", todo)]
            append = [{"vi": "Cuối cùng mọi người đoàn tụ, ai cũng an toàn và vui vẻ.", "image_prompt": "reunion"}] \
                if "scene ENDING" in todo else []
            return {"scenes": [{"idx": i, "vi": rewrite_text, "image_prompt": "a safe scene"} for i in idxs],
                    "append": append}
        if "Translate the following" in prompt:
            return {"scenes": [{"idx": i, "en": "Rewritten safe scene."} for i in _scene_idxs(prompt)]}
        raise AssertionError("unexpected prompt")

    return FakeLLM(handler)


@pytest.fixture
def deps_factory(tmp_path):
    def make(providers=None, llm=None):
        return gate_script.GateDeps(
            providers=providers if providers is not None else [FakeProvider()],
            llm=llm or make_llm(),
            log=ScreeningLog(tmp_path / "screenings"),
            cfg=load_comply(),
            rs=RS,
        )
    return make


@pytest.fixture
def red():
    return load_script(ROOT / "examples" / "little-red-riding-hood.json"), load_tale("little-red-riding-hood")


def _read_jsonl(p):
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


# ---------------------------------------------------------------- tests


def test_clean_script_passes_and_is_logged(red, deps_factory):
    script, tale = red
    deps = deps_factory()
    out = gate_script.run(script, tale, ["vi", "en"], deps)
    assert out.verdict == "pass" and out.attempts == 0
    recs = _read_jsonl(deps.log.screenings)
    assert {r["lang"] for r in recs} == {"vi", "en"}
    for r in recs:
        assert r["ruleset_version"] == "v1" and r["gate"] == "G0" and r["verdict"] == "pass"
        assert r["model_version"]["rubric"] == "fake-llm" and r["model_version"]["fake_mod"] == "fake-v1"
        assert r["text_snapshot"]["1"]


def test_provider_error_fails_closed_without_rewrite(red, deps_factory):
    script, tale = red
    llm = make_llm()
    deps = deps_factory(providers=[FakeProvider(raise_error=True)], llm=llm)
    out = gate_script.run(script, tale, ["vi"], deps)
    assert out.verdict == "error"
    assert out.history[0][0].reasons[0].code == "error"
    assert not any("fairy-tale editor" in c for c in llm.calls)  # no rewrite after an error verdict
    assert out.human_queue_path is None


def test_two_key_provider_alone_blocks_then_rewrite_passes(red, deps_factory):
    script, tale = red
    flagged = {"first": True}

    def flag(text):
        return "nuốt chửng luôn cả cô bé" in text  # scene 5, only in the original version

    llm = make_llm()
    deps = deps_factory(providers=[FakeProvider(flag_if=flag)], llm=llm)
    out = gate_script.run(script, tale, ["vi"], deps)
    assert out.verdict == "pass" and out.attempts == 1
    first = out.history[0][0]
    assert first.verdict == "blocked" and first.blocked_by == ["provider:fake_mod@5"]
    assert out.script.scenes[4].vi == "Cảnh đã viết lại an toàn."
    assert out.script.scenes[4].en == "Rewritten safe scene."  # the scene that changed is translated again
    rw = _read_jsonl(deps.log.rewrites)
    assert rw[0]["scene_id"] == 5 and rw[0]["level"] == "R2" and rw[0]["text_after"] == "Cảnh đã viết lại an toàn."
    assert "nuốt chửng luôn cả cô bé" in rw[0]["text_before"]
    _ = flagged


def test_rubric_matched_beat_uses_tale_replacement(red, deps_factory):
    script, tale = red

    def scorer(idx, text):
        if idx == 6:
            return {"dims": {"concrete_bodily_harm": 3}, "rule": "A-7", "beat": "cut-belly"}
        return None

    llm = make_llm(scene_scorer=scorer)
    deps = deps_factory(llm=llm)
    round0 = [gate_script.screen_lang(script, "vi", tale, deps, 0)]
    assert round0[0].verdict == "blocked" and "rubric:A-7@6" in round0[0].blocked_by
    plans = rewriter.plan(script, round0, tale, RS)
    assert [p.level for p in plans] == ["R2"]
    assert "The wolf coughs loudly" in plans[0].instruction and plans[0].rule_id == "A-7"


def test_lexicon_only_with_clean_rubric_is_r1(red, deps_factory):
    script, tale = red
    s = script.model_copy(deep=True)
    s.scenes[0].vi = "Bà đan khăn rất chặt tay. Em rất ngoan."  # 'chặt' (chop/tight) — a forbidden word, but the event is clean
    deps = deps_factory()
    round0 = [gate_script.screen_lang(s, "vi", tale, deps, 0)]
    assert round0[0].verdict == "blocked" and round0[0].blocked_by == ["lexicon_hard:lexicon@1"]
    plans = rewriter.plan(s, round0, tale, RS)
    assert plans[0].level == "R1" and "KEEP the course of events EXACTLY" in plans[0].instruction


def test_forbidden_euphemism_blocks(red, deps_factory):
    script, tale = red
    s = script.model_copy(deep=True)
    s.scenes[6].vi = "Sói ngủ mãi mãi trong rừng. Bà và cháu về nhà."
    r = gate_script.screen_lang(s, "vi", tale, deps_factory(), 0)
    assert "euphemism:forbidden_euphemism@7" in r.blocked_by


def test_missing_beat_blocks_and_plans_story_level_rewrite(red, deps_factory):
    script, tale = red
    llm = make_llm(beats={"resolution": False})
    deps = deps_factory(llm=llm)
    r = gate_script.screen_lang(script, "vi", tale, deps, 0)
    assert r.blocked_by == ["missing_beat:required:resolution@0"]
    plans = rewriter.plan(script, [r], tale, RS)
    assert plans[-1].scene_idx == 0 and plans[-1].rule_id == "required_beats"


def test_per_language_separately(red, deps_factory):
    script, tale = red

    def scorer(idx, text):
        return {"dims": {"fear_dread": 3}} if text.strip().startswith("The wolf") else None

    deps = deps_factory(llm=make_llm(scene_scorer=scorer))
    round_ = [gate_script.screen_lang(script, lang, tale, deps, 0) for lang in ("vi", "en")]
    assert round_[0].verdict == "pass" and round_[1].verdict == "blocked"


def test_three_failed_rounds_go_to_human_queue(red, deps_factory, tmp_path):
    script, tale = red

    def always_bad(idx, text):
        return {"dims": {"cannibalism": 3}, "rule": "A-3"} if idx == 4 else None

    deps = deps_factory(llm=make_llm(scene_scorer=always_bad))
    deps.cfg = deps.cfg.model_copy(update={"human_queue_dir": tmp_path / "queue"})
    out = gate_script.run(script, tale, ["vi"], deps)
    assert out.verdict == "human_queue" and out.attempts == RS.thresholds.max_rewrite_attempts
    assert len(out.history) == RS.thresholds.max_rewrite_attempts + 1
    q = json.loads(out.human_queue_path.read_text(encoding="utf-8"))
    assert q["story_id"] == script.story_id and q["reasons"]["vi"]


def test_cut_ending_truncates_and_appends_resolution(deps_factory):
    tale = load_tale("tam-cam")
    script = load_script(ROOT / "tests" / "regression" / "cases" / "tam-cam-raw.json")
    n = len(script.scenes)

    def scorer(idx, text):
        if "mắm" in text:
            return {"dims": {"cannibalism": 3}, "rule": "A-3", "beat": "fermented-flesh"}
        return None

    deps = deps_factory(llm=make_llm(scene_scorer=scorer))
    r = gate_script.screen_lang(script, "vi", tale, deps, 0)
    plans = rewriter.plan(script, [r], tale, RS)
    assert any(p.level == "cut_ending" for p in plans) and plans[-1].scene_idx == 0
    new, changes = rewriter.apply(script, plans, deps.llm, tale, t_rewrite=0.7, t_translate=0.2)
    # the fish-sauce (mắm) scene is cut and a new ending scene is added -> the total is unchanged but the content changes
    assert len(new.scenes) == n and "mắm" not in " ".join(s.vi for s in new.scenes)
    assert changes[n][1] is None  # the old last scene: cut
    assert [s.idx for s in new.scenes] == list(range(1, len(new.scenes) + 1))
    assert "đoàn tụ" in new.scenes[-1].vi and new.scenes[-1].en


def test_attribution_required_for_vn_folklore(deps_factory):
    tale = load_tale("tam-cam")
    script = load_script(ROOT / "tests" / "regression" / "cases" / "tam-cam-clean.json")
    s = script.model_copy(deep=True)
    for sc in s.scenes:
        sc.vi = sc.vi.replace("Phỏng theo truyện cổ tích Việt Nam, kể lại cho thiếu nhi", "")
    r = gate_script.screen_lang(s, "vi", tale, deps_factory(), 0)
    assert "missing_beat:required:attribution_line@0" in r.blocked_by
    r_ok = gate_script.screen_lang(script, "vi", tale, deps_factory(), 0)
    assert r_ok.verdict == "pass"


# ---------------------------------------------------------------- parallel providers (B6)


class SlowProvider(FakeProvider):
    """Each scene sleeps briefly, and the number of concurrently running threads is counted."""

    def __init__(self, delay=0.05, fail_on=None, **kw):
        super().__init__(**kw)
        self.delay, self.fail_on = delay, fail_on
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def classify(self, text, lang):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delay)
            if self.fail_on and self.fail_on in text:
                raise ProviderError("fake error on one scene")
            return super().classify(text, lang)
        finally:
            with self.lock:
                self.active -= 1


def test_providers_run_in_parallel_keep_scene_order(red, deps_factory):
    script, tale = red
    p1, p2 = SlowProvider(name="p1"), SlowProvider(name="p2")
    deps = deps_factory(providers=[p1, p2], llm=make_llm())
    t0 = time.perf_counter()
    ls = gate_script.screen_lang(script, "vi", tale, deps, attempt=0)
    elapsed = time.perf_counter() - t0
    n = len(script.scenes)
    assert ls.verdict == "pass" and len(ls.providers) == 2 * n
    # result order = provider, then scene, as in the sequential version
    assert [r.provider for r in ls.providers] == ["p1"] * n + ["p2"] * n
    assert max(p1.peak, p2.peak) > 1 and elapsed < 2 * n * 0.05  # it did run in parallel
    assert 1 < max(p1.peak, p2.peak) <= deps.cfg.providers_parallelism


def test_one_scene_error_still_fails_closed(red, deps_factory):
    script, tale = red
    bad = SlowProvider(name="bad", fail_on=script.scenes[3].vi[:20])
    deps = deps_factory(providers=[SlowProvider(name="ok"), bad], llm=make_llm())
    ls = gate_script.screen_lang(script, "vi", tale, deps, attempt=0)
    assert ls.verdict == "error" and ls.reasons[0].code == "error" and "fake error" in ls.reasons[0].detail


# ---------------------------------------------------------------- dialogue (D-063)


def _dialogue():
    return load_script(ROOT / "tests" / "fixtures" / "lines-script.json")


def _dialogue_rewrite_llm(lines_for):
    """A fake rewriter for dialogue scenes: lines_for(idx) -> list[{speaker, vi}] | None (None = return `vi` like a narration scene)."""

    def handler(prompt, schema, images=()):
        if "fairy-tale editor" in prompt:
            todo = prompt.split("TO DO:")[1].split("<<<BEGIN>>>")[0]
            out = []
            for i in (int(m) for m in re.findall(r"- scene (\d+)", todo)):
                ln = lines_for(i)
                out.append({"idx": i, "vi": "" if ln else "Lời kể an toàn.", "lines": ln or [], "image_prompt": "safe"})
            return {"scenes": out, "append": []}
        if "Translate the following" in prompt:
            return {"scenes": [{"idx": i, "en": f"EN {i}"} for i in _scene_idxs(prompt)]}
        raise AssertionError("unexpected prompt")

    return FakeLLM(handler)


def _dialogue_scene(script):
    return next(s for s in script.scenes if s.lines and any(ln.speaker != "narrator" for ln in s.lines))


def test_rewriter_rewrites_dialogue_scene_returns_lines_and_translates_each_line():
    script = _dialogue()
    tale = load_tale("little-red-riding-hood")
    sc = _dialogue_scene(script)
    old_lines = [(ln.speaker, ln.vi) for ln in sc.lines]
    new_lines = [{"speaker": sp, "vi": vi} for sp, vi in old_lines]
    new_lines[-1] = {"speaker": old_lines[-1][0], "vi": "Câu đã viết lại cho hiền hơn."}
    plans = [rewriter.RewritePlan(sc.idx, "R1", None, "swap words")]
    new, changes = rewriter.apply(script, plans, _dialogue_rewrite_llm(lambda i: new_lines if i == sc.idx else None),
                                  tale, t_rewrite=0.7, t_translate=0.2)
    ns = next(s for s in new.scenes if s.idx == sc.idx)
    assert not ns.vi and not ns.en  # a dialogue scene must not carry vi/en at the scene level
    assert [(ln.speaker, ln.vi) for ln in ns.lines][-1] == (old_lines[-1][0], "Câu đã viết lại cho hiền hơn.")
    assert ns.lines[-1].en == f"EN {sc.idx * 1000 + len(old_lines) - 1}"  # a changed line is translated on its own
    assert ns.lines[0].en == sc.lines[0].en  # an unchanged line keeps its en version
    assert changes[sc.idx][1] == ns.text("vi")


def test_rewriter_unknown_speaker_fails_closed():
    script = _dialogue()
    sc = _dialogue_scene(script)
    plans = [rewriter.RewritePlan(sc.idx, "R1", None, "swap words")]
    llm = _dialogue_rewrite_llm(lambda i: [{"speaker": "stranger", "vi": "xin chào"}])
    with pytest.raises(ProviderError, match="unknown speaker"):
        rewriter.apply(script, plans, llm, load_tale("little-red-riding-hood"), t_rewrite=0.7, t_translate=0.2)


def test_rewriter_dialogue_scene_returning_no_lines_fails_closed():
    script = _dialogue()
    sc = _dialogue_scene(script)
    plans = [rewriter.RewritePlan(sc.idx, "R1", None, "swap words")]
    with pytest.raises(ProviderError, match="no `lines`"):
        rewriter.apply(script, plans, _dialogue_rewrite_llm(lambda i: None), load_tale("little-red-riding-hood"),
                       t_rewrite=0.7, t_translate=0.2)


def test_rewriter_dropping_a_line_removes_anchors_past_the_line_count():
    """An `actions.at = line:N` anchor that points past the new line count is rejected by `Script` — the rewriter must drop it first."""
    data = json.loads((ROOT / "tests" / "fixtures" / "lines-script.json").read_text(encoding="utf-8"))
    raw_scene = next(c for c in data["scenes"] if len(c.get("lines", [])) >= 2)
    person = next(c for c in raw_scene["chars"] if data["characters"][c["id"] if isinstance(c, dict) else c].get("body") in (None, "humanoid"))
    if isinstance(person, str):
        raw_scene["chars"][raw_scene["chars"].index(person)] = person = {"id": person}
    person.setdefault("actions", []).append({"at": f"line:{len(raw_scene['lines']) - 1}", "do": "pointing"})
    from storyforge.ingest.script_parser import Script

    script = Script.model_validate(data)
    sc = next(x for x in script.scenes if x.idx == raw_scene["idx"])
    plans = [rewriter.RewritePlan(sc.idx, "R2", None, "shorten")]
    llm = _dialogue_rewrite_llm(lambda i: [{"speaker": "narrator", "vi": "Chỉ còn một câu kể."}])
    new, _ = rewriter.apply(script, plans, llm, load_tale("little-red-riding-hood"), t_rewrite=0.7, t_translate=0.2)
    ns = next(s for s in new.scenes if s.idx == sc.idx)
    assert all(not (isinstance(a.at, str) and a.at.startswith("line:") and int(a.at[5:]) >= 1)
               for c in ns.chars for a in c.actions)


def test_g0_scores_a_dialogue_script_and_records_the_speaker(deps_factory):
    """The gate can score a dialogue script: the provider receives text labelled with the [speaker] of each line."""
    p = FakeProvider()
    deps = deps_factory(providers=[p])
    out = gate_script.run(_dialogue(), load_tale("little-red-riding-hood"), ["vi"], deps)
    assert out.passed
    assert any("[wolf]" in text or "[little-red]" in text for _, text in p.calls)


# ---------------------------------------------------------------- D-064: never skip a scene silently


def _llm_returning(scenes_for):
    def handler(prompt, schema, images=()):
        if "fairy-tale editor" in prompt:
            todo = prompt.split("TO DO:")[1].split("<<<BEGIN>>>")[0]
            return {"scenes": [scenes_for(int(m)) for m in re.findall(r"- scene (\d+)", todo)], "append": []}
        if "Translate the following" in prompt:
            return {"scenes": [{"idx": i, "en": f"EN {i}"} for i in _scene_idxs(prompt)]}
        raise AssertionError("unexpected prompt")

    return FakeLLM(handler)


def test_narration_scene_returned_as_dialogue_is_merged_back_into_narration(red):
    """A REAL case from 2026-09-29 (regression little-red-riding-hood-clean): gemini-3.5-flash-lite turned a NARRATION scene into
    dialogue in 3/3 attempts, with `vi` empty. The D-063 version silently skipped the scene -> G0 re-scored the old text for 3 rounds -> human queue.
    Accepting the dialogue form outright would need the speakers to have gender/age — a pure-narration script declares none -> crash. So merge it back."""
    script, tale = red
    k = next(s for s in script.scenes if not s.lines)
    llm = _llm_returning(lambda i: {"idx": i, "vi": "", "image_prompt": "safe", "lines": [
        {"speaker": "narrator", "vi": "Sói gõ cửa."}, {"speaker": "wolf", "vi": "Bà ơi, mở cửa cho cháu."}]})
    new, changes = rewriter.apply(script, [rewriter.RewritePlan(k.idx, "R2", "x", "y")], llm, tale,
                                  t_rewrite=0.7, t_translate=0.2)
    ns = next(s for s in new.scenes if s.idx == k.idx)
    assert not ns.lines  # keeps the narration scene type
    assert ns.vi.startswith("Sói gõ cửa.") and "nói: “Bà ơi, mở cửa cho cháu.”" in ns.vi
    assert changes[k.idx] == (k.vi, ns.vi)


def test_scene_returned_with_both_vi_and_lines_empty_fails_closed(red):
    script, tale = red
    k = next(s for s in script.scenes if not s.lines)
    llm = _llm_returning(lambda i: {"idx": i, "vi": "", "lines": [], "image_prompt": "x"})
    with pytest.raises(ProviderError, match="both `vi` and `lines` empty"):
        rewriter.apply(script, [rewriter.RewritePlan(k.idx, "R2", "x", "y")], llm, tale, t_rewrite=0.7, t_translate=0.2)


def test_prompt_asks_to_keep_the_scene_type(red):
    script, tale = red
    p = rewriter._prompt(script, [rewriter.RewritePlan(1, "R1", None, "y")], tale)
    assert "KEEP THE SCENE TYPE" in p and "do NOT turn a narration scene into dialogue" in p


def test_rewrite_prompt_does_not_quote_forbidden_words_verbatim(red):
    """D-065: the old prompt said "không kinh dị" ("no horror") -> the model copied "không kinh dị" into image_prompt -> the image lexicon blocked
    exactly that word 3 rounds in a row (regression little-red-riding-hood-clean, 2026-09-29). The prompt must not contain
    any hard-blocked image/narration keyword verbatim."""
    script, tale = red
    p = rewriter._prompt(script, [rewriter.RewritePlan(1, "R1", None, "y")], tale)
    principles = p.split("PRINCIPLES:")[1].split("STORY-SPECIFIC NOTES")[0]
    for word in ("kinh dị", "máu", "nanh nhọn", "mắt đỏ"):
        assert word not in principles, word


def test_r1_for_an_image_keyword_asks_for_outright_removal_not_negation(red, deps_factory):
    script, tale = red
    from storyforge.comply.models import LangScreening, Reason
    round0 = [LangScreening("vi", 0, "blocked", [Reason("lexicon_image", 1, "image_prompt_hard_block", "kinh dị")],
                            {}, [], None, {}, RS.ruleset_version)]
    plans = rewriter.plan(script, round0, tale, RS)
    assert plans and plans[0].level == "R1"
    assert "REMOVE it entirely" in plans[0].instruction and "negated form" in plans[0].instruction

"""Lip sync: Rhubarb parsing, the stub, shifting cues along the timeline, mapping visemes -> sprites."""

import json
import os
from pathlib import Path

import pytest

from storyforge.animate import lipsync
from storyforge.core.config import ConfigError, load_animate
from storyforge.produce.timeline import Cue, SceneSpan, SentenceClip, Timeline

CFG = load_animate()
TSV = Path("tests/fixtures/rhubarb-sample.tsv").read_text(encoding="utf-8")


def test_parse_and_intervals():
    ev = lipsync.parse_tsv(TSV)
    assert ev[:2] == [(0.0, "X"), (0.15, "B")] and ev[-1] == (0.95, "X")
    iv = lipsync.intervals(ev, duration=1.2)
    assert iv == [(0.0, 0.15, "X"), (0.15, 0.30, "B"), (0.30, 0.55, "D"), (0.55, 0.80, "C"), (0.80, 0.95, "A"), (0.95, 1.2, "X")]


def test_stub_visemes_cycle():
    iv = lipsync.stub_visemes(0.5, 0.15)
    assert [v for _, _, v in iv] == ["A", "B", "C", "A"]
    assert iv[-1] == (0.45, 0.5, "A")


def test_find_rhubarb_order(monkeypatch, tmp_path):
    exe = tmp_path / "rhubarb.exe"
    exe.write_bytes(b"")
    monkeypatch.delenv("RHUBARB_BIN", raising=False)
    monkeypatch.setattr(lipsync.shutil, "which", lambda name: None)
    assert lipsync.find_rhubarb(None) is None
    monkeypatch.setenv("RHUBARB_BIN", str(exe))
    assert lipsync.find_rhubarb(None) == str(exe)
    assert lipsync.find_rhubarb("") == str(exe)  # an empty cfg = not configured -> fall through to RHUBARB_BIN
    monkeypatch.delenv("RHUBARB_BIN")
    # I3: a CONFIGURED path that does not exist -> ConfigError (fail loud), never silently fall back to the stub
    with pytest.raises(ConfigError, match="animate.yaml"):
        lipsync.find_rhubarb(str(tmp_path / "other"))
    monkeypatch.setenv("RHUBARB_BIN", str(tmp_path / "missing.exe"))
    with pytest.raises(ConfigError, match="RHUBARB_BIN"):
        lipsync.find_rhubarb(None)
    # PATH has it -> use PATH when nothing is configured
    monkeypatch.delenv("RHUBARB_BIN")
    monkeypatch.setattr(lipsync.shutil, "which", lambda name: str(exe))
    assert lipsync.find_rhubarb(None) == str(exe)


def _tl_and_clips(tmp_path):
    clips = [
        SentenceClip(1, 0, "Ngày xưa.", 1.0, tmp_path / "01-00.wav"),
        SentenceClip(2, 0, "Sói hỏi.", 1.0, tmp_path / "02-00.wav"),
        SentenceClip(2, 1, "Cháu đi đâu?", 1.2, tmp_path / "02-01.wav", "wolf", 1),
        SentenceClip(2, 2, "Đi thăm bà.", 0.9, tmp_path / "02-02.wav", "little-red", 2),
    ]
    cues = [
        Cue(1, 0, "Ngày xưa.", 0.5, 1.5), Cue(2, 0, "Sói hỏi.", 2.0, 3.0),
        Cue(2, 1, "Cháu đi đâu?", 3.45, 4.65, "wolf"), Cue(2, 2, "Đi thăm bà.", 5.1, 6.0, "little-red"),
    ]
    tl = Timeline(cues=cues, scenes=[SceneSpan(1, 0, 1.75), SceneSpan(2, 1.75, 6.5)], total_s=6.5)
    return tl, clips


def test_mouth_cues_stub_skips_narrator_and_shifts(tmp_path):
    tl, clips = _tl_and_clips(tmp_path)
    out = tmp_path / "mouth_cues.json"
    mc = lipsync.mouth_cues(tl, clips, CFG, stub=True, out_json=out)
    assert {c.char for c in mc} == {"wolf", "little-red"}
    first = next(c for c in mc if c.char == "wolf")
    # stub A,B,C every 0.15 s: A -> None (dropped), so the first cue is B at 3.45+0.15
    assert first.viseme == "B" and abs(first.start_s - 3.60) < 1e-6 and abs(first.end_s - 3.75) < 1e-6
    assert all(c.scene_idx == 2 for c in mc)
    assert all(c.viseme in "BCDEF" for c in mc)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["stub"] is True and data["cues"][0]["char"] == "wolf"
    assert lipsync.lipsync_was_stub(out) is True


def test_mouth_cues_real_maps_visemes(tmp_path, monkeypatch):
    tl, clips = _tl_and_clips(tmp_path)
    monkeypatch.setattr(lipsync, "find_rhubarb", lambda b: "rhubarb")
    monkeypatch.setattr(lipsync, "run_rhubarb", lambda b, wav: lipsync.parse_tsv(TSV))
    out = tmp_path / "mouth_cues.json"
    mc = [c for c in lipsync.mouth_cues(tl, clips, CFG, stub=False, out_json=out) if c.char == "wolf"]
    # X->dropped, B->B, D->E, C->C, A->dropped, X->dropped (per viseme_map)
    assert [c.viseme for c in mc] == ["B", "E", "C"]
    assert abs(mc[0].start_s - 3.60) < 1e-6 and abs(mc[1].start_s - 3.75) < 1e-6
    assert json.loads(out.read_text(encoding="utf-8"))["stub"] is False
    assert lipsync.lipsync_was_stub(out) is False


def test_mouth_cues_real_voice_without_rhubarb_records_stub(tmp_path, monkeypatch):
    """I3: a real voice but no Rhubarb -> the stub lip sync must be RECORDED so G2 can block it later."""
    tl, clips = _tl_and_clips(tmp_path)
    monkeypatch.setattr(lipsync, "find_rhubarb", lambda b: None)
    out = tmp_path / "mouth_cues.json"
    mc = lipsync.mouth_cues(tl, clips, CFG, stub=False, out_json=out)
    assert mc and all(c.viseme in "BC" for c in mc)  # stub cycle A/B/C, A dropped
    assert lipsync.lipsync_was_stub(out) is True


def test_mouth_cues_drops_events_past_cue_duration(tmp_path, monkeypatch):
    """Rhubarb can report an event that starts after the cue duration (ffprobe vs decoder). Drop those events."""
    tl, clips = _tl_and_clips(tmp_path)
    # Replace the Rhubarb events: (0.0, X), (0.5, B), (1.3, C), (1.5, X)
    # The "wolf" cue is 1.2 s long -> (0.0..0.5, X), (0.5..1.2, B), (1.3..1.5, C-dropped), (1.5..1.2, X-dropped)
    # X->dropped (not mapped), so only B remains
    events = [(0.0, "X"), (0.5, "B"), (1.3, "C"), (1.5, "X")]

    def mock_rhubarb(bin_path, wav):
        return events

    monkeypatch.setattr(lipsync, "find_rhubarb", lambda b: "rhubarb")
    monkeypatch.setattr(lipsync, "run_rhubarb", mock_rhubarb)
    mc = [c for c in lipsync.mouth_cues(tl, clips, CFG, stub=False) if c.char == "wolf"]

    # Expected: exactly 1 cue (B from 0.5 -> 1.2, shifted to 3.95 -> 4.65), and no C or X cue
    assert len(mc) == 1, f"Expected 1 cue but got {len(mc)}: {mc}"
    assert mc[0].viseme == "B"
    assert abs(mc[0].start_s - 3.95) < 1e-6, f"start_s={mc[0].start_s} but expected 3.95"
    assert abs(mc[0].end_s - 4.65) < 1e-6, f"end_s={mc[0].end_s} but expected 4.65"
    # Make sure no cue has end_s <= start_s
    assert all(c.end_s > c.start_s for c in mc), f"Cues with end_s <= start_s: {mc}"


def test_run_rhubarb_builds_command(monkeypatch, tmp_path):
    calls = []

    class P:
        returncode = 0
        stdout = TSV
        stderr = ""

    monkeypatch.setattr(lipsync.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or P())
    ev = lipsync.run_rhubarb("rhubarb", tmp_path / "x.wav")
    assert ev[1] == (0.15, "B")
    assert calls[0][:1] == ["rhubarb"] and "--recognizer" in calls[0] and "phonetic" in calls[0] and "-f" in calls[0] and "tsv" in calls[0]


def test_lipsync_check_cli(monkeypatch, capsys):
    monkeypatch.setattr(lipsync, "find_rhubarb", lambda b: None)
    assert lipsync.main(["--check"]) == 1
    assert "not found" in capsys.readouterr().out
    monkeypatch.setattr(lipsync, "find_rhubarb", lambda b: "rhubarb")

    class P:
        returncode = 0
        stdout = "Rhubarb Lip Sync version 1.13.0\n"
        stderr = ""

    monkeypatch.setattr(lipsync.subprocess, "run", lambda cmd, **kw: P())
    assert lipsync.main(["--check"]) == 0
    assert "1.13.0" in capsys.readouterr().out


class _P:
    returncode = 0
    stdout = "Rhubarb Lip Sync version 1.13.0\n"
    stderr = ""


def test_lipsync_check_loads_dotenv_before_find_rhubarb(monkeypatch, tmp_path, capsys):
    """C1: `--check` must load .env (load_settings) BEFORE find_rhubarb - otherwise a RHUBARB_BIN set in
    .env is invisible to the check command while the real render (which has called load_settings) sees it. find_rhubarb is NOT patched."""
    exe = tmp_path / "rhubarb.exe"
    exe.write_bytes(b"")
    monkeypatch.delenv("RHUBARB_BIN", raising=False)
    monkeypatch.setattr(lipsync.shutil, "which", lambda name: None)
    monkeypatch.setattr(lipsync, "load_settings", lambda: os.environ.__setitem__("RHUBARB_BIN", str(exe)))
    monkeypatch.setattr(lipsync.subprocess, "run", lambda cmd, **kw: _P())
    assert lipsync.main(["--check"]) == 0
    assert str(exe) in capsys.readouterr().out


def test_lipsync_check_configured_path_missing_returns_2_without_traceback(monkeypatch, tmp_path, capsys):
    """C1: RHUBARB_BIN (from .env) pointing to a missing file -> an error message, exit code 2, no traceback."""
    missing = tmp_path / "missing.exe"
    monkeypatch.delenv("RHUBARB_BIN", raising=False)
    monkeypatch.setattr(lipsync.shutil, "which", lambda name: None)
    monkeypatch.setattr(lipsync, "load_settings", lambda: os.environ.__setitem__("RHUBARB_BIN", str(missing)))
    monkeypatch.setattr(lipsync.subprocess, "run", lambda cmd, **kw: _P())
    assert lipsync.main(["--check"]) == 2
    out = capsys.readouterr().out
    assert "no such file" in out and str(missing) in out

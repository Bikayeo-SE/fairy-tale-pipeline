"""Lip sync with Rhubarb Lip Sync (MIT; docs/06-COPYRIGHT.md) - spec section 5, `lipsync.py`.

Runs on the WAV of EACH DIALOGUE LINE (the narrator is not processed), `--recognizer phonetic` (language
independent). The result (time, Rhubarb viseme A..H/X) is shifted by `Cue.start_s` into an absolute
`MouthCue`, and the viseme is mapped to our mouth sprite through `animate.yaml viseme_map` (null = closed,
no overlay). No binary -> a stub A/B/C every `stub_viseme_step_s` plus a warning; a CONFIGURED path
(animate.yaml / RHUBARB_BIN) that does not exist -> ConfigError (fail loud, never silently stub).

`mouth_cues.json`: `{"stub": bool, "cues": [...]}` - the stub flag is recorded so the pipeline can put it in
`gate_status.json` (`lipsync_stub`) and G2 can block a fake lip sync when publishing is on (D-035).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from storyforge.core import vocab
from storyforge.core.config import AnimateConfig, ConfigError, load_settings
from storyforge.produce.timeline import SentenceClip, Timeline

log = logging.getLogger(__name__)

STUB_CYCLE = ("A", "B", "C")


class LipsyncError(RuntimeError):
    pass


@dataclass(frozen=True)
class MouthCue:
    scene_idx: int
    char: str
    start_s: float  # absolute on the audio timeline
    end_s: float
    viseme: str  # sprite A..F (already mapped)


def find_rhubarb(cfg_bin: str | None) -> str | None:
    """Order: animate.yaml `rhubarb_bin` -> the RHUBARB_BIN environment variable -> PATH.

    A CONFIGURED path with no file -> ConfigError: the user said explicitly that they want Rhubarb, and
    silently falling back to the stub would produce a video with fake lip sync that nobody notices. Empty/None
    = not configured -> PATH; if PATH has none either -> None (stub mouth_cues + a warning)."""
    for src, cand in (("animate.yaml rhubarb_bin", cfg_bin), ("RHUBARB_BIN", os.environ.get("RHUBARB_BIN"))):
        if cand:
            if Path(cand).is_file():
                return cand
            raise ConfigError(f"rhubarb: {src} points to {cand} but there is no such file - fix the path or leave it empty to use PATH")
    return shutil.which("rhubarb")


def parse_tsv(text: str) -> list[tuple[float, str]]:
    """`-f tsv`: each line is `<seconds>\t<viseme>`; the time is when the viseme STARTS, the last line X = the end."""
    out: list[tuple[float, str]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        t, v = line.split("\t")
        out.append((float(t), v.strip()))
    return out


def intervals(events: list[tuple[float, str]], duration: float) -> list[tuple[float, float, str]]:
    out: list[tuple[float, float, str]] = []
    for i, (t, v) in enumerate(events):
        end = events[i + 1][0] if i + 1 < len(events) else duration
        if end > t:
            out.append((t, end, v))
    return out


def run_rhubarb(bin_path: str, wav: Path) -> list[tuple[float, str]]:
    cmd = [bin_path, "-f", "tsv", "--recognizer", "phonetic", "--machineReadable", str(wav)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != 0:
        raise LipsyncError(f"rhubarb failed (code {proc.returncode}) on {wav.name}:\n{proc.stderr[-2000:]}")
    return parse_tsv(proc.stdout)


def stub_visemes(duration: float, step: float) -> list[tuple[float, float, str]]:
    out: list[tuple[float, float, str]] = []
    t, i = 0.0, 0
    while t < duration:
        out.append((round(t, 6), round(min(t + step, duration), 6), STUB_CYCLE[i % len(STUB_CYCLE)]))
        t = round(t + step, 6)
        i += 1
    return out


def mouth_cues(
    timeline: Timeline, clips: list[SentenceClip], cfg: AnimateConfig, *, stub: bool, out_json: Path | None = None,
) -> list[MouthCue]:
    """Mouth cues for every dialogue line. `clips` is in the same order as `timeline.cues` (plan_timeline preserves order)."""
    if len(clips) != len(timeline.cues):
        raise LipsyncError(f"{len(clips)} clips but {len(timeline.cues)} cues")
    bin_path = None if stub else find_rhubarb(cfg.rhubarb_bin)
    if not stub and bin_path is None:
        log.warning("rhubarb not found (RHUBARB_BIN/PATH) -> stub lip sync A/B/C - this video is only a preview")
    is_stub = bin_path is None  # stub because of a stub voice OR a missing Rhubarb - neither may be published
    out: list[MouthCue] = []
    for cue, clip in zip(timeline.cues, clips):
        if cue.speaker == vocab.NARRATOR:
            continue
        dur = cue.end_s - cue.start_s
        if bin_path is None:
            iv = stub_visemes(dur, cfg.stub_viseme_step_s)
        else:
            iv = intervals(run_rhubarb(bin_path, clip.path), dur)
        for s, e, v in iv:
            if s >= dur:
                continue
            sprite = cfg.viseme_map.get(v)
            if sprite is None:
                continue
            out.append(MouthCue(cue.scene_idx, cue.speaker, round(cue.start_s + s, 6), round(cue.start_s + min(e, dur), 6), sprite))
    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps({"stub": is_stub, "cues": [asdict(c) for c in out]}, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return out


def lipsync_was_stub(out_json: Path) -> bool:
    """Read the stub flag back from `mouth_cues.json` (the pipeline writes it to gate_status.json for G2)."""
    return bool(json.loads(out_json.read_text(encoding="utf-8"))["stub"])


def main(argv: list[str] | None = None) -> int:
    """`python -m storyforge.animate.lipsync --check`: confirm Rhubarb before a real render.

    Exit codes: 0 found · 1 not found (would stub) · 2 configured path is wrong (ConfigError, no traceback).
    `load_settings()` runs BEFORE `find_rhubarb` to load `.env` (RHUBARB_BIN is usually set there) - the real
    render also calls load_settings, so the check must see exactly what the pipeline sees (C1)."""
    import argparse

    from storyforge.core.config import load_animate

    ap = argparse.ArgumentParser(description="Check Rhubarb Lip Sync")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    if not args.check:
        ap.print_help()
        return 2
    load_settings()
    try:
        path = find_rhubarb(load_animate().rhubarb_bin)
    except ConfigError as e:
        print(f"ERROR: {e}")
        return 2
    if path is None:
        print("rhubarb: not found (animate.yaml rhubarb_bin / RHUBARB_BIN / PATH) -> lip sync will be a stub. Install: docs/08-SETUP-KEYS.md section 11")
        return 1
    proc = subprocess.run([path, "--version"], capture_output=True, text=True, encoding="utf-8", check=False)
    print(f"rhubarb: {path}\n{(proc.stdout or proc.stderr).strip()}")
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

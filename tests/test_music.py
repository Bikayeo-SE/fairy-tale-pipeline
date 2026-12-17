"""Background music: manifest, rotation over the last N videos, mood matching; stub when the directory is empty."""

import json
import os
import time
from pathlib import Path

import pytest

from storyforge.advise.rules import rule_music_streak
from storyforge.comply.ruleset import load_ruleset
from storyforge.core.config import ConfigError, load_music
from storyforge.produce import music


def _manifest(tmp_path: Path, tracks: list[dict]) -> Path:
    for t in tracks:
        (tmp_path / t["file"]).write_bytes(b"\0")
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps({"tracks": tracks}, ensure_ascii=False), encoding="utf-8")
    return p


def _track(name: str, mood: str = "gentle") -> dict:
    return {"file": name, "title": name, "source": "https://pixabay.com/x", "license": "Pixabay Content License", "mood": mood}


def test_config_loads():
    cfg = load_music()
    assert cfg.dir == Path("assets/music") and "gentle" in cfg.moods
    assert set(cfg.mood_by_tier) == {"younger", "older"}


def test_no_manifest_means_no_tracks(tmp_path):
    assert music.load_manifest(tmp_path / "manifest.json", moods=["gentle"]) == []
    assert music.pick_track("s-1", [], tracks=[], moods=["gentle"], avoid_recent=3) is None


def test_manifest_requires_license_and_existing_file(tmp_path):
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps({"tracks": [{"file": "missing.mp3", "source": "x", "license": "y", "mood": "gentle"}]}), encoding="utf-8")
    with pytest.raises(ConfigError, match="missing.mp3"):
        music.load_manifest(p, moods=["gentle"])
    p.write_text(json.dumps({"tracks": [{"file": "a.mp3", "source": "x", "mood": "gentle"}]}), encoding="utf-8")
    (tmp_path / "a.mp3").write_bytes(b"\0")
    with pytest.raises(ConfigError, match="license"):
        music.load_manifest(p, moods=["gentle"])
    p.write_text(json.dumps({"tracks": [{"file": "a.mp3", "source": "x", "license": "y", "mood": "rock"}]}), encoding="utf-8")
    with pytest.raises(ConfigError, match="mood"):
        music.load_manifest(p, moods=["gentle"])


def test_pick_avoids_recent_and_is_deterministic(tmp_path):
    tracks = music.load_manifest(_manifest(tmp_path, [_track("a.mp3"), _track("b.mp3"), _track("c.mp3")]), moods=["gentle"])
    first = music.pick_track("story-1", [], tracks=tracks, moods=["gentle"], avoid_recent=3)
    assert first == music.pick_track("story-1", [], tracks=tracks, moods=["gentle"], avoid_recent=3)
    second = music.pick_track("story-2", [first.file], tracks=tracks, moods=["gentle"], avoid_recent=3)
    assert second.file != first.file
    third = music.pick_track("story-3", [second.file, first.file], tracks=tracks, moods=["gentle"], avoid_recent=3)
    assert {first.file, second.file, third.file} == {"a.mp3", "b.mp3", "c.mp3"}
    # no unused tracks left -> take the longest-unused track (first)
    fourth = music.pick_track("story-4", [third.file, second.file, first.file], tracks=tracks, moods=["gentle"], avoid_recent=3)
    assert fourth.file == first.file
    assert fourth.path == tmp_path / first.file


def test_pick_prefers_mood_then_falls_back(tmp_path):
    tracks = music.load_manifest(_manifest(tmp_path, [_track("calm.mp3", "gentle"), _track("fun.mp3", "cheerful")]), moods=["cheerful", "gentle"])
    assert music.pick_track("s", [], tracks=tracks, moods=["cheerful"], avoid_recent=3).file == "fun.mp3"
    # the preferred mood was used recently -> move on to the next mood in the list
    assert music.pick_track("s", ["fun.mp3"], tracks=tracks, moods=["cheerful", "gentle"], avoid_recent=3).file == "calm.mp3"
    # no track matches the mood -> still choose among all of them, never return None
    assert music.pick_track("s", [], tracks=tracks, moods=["tense"], avoid_recent=3) is not None


def test_recent_tracks_from_work_reads_render_log_newest_first(tmp_path):
    for i, name in enumerate(["a.mp3", "stub", "b.mp3"]):
        d = tmp_path / f"story-{i}" / "vi" / "vertical"
        d.mkdir(parents=True)
        p = d / "render_log.json"
        p.write_text(json.dumps({"music": name}), encoding="utf-8")
        t = time.time() - (10 - i)
        os.utime(p, (t, t))
    assert music.recent_tracks_from_work(tmp_path, limit=5) == ["b.mp3", "stub", "a.mp3"]


def test_rotation_keeps_music_streak_rule_quiet(tmp_path):
    """A series of renders using pick_track -> render_log.music never exceeds the ruleset's streak."""
    rs = load_ruleset()
    n = rs.variation_checks.same_music_track_max_streak
    tracks = music.load_manifest(_manifest(tmp_path, [_track("a.mp3"), _track("b.mp3")]), moods=["gentle"])
    recent: list[str] = []
    for i in range(12):
        t = music.pick_track(f"story-{i}", recent, tracks=tracks, moods=["gentle"], avoid_recent=n)
        recent.insert(0, music.render_log_label(t.path, tmp_path / "work"))
    assert rule_music_streak(recent, rs) == []
    # control: the same track repeatedly must trigger the rule
    assert rule_music_streak(["a.mp3"] * (n + 1), rs)[0].rule_key == "music_streak"


def test_render_log_label_stub_vs_real(tmp_path):
    assert music.render_log_label(tmp_path / "music.wav", tmp_path) == "stub"
    assert music.render_log_label(tmp_path / "x" / "song.mp3", tmp_path) == "song.mp3"

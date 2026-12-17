"""Tests of the pure part of produce: no ffmpeg, no API needed."""

import json
import shutil
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from storyforge.core.config import ConfigError, PauseCfg, load_style, load_voice
from storyforge.produce import align, assemble, stubs, voice
from storyforge.produce.timeline import (
    Cue,
    SceneSpan,
    SentenceClip,
    Timeline,
    plan_timeline,
)
from conftest import require_tool

P = PauseCfg(between_sentences=0.3, between_scenes=1.0, lead_in=0.5, tail=1.0)


def clip(scene, j, dur, text="x."):
    return SentenceClip(scene, j, text, dur, Path(f"{scene}-{j}.wav"))


# ---------------------------------------------------------------- timeline


def test_plan_timeline_positions_and_total():
    tl = plan_timeline([clip(1, 0, 2.0), clip(1, 1, 1.0), clip(2, 0, 3.0)], P)
    assert [(c.start_s, c.end_s) for c in tl.cues] == [(0.5, 2.5), (2.8, 3.8), (4.8, 7.8)]
    assert tl.total_s == pytest.approx(0.5 + 2 + 0.3 + 1 + 1.0 + 3 + 1.0)
    # the scene boundary sits in the middle of the scene-change silence
    assert [(s.scene_idx, s.start_s, s.end_s) for s in tl.scenes] == [
        (1, 0.0, 4.3),
        (2, 4.3, tl.total_s),
    ]


def test_plan_timeline_pauses_between_speakers():
    P2 = PauseCfg(between_sentences=0.3, between_lines=0.6, between_scenes=1.0, lead_in=0.5, tail=1.0)
    clips = [
        SentenceClip(1, 0, "Sói hỏi:", 1.0, Path("a.wav")),
        SentenceClip(1, 1, "Đi đâu?", 1.0, Path("b.wav"), speaker="wolf", line_idx=1),
        SentenceClip(1, 2, "Nói đi!", 1.0, Path("c.wav"), speaker="wolf", line_idx=1),
        SentenceClip(1, 3, "Thăm bà.", 1.0, Path("d.wav"), speaker="red", line_idx=2),
    ]
    tl = plan_timeline(clips, P2)
    starts = [c.start_s for c in tl.cues]
    assert starts == pytest.approx([0.5, 2.1, 3.4, 5.0])  # speaker changes -> 0.6; same speaker -> 0.3
    assert [c.speaker for c in tl.cues] == ["narrator", "wolf", "wolf", "red"]
    assert tl.total_s == pytest.approx(7.0)


def test_pause_after_rules():
    from storyforge.produce.timeline import pause_after

    P2 = PauseCfg(between_sentences=0.3, between_lines=0.6, between_scenes=1.0, lead_in=0.5, tail=1.0)
    a = SentenceClip(1, 0, "x.", 1.0, Path("a"))
    b = SentenceClip(1, 1, "y.", 1.0, Path("b"), speaker="wolf")
    c = SentenceClip(2, 0, "z.", 1.0, Path("c"), speaker="wolf")
    assert pause_after(a, b, P2) == 0.6
    assert pause_after(b, c, P2) == 1.0
    assert pause_after(c, None, P2) == 1.0
    assert pause_after(a, a, P2) == 0.3


def test_pause_cfg_between_lines_defaults():
    assert PauseCfg(between_sentences=0.3, between_scenes=1.0, lead_in=0.5, tail=1.0).between_lines == 0.45
    assert load_voice().pauses.between_lines > 0


# ---------------------------------------------------------------- voice


def test_voice_config_narrator_pool_casting():
    v = load_voice()
    assert v.voice("vi").name.endswith("Aoede") and v.voice("vi").rate == 1.0
    names = {p.name for p in v.pool("vi")}
    assert v.voice("vi").name not in names  # the narrator is not in the pool
    assert {p.gender for p in v.pool("vi")} == {"female", "male"}
    assert set(v.casting.age) == {"child", "young", "adult", "elder"}
    assert set(v.casting.emotion) >= {"neutral", "sly", "scared", "angry", "happy", "sad"}
    assert v.casting.rate_clamp == (0.8, 1.2)
    with pytest.raises(ConfigError, match="lang"):
        v.voice("fr")


def test_request_bytes_counts_utf8_not_chars():
    vi = "Nghiêng ngả tựa hồ"
    assert len(vi) < voice.check_request_bytes(vi, 5000)
    with pytest.raises(voice.VoiceError, match="byte"):
        voice.check_request_bytes("ă" * 3000, 5000)  # 3000 characters = 6000 bytes


# ---------------------------------------------------------------- stubs


def test_stub_image_exactly_three_palette_colors(tmp_path):
    style = load_style()
    p = stubs.stub_image(3, 8, style, "#2E5FA3", tmp_path / "03.png")
    im = Image.open(p)
    assert im.size == tuple(style.render.output)
    colors = {c for _, c in im.getcolors(16)}
    assert colors == {(0x1A, 0x1A, 0x1A), (0xF2, 0xEA, 0xD8), (0x2E, 0x5F, 0xA3)}


def test_stub_voice_estimate_uses_config():
    v = load_voice()
    assert v.stub.chars_per_second > 0 and v.limits.max_request_bytes == 5000


def _units():
    from storyforge.ingest.script_parser import SentenceUnit

    return [
        [SentenceUnit("Ngày xưa.", "narrator", 0, "neutral")],
        [SentenceUnit("Sói hỏi:", "narrator", 0, "neutral"),
         SentenceUnit("Đi đâu?", "wolf", 1, "sly"),
         SentenceUnit("Thăm bà.", "red", 2, "happy")],
    ]


def test_stub_voice_keeps_speaker_and_paths(tmp_path):
    require_tool("ffprobe", shutil.which("ffprobe"))
    clips = stubs.stub_voice(_units(), load_voice(), tmp_path)
    assert [(c.scene_idx, c.sent_idx, c.speaker, c.line_idx) for c in clips] == [
        (1, 0, "narrator", 0), (2, 0, "narrator", 0), (2, 1, "wolf", 1), (2, 2, "red", 2)]
    assert [c.path.name for c in clips] == ["01-00.wav", "02-00.wav", "02-01.wav", "02-02.wav"]
    assert all(c.duration_s >= load_voice().stub.min_sentence_s for c in clips)


def test_clip_cache_sidecar(tmp_path):
    wav = tmp_path / "01-00.wav"
    meta = voice.clip_meta("Xin chào.", "vi-VN-Chirp3-HD-Aoede", 1.0, 24000)
    assert not voice.clip_is_cached(wav, meta)  # no wav yet
    wav.write_bytes(b"RIFF")
    assert not voice.clip_is_cached(wav, meta)  # a wav, but no sidecar
    wav.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    assert voice.clip_is_cached(wav, meta)
    other = voice.clip_meta("Xin chào.", "vi-VN-Chirp3-HD-Puck", 1.0, 24000)
    assert not voice.clip_is_cached(wav, other)  # a different voice -> call again
    assert not voice.clip_is_cached(wav, voice.clip_meta("Xin chào.", "vi-VN-Chirp3-HD-Aoede", 0.9, 24000))


def test_synthesize_uses_cast_and_line_rate(tmp_path, monkeypatch):
    """No API call: fake the client, check the voice/rate of each request and that the cache is used the second time."""
    from storyforge.produce.casting import VoiceChoice

    calls: list[tuple[str, str, float]] = []

    class _Resp:
        audio_content = b"RIFF"

    class _Client:
        def synthesize_speech(self, input, voice, audio_config):
            calls.append((input.text, voice.name, audio_config.speaking_rate))
            return _Resp()

    class _TTS:  # enough attributes for what voice.py uses
        class VoiceSelectionParams:
            def __init__(self, language_code, name):
                self.language_code, self.name = language_code, name

        class AudioConfig:
            def __init__(self, audio_encoding, sample_rate_hertz, speaking_rate):
                self.speaking_rate = speaking_rate

        class AudioEncoding:
            LINEAR16 = 1

        class SynthesisInput:
            def __init__(self, text):
                self.text = text

    monkeypatch.setattr(voice, "_client", lambda: (_TTS, _Client()))
    monkeypatch.setattr(voice, "probe_duration", lambda p: 1.0)
    monkeypatch.setattr(voice, "build_rate_limiter", lambda key, per_minute: voice.LocalRateLimiter(100000))
    v = load_voice()
    cast = {"wolf": VoiceChoice("vi-VN", "vi-VN-Chirp3-HD-Charon", 0.92), "red": VoiceChoice("vi-VN", "vi-VN-Chirp3-HD-Leda", 1.11)}
    clips = voice.synthesize_sentences(_units(), "vi", v, tmp_path, cast)
    assert [(n, r) for _, n, r in calls] == [
        ("vi-VN-Chirp3-HD-Aoede", 1.0), ("vi-VN-Chirp3-HD-Aoede", 1.0),
        ("vi-VN-Chirp3-HD-Charon", pytest.approx(0.89)),  # 0.92 + sly -0.03
        ("vi-VN-Chirp3-HD-Leda", pytest.approx(1.14)),  # 1.11 + happy +0.03
    ]
    assert [c.speaker for c in clips] == ["narrator", "narrator", "wolf", "red"]
    assert (tmp_path / "02-01.json").exists()
    calls.clear()
    voice.synthesize_sentences(_units(), "vi", v, tmp_path, cast)
    assert calls == []  # the second time everything comes from the cache

    # delete the sidecar (simulating a crash) -> only that sentence is called again
    (tmp_path / "02-01.json").unlink()
    voice.synthesize_sentences(_units(), "vi", v, tmp_path, cast)
    assert [t for t, _, _ in calls] == ["Đi đâu?"]

    # M6: the old sidecar must be deleted BEFORE the new WAV is written; a crash between the API and write_bytes must not
    # leave an old WAV + old sidecar that match each other (next time it would be mistaken for the cache)
    calls.clear()
    faster = {**cast, "wolf": VoiceChoice("vi-VN", "vi-VN-Chirp3-HD-Charon", 1.05)}  # the meta changes -> must call again
    real_write = Path.write_bytes

    def _crash(self, data):
        if self.name == "02-01.wav":
            raise OSError("simulated full disk")
        return real_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", _crash)
    with pytest.raises(OSError):
        voice.synthesize_sentences(_units(), "vi", v, tmp_path, faster)
    monkeypatch.setattr(Path, "write_bytes", real_write)
    assert not (tmp_path / "02-01.json").exists()
    calls.clear()
    voice.synthesize_sentences(_units(), "vi", v, tmp_path, cast)  # the old cast: the old WAV remains but the sidecar is gone -> call again
    assert [t for t, _, _ in calls] == ["Đi đâu?"]


# ---------------------------------------------------------------- align


def test_wrap_lines_balances_two_lines():
    lines = align.wrap_lines("một hai ba bốn năm sáu bảy tám chín mười", 22)
    assert len(lines) == 2 and all(len(ln) <= 22 for ln in lines)


def test_split_cues_proportional_without_words():
    style = load_style()
    sub = style.subtitles.model_copy(update={"max_chars_per_line": 10, "max_lines": 1})
    tl = Timeline(
        cues=[Cue(1, 0, "aaaa bbbb cccc dddd", 1.0, 3.0)],
        scenes=[SceneSpan(1, 0, 3)],
        total_s=3.0,
    )
    cues = align.split_cues(tl, sub)
    assert [c.text for c in cues] == ["aaaa bbbb", "cccc dddd"]
    assert cues[0].start_s == 1.0 and cues[-1].end_s == 3.0
    assert cues[0].end_s == pytest.approx(cues[1].start_s)


def test_split_cues_uses_word_timestamps_when_present():
    style = load_style()
    sub = style.subtitles.model_copy(update={"max_chars_per_line": 10, "max_lines": 1})
    words = [
        {"scene_idx": 1, "sent_idx": 0, "word": w, "start": s, "end": e}
        for w, s, e in [("aaaa", 1.0, 1.2), ("bbbb", 1.3, 1.5), ("cccc", 2.5, 2.7), ("dddd", 2.8, 3.0)]
    ]
    tl = Timeline(
        cues=[Cue(1, 0, "aaaa bbbb cccc dddd", 1.0, 3.0)],
        scenes=[SceneSpan(1, 0, 3)],
        total_s=3.0,
        words=words,
    )
    cues = align.split_cues(tl, sub)
    assert cues[0].end_s == pytest.approx(2.0)  # between 1.5 and 2.5


def test_split_cues_prefixes_dialogue_once():
    sub = load_style().subtitles.model_copy(update={"max_chars_per_line": 20, "max_lines": 1})
    tl = Timeline(
        cues=[Cue(1, 0, "Sói hỏi.", 0.0, 1.0),
              Cue(1, 1, "aaaa bbbb cccc dddd eeee ffff gggg hhhh iiii jjjj kkkk llll mmmm nnnn oooo pppp", 1.0, 5.0, speaker="wolf")],
        scenes=[SceneSpan(1, 0.0, 5.0)], total_s=5.0,
    )
    cues = align.split_cues(tl, sub)
    assert cues[0].text == "Sói hỏi." and cues[0].speaker == "narrator"
    dlg = [c for c in cues if c.speaker == "wolf"]
    assert len(dlg) >= 2
    assert dlg[0].text.startswith("– aaaa")
    assert not any(c.text.startswith("–") for c in dlg[1:])


def test_split_cues_single_chunk_dialogue_gets_prefix_and_keeps_speaker():
    """The single-chunk branch (a dialogue sentence short enough not to need splitting) had no test; it must still
    get the prefix and keep the speaker."""
    sub = load_style().subtitles.model_copy(update={"max_chars_per_line": 30, "max_lines": 1})
    tl = Timeline(
        cues=[Cue(1, 0, "Đi đâu đấy?", 0.0, 1.0, speaker="wolf")],
        scenes=[SceneSpan(1, 0.0, 1.0)], total_s=1.0,
    )
    cues = align.split_cues(tl, sub)
    assert len(cues) == 1
    assert cues[0].text == "– Đi đâu đấy?" and cues[0].speaker == "wolf"


def test_split_cues_dialogue_boundary_reserves_prefix_width():
    """The budget passed to _word_chunks must subtract the prefix width; otherwise the first chunk
    after attaching '– ' can exceed max_chars_per_line and overflow max_lines lines.

    The text is exactly max_chars_per_line (20) long, so it would not need splitting by its
    raw width, but it must be split once the prefix width is subtracted.
    """
    sub = load_style().subtitles.model_copy(update={"max_chars_per_line": 20, "max_lines": 1})
    text = "aaaa bbbb cccc ddddd"
    assert len(text) == 20
    tl = Timeline(
        cues=[Cue(1, 0, text, 0.0, 2.0, speaker="wolf")],
        scenes=[SceneSpan(1, 0.0, 2.0)], total_s=2.0,
    )
    cues = align.split_cues(tl, sub)
    assert all(c.speaker == "wolf" for c in cues)
    assert len(cues) >= 2  # the budget is narrower because of the prefix -> it must be split
    assert cues[0].text.startswith("– ")
    assert not any(c.text.startswith("–") for c in cues[1:])
    for c in cues:
        assert len(align.wrap_lines(c.text, sub.max_chars_per_line)) <= sub.max_lines


def test_ass_has_font_and_vietnamese_text(tmp_path):
    style = load_style()
    cues = [Cue(1, 0, "Nghiêng ngả tựa hồ", 0.5, 2.0)]
    p = align.write_ass(cues, style, tmp_path / "s.ass")
    txt = p.read_text(encoding="utf-8-sig")
    assert "Fontname" in txt and ",Be Vietnam Pro," in txt
    # A concrete literal per format; do not read style.render.output again, or the test
    # and the code under test read the same source and no value is being guarded any more.
    if style.render.format == "horizontal":
        w, h = 1920, 1080
    else:  # vertical
        w, h = 1080, 1920
    assert f"PlayResX: {w}" in txt and f"PlayResY: {h}" in txt
    assert "Dialogue: 0,0:00:00.50,0:00:02.00,Default,,0,0,0,,Nghiêng ngả tựa hồ" in txt


# ---------------------------------------------------------------- assemble


def _timeline(durs):
    t = 0.0
    spans = []
    for i, d in enumerate(durs, start=1):
        spans.append(SceneSpan(i, t, t + d))
        t += d
    return Timeline(cues=[], scenes=spans, total_s=t)


def test_plan_scenes_video_total_equals_audio_total():
    style = load_style()
    x = style.ken_burns.xfade_s
    plans = assemble.plan_scenes(_timeline([4.0, 5.0, 6.0]), style)
    n = len(plans)
    assert sum(p.video_len_s for p in plans) - (n - 1) * x == pytest.approx(15.0)
    assert plans[0].video_len_s == pytest.approx(4.0 + x / 2)
    assert plans[1].video_len_s == pytest.approx(5.0 + x)
    # direction reverses between scenes
    assert [p.zoom_in for p in plans] == [True, False, True]


def _with_engine(style, engine: str):
    return style.model_copy(update={"ken_burns": style.ken_burns.model_copy(update={"engine": engine})})


def test_filter_graph_structure(tmp_path):
    style = _with_engine(load_style(), "zoompan")
    plans = assemble.plan_scenes(_timeline([4.0, 5.0, 6.0]), style)
    g = assemble.build_filter_graph(
        plans, style, Path("C:/x/s.ass"), Path("C:/x/fonts"),
        voice_input=3, music_input=4, total_s=15.0,
    )
    kb = style.ken_burns
    assert g.count("zoompan=") == 3 and g.count("xfade=") == 2
    assert f"scale={kb.prescale_width}:-2" in g
    # zoompan must receive yuv444p, otherwise x/y are forced to even numbers (jitter doubles)
    assert g.count("format=yuv444p,zoompan=") == 3
    assert f"{kb.zoom_min}+" in g and f"{kb.zoom_max}-" in g  # zoom in, then zoom out
    # xfade offset: centred on the scene boundary (4.0 and 9.0)
    assert f"offset={4.0 - kb.xfade_s / 2:.3f}" in g
    assert f"offset={9.0 - kb.xfade_s / 2:.3f}" in g
    assert "subtitles=filename='C\\:/x/s.ass':fontsdir='C\\:/x/fonts'" in g
    assert "sidechaincompress=" in g and "loudnorm=I=-16:TP=-1.5:LRA=11" in g
    assert "[mus][vkey]sidechaincompress" in g  # the music is compressed by the voice


def test_filter_graph_perspective_engine_is_default_and_subpixel():
    """D-028: perspective replaces zoompan: real coordinates, no prescale, no zoompan."""
    style = load_style()
    assert style.ken_burns.engine == "perspective"
    plans = assemble.plan_scenes(_timeline([4.0, 5.0]), style)
    g = assemble.build_filter_graph(plans, style, Path("s.ass"), Path("f"),
                                    voice_input=2, music_input=3, total_s=9.0)
    assert "zoompan" not in g and "prescale" not in g and g.split("[v0]")[0].count("scale=") == 1  # only the cover-the-frame step
    assert g.count("perspective=") == 2 and g.count("eval=frame") == 2
    # one image -> loop to exactly the frame count, PTS reset by fps; keep yuv444p through perspective
    d0 = plans[0].frames
    assert f"loop=loop={d0 - 1}:size=1:start=0,setpts=N/({style.render.fps}*TB),format=yuv444p,perspective=" in g
    # the input image may not match the output size (Gemini 1K = 768x1376) -> cover the frame + centre-crop first
    w, h = style.render.output
    scale_str = f"{w}:{h}"
    assert f"[0:v]scale={scale_str}:force_original_aspect_ratio=increase:flags=lanczos,crop={scale_str},loop=" in g
    # zoom in on scene 1, zoom out on scene 2; the pan direction reverses
    assert "(1.0+0.15*(on/" in g and "(1.15-0.15*(on/" in g
    assert "x0='((W-W/(1.0+" in g and "x0='((W-W/(1.15-" in g


def test_scene_shorter_than_xfade_rejected():
    style = load_style()
    with pytest.raises(assemble.AssembleError):
        assemble.plan_scenes(_timeline([0.2, 5.0]), style)


def test_build_filter_graph_scene_videos_uses_trim_not_kenburns():
    style = load_style().for_format("vertical")
    plans = assemble.plan_scenes(_timeline([4.0, 5.0]), style)
    g = assemble.build_filter_graph(plans, style, Path("s.ass"), Path("f"), voice_input=2, music_input=3, total_s=9.0, scene_videos=True)
    assert f"[0:v]trim=duration={plans[0].video_len_s:.3f},setpts=PTS-STARTPTS,fps={style.render.fps},format=yuv420p[v0]" in g
    assert "perspective=" not in g and "zoompan" not in g
    assert "xfade=transition=fade" in g and "subtitles=filename=" in g and "[aout]" in g


def test_assemble_rejects_short_scene_video(tmp_path, monkeypatch):
    style = load_style().for_format("vertical")
    tl = _timeline([4.0, 5.0])
    monkeypatch.setattr(assemble, "probe_video", lambda p: {"width": 1080, "height": 1920, "duration": 1.0, "fps": 25})
    monkeypatch.setattr(assemble, "measure_loudness", lambda *a, **k: {"measured_I": -20, "measured_TP": -1, "measured_LRA": 5})
    with pytest.raises(assemble.AssembleError, match="shorter than"):
        assemble.assemble([tmp_path / "1.mp4", tmp_path / "2.mp4"], tmp_path / "v.wav", tmp_path / "m.wav", tmp_path / "s.ass", tl, style, tmp_path / "o.mp4", tmp_path, scene_videos=True)


# ---------------------------------------------------------------- two-pass loudnorm

_LOUDNORM_STDERR = """[Parsed_loudnorm_5 @ 000001] 
{
\t"input_i" : "-27.41",
\t"input_tp" : "-12.30",
\t"input_lra" : "4.10",
\t"input_thresh" : "-37.52",
\t"output_i" : "-16.02",
\t"output_tp" : "-1.50",
\t"output_lra" : "4.00",
\t"output_thresh" : "-26.10",
\t"normalization_type" : "dynamic",
\t"target_offset" : "0.02"
}
"""


def test_parse_loudnorm_stats_reads_json_block_from_stderr():
    m = assemble.parse_loudnorm_stats("noise before\n" + _LOUDNORM_STDERR + "\nafter")
    assert m == {"measured_I": -27.41, "measured_TP": -12.3, "measured_LRA": 4.1,
                 "measured_thresh": -37.52, "offset": 0.02}


def test_parse_loudnorm_stats_rejects_missing_block():
    with pytest.raises(assemble.AssembleError):
        assemble.parse_loudnorm_stats("ffmpeg ran but printed nothing")


def test_filter_graph_second_pass_uses_measured_linear():
    style = load_style()
    plans = assemble.plan_scenes(_timeline([4.0, 5.0]), style)
    measured = {"measured_I": -27.41, "measured_TP": -12.3, "measured_LRA": 4.1,
                "measured_thresh": -37.52, "offset": 0.02}
    g = assemble.build_filter_graph(plans, style, Path("s.ass"), Path("f"),
                                    voice_input=2, music_input=3, total_s=9.0, measured=measured)
    assert ("loudnorm=I=-16:TP=-1.5:LRA=11:measured_I=-27.41:measured_TP=-12.3:"
            "measured_LRA=4.1:measured_thresh=-37.52:offset=0.02:linear=true[aout]") in g
    # still ONE filter_complex: the measuring pass is a separate command and does not touch the video
    assert g.count("loudnorm=") == 1 and g.count("[aout]") == 1
    # the measuring pass has only the audio branch + print_format=json, no zoompan
    a = assemble.build_measure_graph(style, voice_input=0, music_input=1, total_s=9.0)
    assert "zoompan" not in a and "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json[aout]" in a


# ---------------------------------------------------------------- TTS rate limiter (B7)


def test_rate_limiter_local_spacing():
    lim = voice.LocalRateLimiter(per_minute=600)  # 0.1 s
    t0 = time.perf_counter()
    for _ in range(3):
        lim.wait()
    assert time.perf_counter() - t0 >= 0.2 - 0.02


def test_build_rate_limiter_falls_back_when_no_db(monkeypatch):
    monkeypatch.setattr("storyforge.core.db.database_url", lambda: (_ for _ in ()).throw(voice.ConfigError("no db")))
    lim = voice.build_rate_limiter("tts", 200)
    assert isinstance(lim, voice.LocalRateLimiter)


def test_perspective_optional_prescale_wraps_with_lanczos():
    """B11: perspective_prescale_width (default None) -> scale up first, scale back after; W/H follow automatically."""
    style = load_style()
    assert style.ken_burns.perspective_prescale_width is None
    plans = assemble.plan_scenes(_timeline([4.0]), style)
    g0 = assemble.build_filter_graph(plans, style, Path("s.ass"), Path("f"), voice_input=1, music_input=2, total_s=4.0)
    assert g0.split("[v0]")[0].count("scale=") == 1  # only the cover-the-frame step, no prescale
    w, h = style.render.output
    crop_str = f"{w}:{h}"
    st = style.model_copy(update={"ken_burns": style.ken_burns.model_copy(update={"perspective_prescale_width": 1620})})
    g1 = assemble.build_filter_graph(plans, st, Path("s.ass"), Path("f"), voice_input=1, music_input=2, total_s=4.0)
    head = g1.split("[v0]")[0]
    assert f"crop={crop_str},scale=1620:-2:flags=lanczos,loop=" in head and f"eval=frame,scale={crop_str}:flags=lanczos,setsar=1,format=yuv420p" in head


# ---------------------------------------------------------------- horizontal/vertical format + chapter


def test_load_style_defaults_to_first_format_and_for_format_swaps():
    style = load_style()
    default_fmt = style.default_formats[0]
    assert default_fmt == style.render.format
    output_before = style.render.output  # captured before for_format() to guard the non-mutation invariant below
    # check that each format has the right output/aspect_ratio configuration
    if default_fmt == "vertical":
        assert style.render.output == (1080, 1920) and style.render.aspect_ratio == "9:16"
        other_fmt = "horizontal"
        other_output, other_ar = (1920, 1080), "16:9"
    else:  # horizontal
        assert style.render.output == (1920, 1080) and style.render.aspect_ratio == "16:9"
        other_fmt = "vertical"
        other_output, other_ar = (1080, 1920), "9:16"

    other = style.for_format(other_fmt)
    assert other.render.output == other_output and other.render.aspect_ratio == other_ar and other.render.format == other_fmt
    assert other.subtitles.font == style.subtitles.font and other.palette == style.palette  # everything else is unchanged
    assert other.render.fps == style.render.fps and other.ken_burns == style.ken_burns
    # for_format() must not modify the original style object: output is still as before the call, and differs from the returned copy
    # (otherwise this comparison holds whether or not for_format() mutates, which is meaningless).
    assert style.render.output == output_before
    assert style.render.output != other.render.output
    with pytest.raises(ConfigError, match="format"):
        style.for_format("square")


def test_style_prompt_carries_layout_hint():
    from storyforge.produce.chars import style_prompt

    style = load_style()
    # check that layout_hint is put into the prompt for the default format
    default_prompt = style_prompt(style, "#2E5FA3")
    if style.render.format == "vertical":
        assert "vertical composition" in default_prompt
    else:  # horizontal
        assert "horizontal composition" in default_prompt

    # check that the other format has its matching layout_hint
    other_fmt = "horizontal" if style.render.format == "vertical" else "vertical"
    other_style = style.for_format(other_fmt)
    other_prompt = style_prompt(other_style, "#2E5FA3")
    if other_fmt == "vertical":
        assert "vertical composition" in other_prompt
    else:
        assert "horizontal composition" in other_prompt

    assert "{layout_hint}" not in default_prompt


def test_script_chapter_from_story_id():
    import json

    from storyforge.ingest.script_parser import Script, load_script

    s = load_script(Path("examples/little-red-riding-hood.json"))
    assert (s.slug, s.chapter) == ("little-red-riding-hood", "01")
    data = json.loads(Path("examples/little-red-riding-hood.json").read_text(encoding="utf-8"))
    data["story_id"] = "tam-cam-raw"  # a regression case without an episode number
    assert Script.model_validate(data).chapter == "01"


def test_default_output_path_uses_slug_chapter_format(tmp_path):
    from storyforge.ingest.script_parser import load_script
    from storyforge.produce.pipeline import RenderOptions, _out_path

    s = load_script(Path("examples/little-red-riding-hood.json"))
    p = _out_path(RenderOptions(script_path=Path("x")), s, "vi", "horizontal")
    assert p.as_posix().endswith("out/renders/little-red-riding-hood/01/little-red-riding-hood-01-vi-horizontal.mp4")
    # --out is a file only when there is one lang and one format
    one = RenderOptions(script_path=Path("x"), out=tmp_path / "a.mp4", langs=["vi"], formats=["vertical"])
    assert _out_path(one, s, "vi", "vertical") == tmp_path / "a.mp4"
    many = RenderOptions(script_path=Path("x"), out=tmp_path / "d", langs=["vi"], formats=["vertical", "horizontal"])
    assert _out_path(many, s, "vi", "horizontal") == tmp_path / "d" / "little-red-riding-hood-01-vi-horizontal.mp4"


def test_style_config_has_gems_style_and_palettes():
    from storyforge.core.config import load_style

    st = load_style()
    assert st.known_styles() == ["textbook-2color", "gems-cutout"]
    g = st.gems("gems-cutout")
    assert [p.key for p in g.palettes] == ["warm-ochre", "teal-dusk", "olive-moss", "plum-night", "slate-blue", "rust-clay"]
    for p in g.palettes:
        assert 5 <= len(p.colors) <= 6
    assert g.key_color == "#FF00FF"
    assert 0 < g.asset_check.pose_alpha_min < g.asset_check.pose_alpha_max < 1
    assert "{palette_hex}" in g.prompt_suffix
    txt = g.style_text(g.palette("warm-ochre"))
    assert "{" not in txt and "#C8973E" in txt


def test_gems_palette_rejects_magenta_and_unknown_key():
    from storyforge.core.config import ConfigError, GemsStyleCfg, load_style

    g = load_style().gems("gems-cutout")
    with pytest.raises(ConfigError, match="palette_key"):
        g.palette("neon")
    bad = g.model_dump()
    bad["palettes"][0]["colors"][0] = "#FF00FF"
    with pytest.raises(ValueError, match="magenta"):
        GemsStyleCfg.model_validate(bad)


def test_gems_palette_checked_against_keying_thresholds():
    """Minor #1: the magenta guard reads the same KeyingCfg; widening hue_tol_deg makes a pink-purple colour near the key get rejected."""
    from storyforge.core.config import GemsStyleCfg, load_style

    g = load_style().gems("gems-cutout")
    data = g.model_dump()
    data["palettes"][0]["colors"][0] = "#7A2E5A"  # hue ~325 deg, sat 0.62: passes the default 25 deg threshold, fails at 60 deg
    GemsStyleCfg.model_validate(data)  # default 25 deg -> valid
    data["keying"]["hue_tol_deg"] = 60
    with pytest.raises(ValueError, match="hue_tol_deg"):
        GemsStyleCfg.model_validate(data)


def test_gems_ladders_per_asset_kind():
    from storyforge.core.config import load_style

    g = load_style().gems("gems-cutout")
    assert g.ladders.background[0] == "" and g.ladders.rig[0] == "" and g.ladders.mouth[0] == ""
    assert len(g.ladders.background) == 3 and "separated" in g.ladders.rig[1] and "mouth" in g.ladders.mouth[1]
    # the rig ladder has a middle step that only restates limb separation (the "limb gap" fault of the real render)
    assert len(g.ladders.rig) == 4 and "arms" in g.ladders.rig[2]


def test_unknown_style_key_rejected():
    from storyforge.core.config import ConfigError, load_style

    with pytest.raises(ConfigError, match="style_key"):
        load_style().gems("watercolor")


def test_stub_image_follows_format(tmp_path):
    style = load_style().for_format("horizontal")
    p = stubs.stub_image(1, 3, style, "#2E5FA3", tmp_path / "01.png")
    assert Image.open(p).size == (1920, 1080)


def test_write_ass_playres_follows_format(tmp_path):
    style = load_style().for_format("horizontal")
    cues = [Cue(1, 0, "xin chào", 0.0, 1.0)]
    txt = align.write_ass(cues, style, tmp_path / "s.ass").read_text(encoding="utf-8-sig")
    assert "PlayResX: 1920" in txt and "PlayResY: 1080" in txt and ",56," in txt


# ---------------------------------------------------------------- gems-cutout stubs


def test_fake_gems_gen_draws_each_asset_kind(tmp_path):
    from storyforge.animate import asset_check, keying
    from storyforge.core.config import KeyingCfg, load_style
    from storyforge.produce.gems_assets import BG_PREFIX, MOUTH_PREFIX
    from storyforge.produce.imagegen import GenRequest, png_bytes_to_file
    from storyforge.produce.stubs import FakeGemsGen

    g = load_style().gems("gems-cutout")
    gen = FakeGemsGen(g.palette("warm-ochre"))
    bg = png_bytes_to_file(gen.generate(GenRequest("m", f"{BG_PREFIX} 2: forest", (), "9:16", "1K")), tmp_path / "bg.png")
    assert Image.open(bg).size == (1080, 1920)
    assert asset_check.check_background(bg, g.asset_check) == []

    grid = png_bytes_to_file(gen.generate(GenRequest("m", f"{MOUTH_PREFIX} little-red", (), "1:1", "1K")), tmp_path / "m.png")
    cells = [keying.key_color(c, KeyingCfg()) for c in asset_check.split_grid(Image.open(grid))]
    assert asset_check.check_mouth_cells(cells, g.asset_check) == []
    assert len(gen.calls) == 2


def test_fake_gems_gen_flat_background_for_selected_scene(tmp_path):
    from storyforge.animate import asset_check
    from storyforge.core.config import load_style
    from storyforge.produce.gems_assets import BG_PREFIX
    from storyforge.produce.imagegen import GenRequest, png_bytes_to_file
    from storyforge.produce.stubs import FakeGemsGen

    g = load_style().gems("gems-cutout")
    gen = FakeGemsGen(g.palette("warm-ochre"), flat_bg_for={2})
    p = png_bytes_to_file(gen.generate(GenRequest("m", f"{BG_PREFIX} 2: forest", (), "9:16", "1K")), tmp_path / "bg.png")
    assert asset_check.check_background(p, g.asset_check) != []
    p = png_bytes_to_file(gen.generate(GenRequest("m", f"{BG_PREFIX} 2: forest. Note: the previous one was flat", (), "9:16", "1K")), tmp_path / "bg2.png")
    assert asset_check.check_background(p, g.asset_check) == []  # with a regeneration note -> drawn with texture


def test_stub_vision_rejects_unknown_prompt(tmp_path):
    """The old mouth anchor (by bbox) was dropped together with the pose: a prompt that is not keypoints/ground -> error, no guessing."""
    from storyforge.produce.stubs import StubVision

    Image.new("RGB", (200, 400), (255, 0, 255)).save(tmp_path / "raw.png")
    with pytest.raises(ValueError, match="unknown prompt"):
        StubVision().generate_json("anchor", {}, 0.0, (tmp_path / "raw.png",))


# ---------------------------------------------------------------- animate.yaml


def test_animate_config_loads_and_covers_vocab():
    from storyforge.animate.asset_check import MOUTH_KEYS
    from storyforge.core import vocab
    from storyforge.core.config import load_animate, load_style

    a = load_animate()
    assert a.canvas_scale == 1.2 and a.effective_workers() >= 1
    for fmt in load_style().formats:
        lay = a.layout_for(fmt)
        assert set(lay.x) == set(vocab.POSITIONS)
        assert set(lay.height) == set(vocab.DEPTHS)
    assert set(a.parallax) == set(vocab.DEPTHS) and a.parallax == {"near": 1.2, "mid": 1.0, "far": 0.8}
    assert set(a.viseme_map) == set("ABCDEFGHX")
    assert all(v is None or v in MOUTH_KEYS for v in a.viseme_map.values())
    assert a.viseme_map["X"] is None and a.viseme_map["A"] is None
    assert a.camera.zoom_min < a.camera.zoom_max
    assert not hasattr(a, "motions")  # character motion now lives in rig.yaml (motion.py), no longer in animate.yaml


def test_animate_config_rejects_bad_layout_and_viseme():
    from storyforge.core.config import AnimateConfig, load_animate

    d = load_animate().model_dump()
    d["layout"]["vertical"]["x"].pop("left")
    with pytest.raises(ValueError, match="left"):
        AnimateConfig.model_validate(d)
    d = load_animate().model_dump()
    d["viseme_map"]["B"] = "Z"
    with pytest.raises(ValueError, match="viseme"):
        AnimateConfig.model_validate(d)


# ---------------------------------------------------------------- rig stub


@pytest.mark.parametrize("body", ["humanoid", "humanoid_robe", "quadruped", "bird"])
def test_fake_gems_gen_draws_rig_with_limbs_apart(tmp_path, body):
    from storyforge.animate import keying
    from storyforge.core.config import load_rig
    from storyforge.produce.gems_assets import rig_prompt
    from storyforge.produce.imagegen import GenRequest, png_bytes_to_file
    from storyforge.produce.stubs import STUB_KEYPOINTS, FakeGemsGen, StubVision

    st = load_style()
    g = st.gems("gems-cutout")
    pal = g.palette("warm-ochre")
    gen = FakeGemsGen(pal, g.key_color)
    p = rig_prompt("a girl", body, g, pal)
    assert p.startswith(f"Rig pose ({body}) a girl")
    raw = png_bytes_to_file(gen.generate(GenRequest("m", p, (), "1:1", "1K")), tmp_path / "rig.raw.png")
    with Image.open(raw) as im:
        rgba = keying.key_color(im, g.keying)
        w, h = im.size
    a = np.asarray(rgba.getchannel("A")) > 127
    kps = load_rig().bodies[body].keypoints
    for k in kps:  # every keypoint lies on the drawn stroke
        x, y = STUB_KEYPOINTS[body][k]
        assert a[int(y * h), int(x * w)], k
    data, model = StubVision().generate_json(f"… keypoints … ({body}) …", {}, 0.0, (raw,))
    assert model == "stub-vision" and set(data["keypoints"]) == set(kps)
    # D-039: each joint is an {x, y} object in PIXELS (no more 2-number array)
    one = data["keypoints"]["feet" if body == "bird" else "hip"]
    assert set(one) == {"x", "y"} and one["x"] > 1 and one["y"] > 1
    assert set(data["mouth_center"]) == {"x", "y"} and data["mouth_width"] > 1


def test_stub_vision_ground_defaults():
    from storyforge.produce.stubs import StubVision

    v = StubVision()
    img = Path(__file__).parent / "fixtures" / "gems-script.json"  # only a path is needed; the ground stub does not read the image
    data, _ = v.generate_json("… horizon_y … 1080×1920 …", {}, 0.0, (img,))
    assert data["horizon_y"] == pytest.approx(0.45 * 1920) and len(data["floor"]) == 4


def test_without_whisperx_falls_back_to_char_ratio(monkeypatch, tmp_path, caplog):
    """D-062: real voice on a machine where whisperx cannot be installed (Intel Mac): the pipeline does not die, it falls back to
    splitting long sentences by character ratio, warns loudly, and does NOT write words.json (so nobody thinks word alignment was done)."""
    import builtins
    import logging

    real_import = builtins.__import__

    def _no_whisperx(name, *a, **k):
        if name == "whisperx":
            raise ImportError("no whisperx")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", _no_whisperx)
    tl = Timeline(cues=[Cue(1, 0, "một câu", 0.5, 2.0, "narrator")], scenes=[SceneSpan(1, 0.0, 3.0)], total_s=3.0)
    tl.words = [{"x": 1}]
    with caplog.at_level(logging.WARNING):
        out = align.align_timeline(tl, tmp_path, voice_wav=tmp_path / "v.wav", lang="vi", stub=False)
    assert out.words == []
    assert not (tmp_path / "words.json").exists()
    assert "whisperx" in caplog.text and "D-062" in caplog.text

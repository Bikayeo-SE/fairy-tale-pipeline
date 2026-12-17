"""Subtitles: from the text we ALREADY HAVE and the known timeline -> an .ass file.

NEVER transcribe the audio again. STT makes things up, and a made-up subtitle is
content that has not passed moderation. WhisperX here only does forced alignment: it matches
the known text against the audio to get per-word timestamps. Sentence boundaries still come from
each sentence's WAV duration (more accurate than any model); word timestamps are used only to split
an overlong sentence into two cues at an exact word boundary.

With stub_voice (silent WAVs) WhisperX is skipped and long sentences are split in proportion to character count.
"""

from __future__ import annotations

import json
import logging
import textwrap
from dataclasses import replace
from pathlib import Path

from storyforge.core import vocab
from storyforge.core.config import ROOT, ConfigError, StyleConfig, SubtitleCfg
from storyforge.produce.timeline import Cue, Timeline

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- line wrapping


def wrap_lines(text: str, max_chars: int) -> list[str]:
    """Wrap at spaces using as few lines as possible; if that gives 2 lines, balance them."""
    lines = textwrap.wrap(text, width=max_chars, break_long_words=False, break_on_hyphens=False)
    if len(lines) != 2:
        return lines or [text]
    words = text.split()
    best = lines
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        if max(len(a), len(b)) <= max_chars and max(len(a), len(b)) < max(len(best[0]), len(best[1])):
            best = [a, b]
    return best


def _fits(words: list[str], max_chars: int, max_lines: int) -> bool:
    return len(wrap_lines(" ".join(words), max_chars)) <= max_lines


def _word_chunks(text: str, max_chars: int, max_lines: int) -> list[list[str]]:
    """Split a sentence into cues, each of which fits in <= max_lines lines.

    A greedy pass tells us the minimum number of cues needed; then the characters are
    spread evenly across the cues so no cue ends up an orphan of a single word at the end.
    """
    words = text.split()
    greedy: list[list[str]] = [[]]
    for w in words:
        if greedy[-1] and not _fits(greedy[-1] + [w], max_chars, max_lines):
            greedy.append([w])
        else:
            greedy[-1].append(w)
    n = len(greedy)
    if n == 1:
        return greedy

    total = len(text)
    for k in range(n, n + 3):  # try n evenly balanced cues, and widen if that fails
        target = total / k
        chunks: list[list[str]] = [[]]
        used = 0.0
        for w in words:
            if chunks[-1] and used + len(w) / 2 > target * len(chunks):
                chunks.append([w])
            else:
                chunks[-1].append(w)
            used += len(w) + 1
        if len(chunks) == k and all(_fits(c, max_chars, max_lines) for c in chunks):
            return chunks
    return greedy


DIALOGUE_PREFIX = "– "


def split_cues(timeline: Timeline, sub: SubtitleCfg) -> list[Cue]:
    """An overlong sentence (> max_lines lines) is split into several cues. Dialogue has the prefix `– ` on the first chunk.

    With word timestamps (from WhisperX) the cut happens at the real time of the word; without
    them, the sentence duration is divided in proportion to character count. The prefix is added AFTER
    chunking, because WhisperX aligned on the original text, which has no prefix. For a dialogue cue,
    the budget passed to `_word_chunks` is reduced by the prefix width (`len(DIALOGUE_PREFIX)`)
    so that the first chunk, once the prefix is attached, still fits in `max_chars_per_line`;
    otherwise the first chunk could overflow `max_lines` lines when displayed. The assumption is that
    `cue.text` does not itself start with a dash; there is no guard against a doubled prefix,
    and that is intentional.
    """
    words_by_cue: dict[tuple[int, int], list[dict]] = {}
    for w in timeline.words:
        words_by_cue.setdefault((w["scene_idx"], w["sent_idx"]), []).append(w)

    out: list[Cue] = []
    for cue in timeline.cues:
        prefix = DIALOGUE_PREFIX if cue.speaker != vocab.NARRATOR else ""
        chunk_max_chars = max(1, sub.max_chars_per_line - len(prefix)) if prefix else sub.max_chars_per_line
        chunks = _word_chunks(cue.text, chunk_max_chars, sub.max_lines)
        if len(chunks) == 1:
            out.append(replace(cue, text=prefix + cue.text) if prefix else cue)
            continue

        aligned = words_by_cue.get((cue.scene_idx, cue.sent_idx))
        total_chars = sum(len(" ".join(c)) for c in chunks)
        t = cue.start_s
        wi = 0
        for ci, chunk in enumerate(chunks):
            text = " ".join(chunk)
            last = ci == len(chunks) - 1
            if last:
                end = cue.end_s
            elif aligned and wi + len(chunk) - 1 < len(aligned):
                # end = midway between the last word of this chunk and the first word of the next chunk
                w_end = aligned[wi + len(chunk) - 1].get("end")
                w_next = aligned[wi + len(chunk)].get("start") if wi + len(chunk) < len(aligned) else None
                if w_end is not None and w_next is not None:
                    end = (w_end + w_next) / 2
                else:
                    end = t + (cue.end_s - cue.start_s) * len(text) / total_chars
            else:
                end = t + (cue.end_s - cue.start_s) * len(text) / total_chars
            out.append(Cue(cue.scene_idx, cue.sent_idx, (prefix if ci == 0 else "") + text, t, end, cue.speaker))
            t = end
            wi += len(chunk)
    return out


# ---------------------------------------------------------------- .ass


def _ass_color(hex_color: str, alpha: int = 0) -> str:
    """#RRGGBB -> &HAABBGGRR (the ASS colour format)."""
    h = hex_color.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ass_time(s: float) -> str:
    s = max(0.0, s)
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    return f"{h}:{m:02d}:{sec:05.2f}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def write_ass(cues: list[Cue], style: StyleConfig, out_path: Path) -> Path:
    sub = style.subtitles
    w, h = style.render.output
    lines = [
        "[Script Info]",
        "; Generated from approved text, not transcribed. storyforge.produce.align",
        "ScriptType: v4.00+",
        f"PlayResX: {w}",
        f"PlayResY: {h}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{sub.font},{sub.font_size},"
            f"{_ass_color(style.palette.paper)},{_ass_color(style.palette.paper)},"
            f"{_ass_color(style.palette.ink)},{_ass_color(style.palette.ink, 0x80)},"
            f"-1,0,0,0,100,100,0,0,1,4,0,2,80,80,{sub.margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for c in cues:
        text = "\\N".join(_ass_escape(ln) for ln in wrap_lines(c.text, sub.max_chars_per_line))
        lines.append(
            f"Dialogue: 0,{_ass_time(c.start_s)},{_ass_time(c.end_s)},Default,,0,0,0,,{text}"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return out_path


# ---------------------------------------------------------------- WhisperX


def align_whisperx(
    voice_wav: Path, timeline: Timeline, lang: str, device: str = "cpu"
) -> Timeline:
    """Forced alignment: known text + joined audio -> per-word timestamps.

    This is an alignment problem, not recognition: the segments passed in are the
    cues themselves, with start/end from the WAV durations. The result is attached to `timeline.words`.
    """
    try:
        import whisperx
    except ImportError as e:
        raise ConfigError("whisperx is missing; run pip install -r requirements.txt") from e

    audio = whisperx.load_audio(str(voice_wav))
    model, meta = whisperx.load_align_model(language_code=lang, device=device)
    segments = [
        {"text": c.text, "start": c.start_s, "end": c.end_s} for c in timeline.cues
    ]
    result = whisperx.align(segments, model, meta, audio, device, return_char_alignments=False)

    words: list[dict] = []
    for seg, cue in zip(result["segments"], timeline.cues):
        for w in seg.get("words", []):
            words.append(
                {
                    "scene_idx": cue.scene_idx,
                    "sent_idx": cue.sent_idx,
                    "word": w.get("word"),
                    "start": w.get("start"),
                    "end": w.get("end"),
                    "score": w.get("score"),
                }
            )
    timeline.words = words
    return timeline


def align_timeline(timeline: Timeline, out_dir: Path, *, voice_wav: Path | None, lang: str, stub: bool) -> Timeline:
    """WhisperX once per lang (expensive); words.json is written to out_dir = work/<story>/<lang>/."""
    if stub:
        return timeline
    if voice_wav is None:
        raise ValueError("voice_wav is required when running WhisperX")
    try:
        import whisperx  # noqa: F401 - only to find out whether it is installed
    except ImportError:
        # D-062: an Intel Mac dev machine cannot install whisperx (no x86_64 torch wheel). Here WhisperX
        # ONLY splits a long sentence into two subtitle lines at an exact word boundary; the SENTENCE boundaries
        # still come from the WAV durations. Without it `split_cues` splits in proportion to characters: the subtitle is
        # still the approved text, only the break point between the two lines of a long sentence is off by a few hundred ms.
        # That is not worth killing the whole real-voice path, but it must be SAID, and words.json is not written so
        # nobody thinks the alignment was done per word.
        log.warning(
            "[%s] whisperx NOT available; long-sentence subtitles are split by character ratio, not by word timestamps (D-062)",
            lang,
        )
        timeline.words = []
        return timeline
    timeline = align_whisperx(voice_wav, timeline, lang)
    (out_dir / "words.json").write_text(
        json.dumps(timeline.words, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return timeline


def write_subtitles(timeline: Timeline, style: StyleConfig, out_dir: Path, *, lang: str) -> Path:
    """Cues + .ass following the `style` format (PlayRes, font size, margin); called once per format."""
    cues = split_cues(timeline, style.subtitles)
    return write_ass(cues, style, out_dir / f"subs-{lang}.ass")


def build_subtitles(
    timeline: Timeline,
    style: StyleConfig,
    out_dir: Path,
    *,
    voice_wav: Path | None,
    lang: str,
    stub: bool,
) -> Path:
    """Combined entry point: timeline -> (WhisperX unless stub) -> cues -> .ass, all in out_dir."""
    timeline = align_timeline(timeline, out_dir, voice_wav=voice_wav, lang=lang, stub=stub)
    return write_subtitles(timeline, style, out_dir, lang=lang)


def fonts_dir(style: StyleConfig) -> Path:
    return ROOT / style.subtitles.fonts_dir

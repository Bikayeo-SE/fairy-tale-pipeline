"""Voice-over with Google Chirp 3: HD, SYNTHESISING ONE SENTENCE AT A TIME.

One request per sentence, one WAV file each, duration read with ffprobe. Only once the
whole list (text, duration, path) exists are the clips joined. The reasons are in docs/01-SPEC.md
step 04: exact scene cut points, a single broken sentence can be re-rendered, and the
timestamp problem is decoupled from the provider.

Chirp 3: HD does not accept SSML (DECISIONS.md D-013): send plain text and insert the
silences with ffmpeg when joining.

Trap: the limit is 5000 BYTES per request, not characters. Vietnamese is multi-byte.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from pathlib import Path

from storyforge.core import vocab
from storyforge.core.config import (
    ConfigError,
    PauseCfg,
    VoiceConfig,
    load_settings,
)
from storyforge.core.media import probe_duration, run_ffmpeg
from storyforge.core.retry import api_retry
from storyforge.ingest.script_parser import SentenceUnit
from storyforge.produce.casting import VoiceChoice, line_rate, narrator_choice
from storyforge.produce.timeline import (
    SentenceClip,
    Timeline,
    pause_after,
    plan_timeline,
)

log = logging.getLogger(__name__)


class VoiceError(RuntimeError):
    pass


def check_request_bytes(text: str, limit: int) -> int:
    """Count UTF-8 bytes. Exceeding the limit is a fault of the sentence-splitting step, not of the API."""
    n = len(text.encode("utf-8"))
    if n > limit:
        raise VoiceError(
            f"sentence is {n} bytes, over the Chirp 3 limit of {limit} bytes; "
            f"split it into smaller sentences: {text[:80]!r}..."
        )
    return n


class LocalRateLimiter:
    """Keeps a minimum gap between two requests. Enough for a single process."""

    def __init__(self, per_minute: int):
        self.interval = 60.0 / per_minute
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                time.sleep(self._next - now)
            self._next = max(now, self._next) + self.interval

    def close(self) -> None:
        pass


class SharedRateLimiter:
    """A minimum gap between two requests COUNTED ACROSS every worker, through the `rate_limits` table
    (migrations/003). Each `wait()` is one short transaction: lock the row FOR UPDATE, take slot =
    max(DB clock, next_at), write next_at = slot + interval, commit, then sleep locally until the slot.
    The clock is the DB's, so machines need no clock sync. A DB error midway -> fall back to the
    per-process limiter (rate limiting is not a safety gate, so it does not fail closed)."""

    def __init__(self, key: str, per_minute: int, db):
        self.key = key
        self.interval = 60.0 / per_minute
        self._db = db
        self._fallback: LocalRateLimiter | None = None

    def _slot(self) -> float:
        """Return (slot - now) by the DB clock: the number of seconds to sleep."""
        db = self._db
        db.execute("INSERT INTO rate_limits (key) VALUES (%s) ON CONFLICT (key) DO NOTHING", (self.key,))
        row = db.fetchone(
            "SELECT next_at, EXTRACT(EPOCH FROM clock_timestamp()) FROM rate_limits WHERE key = %s FOR UPDATE",
            (self.key,),
        )
        next_at, now = float(row[0]), float(row[1])
        slot = max(now, next_at)
        db.execute("UPDATE rate_limits SET next_at = %s, updated_at = now() WHERE key = %s", (slot + self.interval, self.key))
        db.commit()
        return slot - now

    def wait(self) -> None:
        if self._fallback is not None:
            self._fallback.wait()
            return
        try:
            delay = self._slot()
        except Exception as e:  # noqa: BLE001 - DB lost midway: degrade, do not stop TTS
            log.warning("shared rate limiter failed (%s); switching to per-process", e)
            with contextlib.suppress(Exception):
                self._db.rollback()
            self._fallback = LocalRateLimiter(round(60.0 / self.interval))
            self._fallback.wait()
            return
        if delay > 0:
            time.sleep(delay)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._db.close()


def build_rate_limiter(key: str, per_minute: int) -> LocalRateLimiter | SharedRateLimiter:
    """With a DATABASE_URL and a working connection -> shared; otherwise per-process (stub renders, dev machines)."""
    from storyforge.core import db as dbmod

    try:
        db = dbmod.DB(dbmod.database_url())
    except ConfigError as e:
        log.info("rate limiter per-process (%s)", e)
        return LocalRateLimiter(per_minute)
    except Exception as e:  # noqa: BLE001
        log.warning("cannot connect to Postgres (%s); using a per-process rate limiter", e)
        return LocalRateLimiter(per_minute)
    return SharedRateLimiter(key, per_minute, db)


def _client():
    # Late import: the stub path does not need the Google library.
    try:
        from google.cloud import texttospeech
    except ImportError as e:
        raise ConfigError(
            "google-cloud-texttospeech is missing; run pip install -r requirements.txt"
        ) from e
    log.info("TTS authenticated with %s", load_settings().require_google_credentials())
    return texttospeech, texttospeech.TextToSpeechClient()


def clip_meta(text: str, voice_name: str, rate: float, sample_rate_hz: int) -> dict:
    return {"text": text, "voice": voice_name, "rate": round(rate, 3), "sample_rate_hz": sample_rate_hz}


def clip_is_cached(wav: Path, meta: dict) -> bool:
    """The WAV exists and the .json sidecar matches the exact text + voice + rate -> do not call the API again."""
    side = wav.with_suffix(".json")
    if not (wav.exists() and side.exists()):
        return False
    try:
        return json.loads(side.read_text(encoding="utf-8")) == meta
    except (OSError, ValueError):
        return False


def synthesize_sentences(
    units: list[list[SentenceUnit]],
    lang: str,
    voice_cfg: VoiceConfig,
    out_dir: Path,
    cast: dict[str, VoiceChoice],
) -> list[SentenceClip]:
    """One request per sentence, the voice following the speaker. Returns clips with real durations, NOT yet joined.

    The narrator is always voice_cfg.narrator[lang]; characters come from `cast` (produce/casting.py);
    each sentence's rate = the voice's base rate + the line's emotion. A sentence that already has a WAV + matching
    sidecar skips the API: re-rendering one broken sentence only needs that WAV deleted.
    """
    tts, client = _client()
    limiter = build_rate_limiter(f"tts:{voice_cfg.provider}", voice_cfg.limits.requests_per_minute)
    narrator = narrator_choice(voice_cfg, lang)

    @api_retry()
    def _one(text: str, choice: VoiceChoice, rate: float) -> bytes:
        limiter.wait()
        resp = client.synthesize_speech(
            input=tts.SynthesisInput(text=text),
            voice=tts.VoiceSelectionParams(language_code=choice.language_code, name=choice.name),
            audio_config=tts.AudioConfig(
                audio_encoding=tts.AudioEncoding.LINEAR16,
                sample_rate_hertz=voice_cfg.sample_rate_hz,
                speaking_rate=rate,
            ),
        )
        return resp.audio_content

    out_dir.mkdir(parents=True, exist_ok=True)
    clips: list[SentenceClip] = []
    try:
        for scene_i, sents in enumerate(units, start=1):
            for j, u in enumerate(sents):
                check_request_bytes(u.text, voice_cfg.limits.max_request_bytes)
                if u.speaker == vocab.NARRATOR:
                    choice = narrator
                elif u.speaker in cast:
                    choice = cast[u.speaker]
                else:
                    raise VoiceError(f"scene {scene_i}: speaker {u.speaker!r} has not been cast")
                rate = line_rate(choice.rate, u.emotion, voice_cfg.casting)
                path = out_dir / f"{scene_i:02d}-{j:02d}.wav"
                meta = clip_meta(u.text, choice.name, rate, voice_cfg.sample_rate_hz)
                if clip_is_cached(path, meta):
                    log.info("tts cache %s", path.name)
                else:
                    side = path.with_suffix(".json")
                    # Delete the old sidecar BEFORE writing the WAV: a crash midway leaves a half-written WAV + the old sidecar,
                    # a falsely "matching" pair that clip_is_cached would accept next time. No sidecar = no cache.
                    side.unlink(missing_ok=True)
                    path.write_bytes(_one(u.text, choice, rate))
                    side.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
                dur = probe_duration(path)
                log.info("tts %s [%s %.2f] %.2fs %s", path.name, choice.name.rsplit("-", 1)[-1], rate, dur, u.text[:50])
                clips.append(SentenceClip(scene_i, j, u.text, dur, path, u.speaker, u.line_idx))
    finally:
        limiter.close()
    return clips


def concat_voice(
    clips: list[SentenceClip], pauses: PauseCfg, rate: int, out_wav: Path
) -> Timeline:
    """Join the sentence WAVs in order, inserting silences, with a single ffmpeg command.

    The timeline is COMPUTED from each clip's ffprobe duration and then checked against the
    duration of the joined file; the two numbers must agree within 50 ms.
    """
    tl = plan_timeline(clips, pauses)

    args: list[str] = []
    parts: list[str] = []
    fmt = f"aformat=sample_fmts=s16:sample_rates={rate}:channel_layouts=mono"

    # lead-in is a separate silence source
    args += ["-f", "lavfi", "-t", f"{pauses.lead_in:.3f}", "-i", f"anullsrc=r={rate}:cl=mono"]
    parts.append(f"[0:a]{fmt}[s0]")
    labels = ["[s0]"]

    for i, clip in enumerate(clips):
        args += ["-i", str(clip.path)]
        nxt = clips[i + 1] if i + 1 < len(clips) else None
        pad = pause_after(clip, nxt, pauses)
        k = i + 1
        parts.append(f"[{k}:a]{fmt},apad=pad_dur={pad:.3f}[s{k}]")
        labels.append(f"[s{k}]")

    parts.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[out]")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [*args, "-filter_complex", ";".join(parts), "-map", "[out]", "-c:a", "pcm_s16le", str(out_wav)],
        log_path=out_wav.with_suffix(".ffmpeg.log"),
    )

    got = probe_duration(out_wav)
    if abs(got - tl.total_s) > 0.05:
        raise VoiceError(
            f"joined file duration {got:.3f}s differs from the timeline {tl.total_s:.3f}s"
        )
    return tl

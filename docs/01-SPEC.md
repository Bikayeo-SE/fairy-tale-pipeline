# 01 — Technical spec

## 1. Architecture

Five layers, joined by one queue and a single Postgres. Each layer is its own worker
so a failure in the render layer does not bring down the analytics schedule.

```
Layer 1 INGEST  → Layer 2 BUILD   → Layer 3 PUBLISH → Layer 4 MEASURE  → Layer 5 DECIDE
script             pictures + voice  YouTube automatic Reporting API     health scoring
scene split        ffmpeg assembly   TikTok semi-auto  retention curve   diagnostic rules
VI/EN translation  Ken Burns         hourly schedule   TikTok diff       morning report
                                                       trend scan        next-topic suggestions
      ↑                                                                        │
      └──────────────────── feedback loop ────────────────────────────────────┘

The COMPLIANCE LAYER cuts across layers 2 and 3 (see docs/03-COMPLIANCE.md)
```

## 2. Production pipeline, 7 steps

The order is the real dependency order. No step can run before the one preceding it.

### 01 — Script into structured JSON

```json
{
  "story_id": "tam-cam-01",
  "style_key": "textbook-2color",
  "spot_color": "#2E5FA3",
  "target_age_tier": "younger",
  "characters": ["tam", "cam", "bua"],
  "scenes": [
    {
      "idx": 1,
      "vi": "Ngày xửa ngày xưa…",
      "en": "Once upon a time…",
      "image_prompt": "a young girl by the village well, sunset",
      "chars": ["tam"]
    }
  ]
}
```

This is the only step that must be reviewed by eye before money starts flowing.

Since 2026-09-21 (the gems-cutout spec) a scene may carry `lines` in place of `vi`/`en`: each line is
`{speaker, vi, en, emotion}`; `speaker` is `narrator` or an id in `characters` (in which case
`characters` is a dict id → `{gender, age, personality, look, name_vi, name_en}`). An old scene with only
`vi`/`en` is equivalent to one narrator line. G0 accepts text labelled `[speaker]` for scenes with dialogue, and the
rewriter returns `lines` for dialogue scenes (D-063; before that the pipeline rejected scripts with dialogue when G0 was on, D-033).

### 02 — Character sheet, built once and used for the whole story

Generate 2–4 reference images per character at 2K (front, three-quarter, side),
**drawn from the start in the project's own style** (see `docs/05-ART-DIRECTION.md`).
Saved to `assets/chars/{story}/{char}.png`.

Model: `gemini-3-pro-image` — 5 character refs + 3 style refs + 6 objects.

Character inconsistency is the most common and most expensive failure, because it only shows up once
the video has been assembled.

**gems-cutout.** The sheet is generated separately with the suffix `styles.gems-cutout.prompt_suffix + sheet_suffix`, cached in
`assets/chars/<slug>/gems/` (it does not overwrite the textbook sheet). From the sheet, further assets are generated and reused across every episode:
- poses `assets/chars/<slug>/<char>/<pose>.raw.png` (on magenta) → `<pose>.png` (RGBA, HSV key
  around 300°, erode 1 px, feather 1 px) + `<pose>.json` (`mouth_center`, `mouth_width` normalised 0–1,
  returned by Gemini vision, one call per pose; `facing: right`);
- a 2×3 mouth grid `mouth_grid.raw.png` → `mouth_A..F.png` (A closed … F pursed).
Only the `(char, pose)` pairs the script uses are generated. The stub writes to `work/assets/`.

### 03 — Generate pictures per scene, once for both languages

Model: `gemini-3.1-flash-image`, `aspect_ratio: "9:16"`, 1K, **batch API with a 50% discount**.

Each call sends the exact reference images for that scene, plus a fixed style
suffix. Style drift ruins a video no less than character drift, and reference images alone
do not hold the style.

**An escalation ladder for content blocks is mandatory:** on a safety block, retry automatically with
progressively more abstract prompts (wider angle → back turned → silhouette), and after 3 tries push it to the human
review queue. At 675 images/month there will be occasional blocks and a job must never hang.

**gems-cutout.** Each scene × format gets ONE background without characters: `assets/scenes/<story>/<fmt>/bg_<idx>.png`
(prompt = `background` + `background_suffix`, model `images.yaml.models.asset`). Two-tier G1:
(1) assets, no model — a background with texture (`local_std` ≥ `asset_check.bg_min_local_std`), pose alpha
15–70 % / not touching the edge / ≤ N colours, 6 mouth cells with visible strokes; on failure → regenerate with the reason, at most
`asset_check.max_attempts` times → human queue; (2) frame — a VLM rubric with the gems `style_brief` (no colour count, no
`shading_or_gradient` scoring) on the background (phase 3: on the first frame of each scene after assembly). A background
that the frame tier forces to regenerate goes back through the asset tier before being scored again (rule 2 for images). The asset safety ladder
by type: `styles.gems-cutout.ladders.{background,pose,mouth}`. In phase 2 the video is still
Ken Burns on the background.

### 04 — Voice-over, synthesised ONE SENTENCE at a time

The most important architectural decision in the whole pipeline.

One API call per sentence → write its own WAV → read the duration with `ffprobe` → concatenate.
This gives three things for free: scene cut points exact to the millisecond, the ability to re-render
exactly one failed sentence, and the right to insert controlled silences between scenes.

More important: it **completely decouples the timestamp problem from the TTS provider**.
The best Vietnamese voice — Chirp 3: HD — happens not to return timepoints. Choosing a provider
by timestamp criteria means choosing the wrong voice.

Model: Google Chirp 3: HD, `vi-VN` + `en-US`. Chirp 3: HD **does not accept SSML** — send plain
text per sentence, and insert silences with ffmpeg at concatenation time (see `DECISIONS.md` D-013).

> ⚠️ Limit of 5000 **bytes** per request — Vietnamese is multi-byte, count bytes not characters.
> ⚠️ Google counts SSML tags in the billed character count (only relevant if you switch to a voice with SSML).
> ⚠️ Chirp 3 limits 200 requests/minute.

**Multiple voices (D-033).** The narrator has one fixed voice (`voice.yaml: narrator`). A character with
dialogue is assigned a voice from `cast_pool` by `produce/casting.py`: gender (hard constraint), timbre preferred by
age/personality, rate = 1 + age + Σpersonality (+ emotion per line), clamped by `rate_clamp`. The result
`assets/voice/<slug>/cast.json` is shared by every episode. One request per sentence with the speaker's voice;
each WAV has a `.json` sidecar (text, voice, rate) — if it matches, no call is made again. A change of speaker inserts
`pauses.between_lines`.

### 05 — Word-level alignment by local forced alignment

WhisperX on the concatenated audio file, checked against the text we already have. Since the
content is known in advance, this is an alignment problem rather than a recognition one. Runs on CPU, free,
and independent of any provider.

Output `.ass`, not `.srt` — font, outline and vertical margin must be adjustable for the 9:16 frame.
Font: **Be Vietnam Pro**. Try `Nghiêng ngả tựa hồ` before settling, many fonts break stacked diacritics.

### 06 — Assemble the video with a single filter_complex

Use ffmpeg directly via `subprocess`, **not MoviePy**. MoviePy is readable but
pushes every frame through Python and NumPy; with 20 still images at 1080×1920 it is 5–20 times
slower. At 90 videos/month that is the difference between minutes and hours per batch.

```
[0:v]scale=4320:-2,format=yuv444p,zoompan=z='min(zoom+0.0005,1.15)':d=250:s=1080x1920:fps=25,setsar=1
[music][voice]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400
loudnorm=I=-16:TP=-1.5:LRA=11
```

- **The default Ken Burns engine is `perspective` (D-028, 2026-09-21).** One image → `loop`
  out to enough frames, `perspective=…:eval=frame` cuts the window `[X, X+W/z] × [Y, Y+H/z]` using
  **real** coordinates directly on the 1080×1920 image, then interpolates cubically — there is no quantisation step, so
  no prescale is needed. Measured with `scripts/measure_jitter.py` (12 s scene, pan ~0.27 px/frame,
  jitter = std of the residual after a quadratic fit ×√12):

  | engine | prescale | format | preset | jitter step (px) | time/12 s scene |
  |---|---|---|---|---|---|
  | zoompan | 4320 | yuv444p | medium | 0.33 | 31.3 s (filter 31.0 — x264 negligible) |
  | zoompan | 4320 | yuv444p | veryfast | 0.32 | 31.3 s |
  | perspective | — | yuv444p | medium | 0.16 | 9.1 s (filter 8.3) |
  | perspective | — | yuv444p | veryfast | 0.15 | 8.9 s |
  | perspective | — | yuv420p | medium | 0.16 | 5.7 s |
  | perspective | 2160 | yuv444p | medium | 0.16 | 29.2 s (perspective is single-threaded, 4× the pixels) |

  Conclusion: the time sits in zoompan (single-threaded, sweeping 4320×7680 every frame), not in x264
  → changing `-preset` is pointless, keep `medium`. perspective is 3.4× faster and jitters half as much. Keep
  `yuv444p` before perspective (3 s more per scene) so the edges of flat colour areas are not chroma-sampled
  twice. A whole 8-scene/126 s stub story: 120 s total (before: ~295 s for 100 s).

  **Line quality (B11, 2026-09-21, `scripts/compare_engines.py`).** The test image has 1–3 px ink strokes, 1 px
  diagonal hatching 6 px apart, Be Vietnam Pro text at 22–48 px, flat spot-colour areas; one mid-scene frame is compared with
  a 4× lanczos reference. `mid_gray` below the reference = aliasing, above = blur:

  | engine | edge_grad (full frame / 1 px hatching) | mid_gray % (full frame / 1 px hatching) | filter 12 s |
  |---|---|---|---|
  | 4× lanczos reference | 111.9 / 112.4 | 82.0 / 58.4 | — |
  | perspective (default) | 103.5 / 98.9 | 79.7 / **47.4** | 11 s |
  | perspective + `perspective_prescale_width: 1620` | 104.8 / 100.2 | 81.5 / 57.5 | 21 s |
  | zoompan 4320 + yuv444p | 105.8 / 107.2 | 82.2 / 60.1 | 33 s |

  Text and strokes ≥ 2 px: the three variants cannot be told apart by eye at 3×. Hard **1 px** strokes (diagonal hatching):
  perspective has no prefilter so it shows slight "grain breakup", visible only at 3× zoom; upscaling 1.5× with lanczos
  first fixes it (equal to zoompan), at 2× the time but still 1.5× faster than zoompan. Gemini 1K images
  come with anti-aliased strokes already, so the hard 1 px case is the worst case; the default stays without prescale, turn on
  `perspective_prescale_width: 1620` in `style.yaml` if real images show it is needed.
- The `zoompan` engine is kept for comparison (`ken_burns.engine: zoompan`). With it: scale the image
  up very large **before** it enters `zoompan`, so `d` can be high. The jitter comes from integer rounding,
  not from a lack of frames. The scale-up width is in `style.yaml` → `ken_burns.prescale_width`.
- **`format=yuv444p` right before `zoompan`.** With a format that has chroma subsampling
  (yuv420p — what ffmpeg will negotiate on its own since the output is yuv420p), zoompan forces x, y to
  even numbers so the jitter step doubles. Measured 2026-09-16 on a 12 s zoom-out scene, pan 0.65 px/frame:

  | prescale | format into zoompan | jitter step (px) | time/scene |
  |---|---|---|---|
  | 4320 | yuv420p (default) | 0.50 | 17 s |
  | 4320 | yuv444p | 0.25 | 33 s |
  | 8000 | yuv420p | 0.27 | 51 s |
  | 6000 | yuv444p | 0.18 | 61 s |
  | 8000 | yuv444p | 0.135 | 99 s |

  Jitter step = 1 source px mapped to the output = `1080 / (prescale / zoom)`. Time is proportional
  to the number of source pixels; yuv444p costs twice yuv420p because chroma is at full resolution.
- Zoom amplitude **1.0→1.15**, not 1.3 — the reason is in `docs/05-ART-DIRECTION.md`.
- Alternate the zoom direction and the pan direction between scenes, otherwise a 20-scene video feels mechanical.
- `loudnorm=I=-16` is YouTube's normalisation standard; if we hit it ourselves YouTube does not reduce the gain.
  Run **two passes**: the measuring pass is a separate ffmpeg command with only the audio branch
  (`print_format=json`, `-f null`), the build pass puts `measured_I/TP/LRA/thresh` + `offset`
  + `linear=true` into the main filter_complex. A single (dynamic) pass only gets near −16 and the gain
  varies by segment; the test `test_two_pass_loudnorm_hits_target` re-measures with `ebur128`:
  I within ±0.5 LU, TP ≤ −1.5. The measurements are saved in `render_log.loudnorm`.

**gems-cutout (D-035).** Each scene is ONE ffmpeg command, ONE `filter_complex` (the graph is written to a file: `-/filter_complex` with ffmpeg ≥ 7, `-filter_complex_script` with older versions — `media.filter_script_args`):
colour canvas = frame × `animate.yaml canvas_scale` → background covers the canvas → each character (RGBA sprite prescaled with Pillow
per `layout.height`, placed by `layout.x/baseline`, flipped if facing left) with `overlay=x='…':y='…':eval=frame` following the
`motion` preset (`idle`/`bob`/`enter_*`/`exit_*`/`lean`(rotate)/`shake`/`hop`; default: speaking `bob`, otherwise
`idle`) → mouth sprite `enable='gte(t,s)*lt(t,e)+…'` (half-open, no overlapping frame at the boundary) following `mouth_cues.json` (Rhubarb `--recognizer phonetic` on the WAV
of each dialogue line, mapped by `viseme_map`; with no binary → stub A/B/C every 0.15 s; for a rotating character the mouth overlay comes before `rotate` so the mouth turns with the body) → `perspective` camera (`hold`,
`push_in`, `pull_out`, `pan_left`, `pan_right`; default alternates push/pull) on the canvas, the near/far layers shifted by an extra
−(parallax−1)·offset when panning → scale to the frame → yuv420p. The video of scene k lasts `ScenePlan.video_len_s`, starting at
`span.start_s − xfade/2` (k>0) — the same table as xfade. `workers` scenes are assembled in parallel. The final step: `assemble`
with `scene_videos=True` — `trim/setpts/fps` replace Ken Burns, the rest (xfade, subtitles, ducking, loudnorm) as
before. Assembled-frame tier of G1: the MIDDLE frame of each scene (a character with `enter_*` is not yet in frame at t=0), once per format with
the first language, not regenerated — failure goes to the human queue.

### 07 — Publish, then record the identifier

YouTube: OAuth refresh token, upload **Private** → wait for Checks → publish if clean.
TikTok: stops at the confirmation queue (see `docs/03-COMPLIANCE.md`).

The one thing not to forget: **write `platform_video_id` to the DB the moment of publishing**.
Without it the analytics layer cannot join the numbers back to the script that generated
them, and the whole feedback loop breaks.

## 3. Chosen providers

| Item | Choice | Why |
|---|---|---|
| TTS | Google Chirp 3: HD | Best `vi-VN` voice; 1 million characters/month free; clear commercial rights (no SSML — D-013) |
| Timestamps | Local WhisperX | Decouples the problem from the TTS provider |
| Pictures | Gemini 3.1 Flash Image | The only model line where character consistency is a **named API parameter**, not a prompt trick |
| Character sheet | Gemini 3 Pro Image | 5 character refs + 3 style refs |
| Music | Pixabay API | Free, a real API, no attribution needed, monetisation allowed |
| Video assembly | ffmpeg directly | 5–20 times faster than MoviePy |

**Ruled out:** ElevenLabs (Vietnamese only runs on the Flash model, the least expressive),
Amazon Polly (no Vietnamese voice at all), viXTTS and F5-TTS-ViVoice (non-commercial
licence — a legal dead end, not a cost question), self-hosted GPU
(7–75 times more expensive at this volume), Midjourney (no official API yet).

## 4. Data model

```sql
-- production core
stories        id, slug, title_vi, title_en, source_note,
               style_key, spot_color, series_key, target_age_tier,
               status, created_at
scenes         id, story_id, idx, text_vi, text_en,
               image_prompt, char_refs[], image_path
characters     id, story_id, name, ref_paths[]
renders        id, story_id, lang, duration_s, path,
               style_key, render_log, created_at

-- distribution
publications   id, render_id, platform, platform_video_id,
               published_at, caption, hashtags[],
               made_for_kids, is_aigc, contains_synthetic_media, status

-- observation
metrics_daily  publication_id, date, views, watch_minutes,
               avg_view_pct, impressions, ctr,
               likes, comments, shares, subs_gained
               UNIQUE (publication_id, date)
retention      publication_id, ratio_bucket, watch_ratio
tiktok_snap    publication_id, captured_at, view_count,
               like_count, comment_count, share_count

-- trends and advisor
trend_raw      id, source, region, category, captured_at, payload jsonb
trend_scores   topic, date, growth, fit, saturation, channel_match, score
findings       id, date, rule_key, publication_id,
               severity, action_text, resolved_at

-- compliance
policy_sources id, name, url, kind, last_hash, last_seen_at, needs_headless
policy_alerts  id, source_id, detected_at, diff_summary,
               reviewed_by, reviewed_at, decision
rulesets       version, effective_from, rules jsonb, note, approved_at
screenings     id, story_id, lang, gate, ruleset_version,
               model_version, verdict, scores jsonb,
               blocked_by[], attempt, created_at
rewrites       id, screening_id, scene_id, level,
               text_before, text_after, rule_id, attempt, accepted
enforcement    publication_id, checked_at, upload_status,
               rejection_reason, yt_rating, blocked_regions[], tiktok_status

-- infrastructure
jobs           worker queue (migrations/002)
rate_limits    key, next_at — TTS rate limit shared across workers (migrations/003);
               with no DB it falls back to a per-process limiter
```

The key that links everything is `publication_id`. Without it every number becomes an orphan.

## 5. Source layout

```
storyforge/
├── ingest/       script_parser.py, translate.py
├── produce/      chars.py, images.py, voice.py, align.py, assemble.py
├── comply/       watcher.py, ruleset.py, rewriter.py,
│                 gate_script.py, gate_image.py, gate_upload.py,
│                 tales.py, ip_check.py
├── animate/      split.py, rig.py, lipsync.py, compose.py   # phase 2
├── publish/      youtube.py, tiktok.py
├── observe/      yt_reporting.py, yt_analytics.py, tiktok_poll.py,
│                 enforcement.py, trends.py
├── advise/       rules.py, score.py, report.py
└── core/         db.py, queue.py, config.py, retry.py
```

## 6. Schedule (systemd timers, Vietnam time)

| Time | Job | Note |
|---|---|---|
| 02:00 | `observe.yt_reporting` | download CSV, 3 retries |
| 03:00 | `observe.yt_analytics` | retention curve |
| 03:30 | `observe.tiktok_poll` | snapshot for computing deltas |
| 04:00 | `observe.trends` | multi-region scan |
| 05:00 | `advise.rules` | generate `findings` |
| 06:00 | `advise.report` | send the morning report |
| 07:00 | `comply.watcher` | RSS + diff, opens items for review |
| continuous | `produce.worker` | drains the queue, through G0/G1/G2 |
| continuous | `observe.enforcement` | G3 poll on videos in their first 7 days |

Use systemd timers instead of cron because we need structured logs, a clear failure state, and
the ability to re-run a single job.

## 7. Cost

Assumes 45 stories/month, ~3,500 characters of narration per language, 15 pictures per story.
Pictures are shared by both versions → 45 stories yield **90 published videos**.

| Item | Volume | USD/month |
|---|---|---|
| TTS Chirp 3: HD | 315,000 characters | **0.00** (within the free quota) |
| WhisperX | 90 files, local CPU | **0.00** |
| Gemini 3.1 Flash Image pictures, batch | 675 images | **22.63** |
| Gemini 3 Pro Image character sheets | ~20 2K images | **2.68** |
| Moderation and rewriting | 90 videos | **2.70** |
| Pixabay music → Uppbeat if needed | — | **0.00 – 7.99** |
| ffmpeg video assembly | 90 builds | **0.00** |
| VPS 4 vCPU / 8GB | continuous | **12.00 – 20.00** |
| **Total** | **90 videos** | **40.01 – 56.00** |

About **0.48 USD per published video**. Cost is not this project's constraint —
audit, policy and content quality are.

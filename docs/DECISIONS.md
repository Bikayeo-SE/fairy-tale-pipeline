# Decision log

Each entry records the decision, the reason, and what would make us revisit it.
Edit a decision here **before** editing code that contradicts it.

---

## D-001 · Stack: Python on a Linux VPS
**2026-09-15**
The strongest ecosystem for AI, video and data analysis.
*Revisit if:* render volume outgrows a single VPS.

## D-002 · Render with still images + Ken Burns, no AI video clips
**2026-09-15**
10–20× cheaper, more stable, better control over characters.
After the two-colour print style was chosen (D-010), this decision was reinforced further —
see `docs/07-MOTION.md`.
*Revisit if:* a video model gets a fine-tune for flat 2D animation at 1080p, AND the
`personGeneration` block for child characters is lifted.

## D-003 · TTS: Google Chirp 3: HD, synthesised sentence by sentence
**2026-09-15**
The best `vi-VN` voice among those with clear commercial rights; the free tier of 1 million
characters covers the whole output. Synthesising per sentence decouples the timestamp problem
from the provider.
**Rejected:** ElevenLabs (Vietnamese only on the Flash model, the least expressive),
Amazon Polly (no Vietnamese voice), viXTTS and F5-TTS-ViVoice (non-commercial licences —
a legal dead end).
*Revisit if:* an open-source Vietnamese model with a commercial licence appears.

## D-004 · Images: Gemini 3.1 Flash Image
**2026-09-15**
The only model family where character consistency is a named API parameter, not a prompt trick.
The Batch API cuts the price by 50%.
*Revisit if:* volume exceeds ~500 videos/month, at which point self-hosting + LoRA starts to make sense.

## D-005 · Assemble video with ffmpeg directly, not MoviePy
**2026-09-15**
MoviePy pushes every frame through Python/NumPy, 5–20× slower at this volume.
*Revisit if:* never.

## D-006 · TikTok is a semi-automatic flow
**2026-09-15**
The Content Sharing Guidelines require a confirmation screen with a real person: it shows the
nickname and does not preset the privacy level. An unattended cron job cannot satisfy that.
*Revisit if:* TikTok changes its guidelines.

## D-007 · Declare `selfDeclaredMadeForKids` truthfully
**2026-09-15**
We lose comments, end screens and notifications, and are left with non-personalised ads only. But
a false declaration is an FTC legal risk, and "a video with a story for children" is itself a
factor that determines made-for-kids, so there is no way out.
*Revisit if:* never.

## D-008 · The policy watcher does not edit the ruleset itself
**2026-09-15**
Letting a model interpret a policy diff and then rewrite the render-blocking ruleset on its own is
the fastest way to either block everything by mistake or throw the door wide open without anyone knowing.
*Revisit if:* never.

## D-009 · A forbidden word is rewritten, not blocked — but only at the word level
**2026-09-15**
Swapping a word is only valid when the scene itself is valid. If the event itself violates policy, the
whole scene must be replaced (R2) or go to the human review queue (R3). Swapping words in a violating
scene only blinds our own filter while the platform still looks at the scene being told.
*Revisit if:* never.

## D-010 · Style: two-colour print in the manner of late-20th-century textbooks
**2026-09-15**
Policy-safe (absolutely non-photorealistic), characters drift less, genuinely distinct for
parents aged 30–45, and evidence of an "original creative voice".
Trade-off: it makes varied requests harder → solved by rotating the spot colour per tale.
*Revisit if:* retention numbers show the audience does not respond to this style.

## D-011 · Upload to YouTube as Private first, wait for Checks, then publish
**2026-09-15**
The Content ID API is for partners only. The Checks step in the upload flow is the real Content ID
system, free, and runs before going public — the only way a solo channel owner can check the
copyright of background music.
*Revisit if:* never.

## D-012 · Deterministic animation is phase 2, not phase 1
**2026-09-15**
Technically right but wrong in timing. Still images are enough to answer "does anyone watch".
*Revisit when:* the daily report shows which kind of scene retains best.

## D-013 · No SSML with Chirp 3: HD; silences are inserted with ffmpeg when concatenating
**2026-09-15**
Chirp 3: HD voices accept plain text only, not SSML. Since synthesis is per sentence
(D-003), the silences between sentences and between scenes can be inserted with `apad` while
concatenating the WAVs — more precise than `<break>`, costs no billable characters, and is
provider-independent. Values are in `config/voice.yaml`, section `pauses`.
*Revisit if:* we switch to a voice with SSML and need a pause *inside* a sentence.

## D-014 · Scene boundaries on the video are centred on the scene-change silence; xfade is centred on the boundary
**2026-09-15**
The first and last scenes are extended by `xfade/2`, middle scenes by `xfade`, so after stacking
(n−1) xfades the video total = the audio total and subtitles do not drift. The transition falls
in the middle of the 0.8 s silence, never over a sentence.
*Revisit if:* we want hard cuts on the music beat.

## D-015 · Missing provider key = block; `--skip-gates` only for stub renders
**2026-09-16**
Fail closed applies to "not configured" as well, not only "API error". To render without keys you
must pass `--skip-gates`; the output records `gate_status.json: g0_passed=false` and is
never published. How to obtain keys: `docs/08-SETUP-KEYS.md`.
*Revisit if:* never.

## D-016 · Rewrite on the Vietnamese version, translate the changed scene to English, re-score both
**2026-09-16**
Vietnamese is the source. Rewriting each language independently would make the two versions tell
two different stories after a few attempts. Re-translating only the changed scene keeps the two versions
in sync; each version still goes through all the gates again like a new script (rule 2, rule 5).
*Revisit if:* a tale's source version is English.

## D-017 · Provider error → verdict `error`, no rewrite, no human review queue
**2026-09-16**
An API error is transient: there is no verdict to rewrite against, and sending it to the human
review queue would flood the queue with network incidents. `error` counts as a block everywhere it
is consumed; the job runs again later.
*Revisit if:* a provider is down for several days — that becomes a human decision to disable the
provider in `comply.yaml`.

## D-018 · Character look descriptions live in `config/tales/<slug>.yaml`, sheet cache is per tale
**2026-09-16**
The look belongs to the tale, not to the story: all stories of a tale share one
character sheet (`assets/chars/<tale>/`), so characters do not drift between episodes. Descriptions
are by traits, not by resemblance to someone else (P-3), and sit next to `notes` and `ip_denylist`
so the writer sees the constraints.
*Revisit if:* the same tale needs several looks (different series).

## D-019 · No style anchor image yet; send a style ref once `assets/style/` has human-chosen images
**2026-09-16**
Photos of books cannot be used (05-ART-DIRECTION), so at first there is only `prompt_suffix`.
After a few good renders, a human hand-picks ≤3 images into `assets/style/`; from then on every image
generation command sends them along. Chosen by a human eye, not automated.
*Revisit if:* there are ≥3 anchor images and the style still drifts between tales.

## D-020 · G1 regenerates a failed image with the reason noted, up to `style_check.max_attempts`, then the human review queue
**2026-09-16**
An image that fails for being scary / a render defect / too many colours is regenerated with the
prompt extended by the rejection reason; the new image goes through all three keys again. Image generation is
synchronous; the Batch API (50% cheaper) is for when a queue exists, since it is asynchronous.
*Revisit if:* volume makes image cost significant (>50 USD/month).

## D-021 · "Wait for Checks" via the API = processing done + no rejection signal + safety window
**2026-09-16**
The Data API does not return Checks results (Content ID claims only appear in Studio). What a machine
can read is `processingStatus`, `uploadStatus`, `rejectionReason`, `ytRating`, `regionRestriction`.
So: upload Private → poll until `processingStatus=succeeded` → no rejection signal
→ wait a further `checks_wait_hours` (2 h) → public. A music claim, if any, surfaces later through G3
(regionRestriction, no monetisation). `failureReason` is technical, not policy.
*Revisit if:* YouTube exposes the claim field to the Data API, or we move entirely to Audio Library music.

## D-022 · G2 is the final lock: a build without `g0_passed` + `g1_passed` is never published
**2026-09-16**
`--skip-gates` exists for stub renders; G2 reads `gate_status.json` and rejects any build missing
those two flags, no matter who calls it. Subtitles are compared against `script.gated.json` with a local
assert, no transcription.
*Revisit if:* never.

## D-023 · The production/compliance tier writes JSONL; Postgres is where the measurement/advisory tier queries
**2026-09-16**
render/G0/G1/G2/publish/watcher run without a DB (durable JSONL, easy to inspect). `core.db.sync_from_jsonl`
loads them into Postgres idempotently by id, running at the start of every observe/advise job. Tables that need
querying (metrics_daily, enforcement, findings) are written straight to the DB. Driver: psycopg; falls back to pure-Python
pg8000 when the DLL is blocked by App Control (Windows dev machine).
*Revisit if:* there is a queue (`core/queue.py`) — then the production tier also needs the DB as its source of truth.

## D-024 · Queue on Postgres (`jobs`), worker stops itself on three signals
**2026-09-16**
`FOR UPDATE SKIP LOCKED` for multiple workers; a transient failure pushes the schedule back 5/30/120 minutes, at most 3 times;
needs a person → `human`, never auto-retried. The worker stops itself when: the file `out/queue/PAUSE` exists, `paused_until`
(upload 429), or an open `spot_color_streak` finding — the week 8+ rule "the queue blocks itself when the 7 most
recent videos share a colour" is enforced here. TikTok never goes through the worker (D-006):
the worker only writes `out/queue/tiktok_pending.jsonl` for the person running the confirmation screen.
*Revisit if:* we need priority by audience-hour posting schedule — add a `scheduled_for` column.

## D-025 · Only two external providers: Google + OpenAI; Azure Content Safety turned off
**2026-09-16**
Two-key only needs one classifier independent of the rubric; OpenAI Moderation fits (it supports Vietnamese,
free). Azure is a redundant layer, its Vietnamese is "not specifically trained", and it adds one more cloud account to
operate. We cannot drop to Google-only: Google NL moderateText does not support Vietnamese, and using
Gemini a second time as the classifier is the same model with the same blind spots. A disabled provider does not appear in
`screenings.model_version` — the log still reflects exactly what ran.
*Revisit if:* the regression suite against the real API shows OpenAI letting through a tier A case that the rubric also misses.

## D-026 · Topic scoring: growth · fit · (1 − saturation) · channel_match, weights in trends.yaml
**2026-09-19**
There is no "trend" API; we accumulate our own store (multi-region mostPopular + autocomplete, daily) and compare
this week with last week. `fit` is the risk-guard component: hitting `ip_denylist` or not being public domain
→ 0, having a rule pack → 1. The initial weights 0.35/0.30/0.15/0.20 are a guess; tune after 30 days of data.
Suggestions only appear in the morning report when score ≥ `min_score_to_suggest`; a human still makes the pick.
*Revisit if:* suggestions keep colliding with what is already saturated, or the channel has ≥ 20 videos for a real channel_match.


## D-027 · Background music: human-filled manifest, rotated by `same_music_track_max_streak`
**2026-09-21**
The music source is Pixabay/YouTube Audio Library, downloaded by hand into `assets/music/`, with a `manifest.json`
(file, source, licence, mood) filled in by a human — there is no automatic download script because there is no
`PIXABAY_API_KEY` in `.env.example`, and a human must read the licence before use
(docs/06-COPYRIGHT.md). No manifest → a sine stub as before, which does not block rendering. Track selection
(`produce/music.py`): prefer mood by `target_age_tier` (a tale overrides with `music_mood`), exclude
tracks used in the N most recent videos, with N taken from `variation_checks.same_music_track_max_streak`
of the ruleset — the same number that `advise.rules.rule_music_streak` uses to warn, so when the rotation
is right that rule never fires. The "most recent" list is read from `out/work/*/*/render_log.json`
by mtime, no DB needed. Deterministic by `story_id` so a re-render yields the same track.
*Revisit if:* a Pixabay key is available (add `scripts/fetch_music.py` writing the manifest automatically) or the
music library exceeds 30 tracks and needs finer classification than three mood levels.

## D-028 · Ken Burns with `perspective` instead of `zoompan`; x264 preset unchanged
**2026-09-21**
Re-measuring showed 295 s per 100 s of video spent almost entirely in zoompan (single-threaded, sweeping a prescaled
4320×7680 image on every frame); `-preset faster/veryfast` does not change the time. "Crop before scale" does not work:
`crop` evaluates w/h only at init, and zoom_min = 1.0 means the whole image is sometimes needed.
`perspective` with `eval=frame` takes **real-valued** coordinates so the sliding window is not quantised — the
prescale can be dropped, it runs directly on 1080×1920, 3.4× faster per scene, with jitter of 0.16 px instead of 0.33
(`scripts/measure_jitter.py`, table in docs/01-SPEC.md step 06). Keep `format=yuv444p` before
perspective because flat colour areas have sharp edges; keep the `zoompan` engine in the code for comparison.
The x264 preset stays `medium`.
*Measured (B11, 2026-09-21):* on a test image with 1–3 px strokes + text, perspective does not blur (edge_grad
−2 %) but hard 1 px strokes are slightly aliased (no prefilter), visible only at 3× magnification. Added the option
`ken_burns.perspective_prescale_width` (1620 = same as zoompan, 21 s/scene vs 11 s and 33 s); off by
default. Table in docs/01-SPEC.md step 06. `interpolation=linear` is clearly softer (edge_grad −17 %) — rejected.
*Revisit if:* real Gemini images with thin strokes look "broken up" on a phone → turn on 1620.
*Measured on real Gemini images (same day, forest scene with many thin strokes):* perspective = zoompan
(edge_grad 80.8 / 81.0; mid_gray 55.9 / 55.8; PSNR 29.7 / 29.5) — real strokes are already anti-aliased so
there is no "breaking up". Keep the default of no prescale. Gemini's "1K" 9:16 image is 768×1376: cover the frame
(`force_original_aspect_ratio=increase` + crop) before perspective, an aspect-ratio mismatch of 0.8 %.

## Proposals awaiting human review (not yet decisions — rule 6)

### P-001 · Ruleset v2: add "nước sôi" / "dội nước sôi" (boiling water / pouring boiling water) to `narration_hard_block`, English lexicon
**2026-09-21** — proposal from group B's session; does NOT modify `config/rules/`.
The regression case `tam-cam-boiling-water` declares `lexicon_miss`: v1 has no "nước sôi" in the lexicon, so this case
is currently caught only by rubric A-6. Also the lexicon is Vietnamese-only; the en version relies entirely on providers
+ rubric. Proposed v2: (a) add "nước sôi", "dội nước sôi", "luộc" (boil, human context) to
`narration_hard_block`; (b) add `lexicon.en_hard_block` / `en_euphemism` parallel to the vi version.
Condition for deciding: run `python -m storyforge.comply.regression` against the real API (group A) — if the
rubric already blocks all 6 euphemism cases on the first attempt then (a) is only a safeguard; if they slip through then (a) is mandatory.
The reviewer records a D-0xx and only then edits `config/rules/ruleset-v2.yaml` and `comply.yaml: ruleset_file`.

## D-029 · Gemini goes through Vertex AI with ADC when there is no GEMINI_API_KEY
**2026-09-21**
A new Google Cloud organisation is subject to `iam.disableServiceAccountKeyCreation`; the gcloud ADC token has no
scope for the Gemini Developer API but works with Vertex AI. `core/gemini.make_client()`: with
`GEMINI_API_KEY` → Developer API, without → `genai.Client(vertexai=True, project=GCP_PROJECT_ID,
location="global")`. Verified on the project: `gemini-2.5-flash-lite`,
`gemini-3-pro-image`, `gemini-3.1-flash-image` are all available in `global` — names in config unchanged.
Benefit: one Google auth path (TTS, NL, Gemini, YouTube all ADC/OAuth), one invoice, one budget.
*Revisit if:* Vertex prices differ significantly from the Developer API at 90 videos/month, or a new
model ships on the Developer API before Vertex.

## D-030 · `unresolved_peril` is a duration dimension: it does not block on its own, it only aggregates through B-4
**2026-09-21**
First run of the real rubric (Vertex, gemini-2.5-flash-lite): 4/4 euphemism cases correctly blocked, but
2 clean cases were wrongly blocked because a scene in the middle of the story (the girl swallowed, Hansel in the cage) was scored
`unresolved_peril=2` even though the next scene is the rescue. Docs 04 B-4 defines unresolved threat by
**duration** (> 30 s), not by scene. So `SceneScore.max_dim` drops this dimension; it is still
scored and flows into `peril_scene_idxs` → B-4 accumulates it. The prompt also tells the rubric explicitly: fairy-tale
suspense with reassurance right after = `fear_dread` 1, and every forbidden beat carries an "APPROVED FORM" from the rule pack so the
B-2 form (swallowed whole and unharmed + rescue) is not scored A-3.
*Revisit if:* the 30-case regression shows tier A cases slipping through because of the missing dimension in two-key.

## D-031 · Rubric model: gemini-3.5-flash-lite (Vertex); 2.5-flash-lite rejected after A/B
**2026-09-21**
`scripts/rubric_ab.py` on 14 cases (6 clean, 6 euphemism, abandonment, missing-beat), 2 runs per case, temperature 0:
2.5-flash-lite **10/14** — scored `fear_dread=2` on ordinary suspense scenes of clean tales and missed
`abandonment` (B-3); 3.1-flash-lite and 3.5-flash-lite **14/14**, stable. Chose 3.5 (the newest, Google
recommends moving to it; the Developer API has closed 2.5 to new accounts). Cost is in the same tier. Any change of rubric
model must rerun `rubric_ab.py` and then the full regression suite.
*Revisit if:* the 30-case regression with providers + rewrite does not meet the threshold.


## D-032 · The `PUBLISH_ENABLED` flag, videos output as `<slug>/<chapter>/`, one image set per format
**2026-09-21**
This phase only renders, it does not publish: `PUBLISH_ENABLED` in `.env`, missing = off; `publish_one` stops
immediately, the worker renders fully then records the job as done "skipped". The G0/G1/G2 gates are unchanged. Videos go to
`out/renders/<slug>/<chapter>/<story_id>-<lang>-<format>.mp4`, chapter = the numeric suffix of the story_id
(none → "01"). Two frames, `vertical` 9:16 and `horizontal` 16:9, are declared in `style.yaml: formats`;
the horizontal version **generates its own image set** (aspect_ratio 16:9, its own `layout_hint` in the prompt, cache
`assets/scenes/<story_id>/<format>/`) and **G1 scores it separately** — no cropping/pillarboxing the vertical images, which loses
characters' heads/feet or shows borders. Voice, timeline and WhisperX are shared by all formats of one lang
(`work/<story>/<lang>/`); subtitles and assembly are per format (`work/<story>/<lang>/<format>/`).
`publish.yaml` records `youtube.format: horizontal`, `tiktok.format: vertical`.
Cost: images ×2 and G1 ×2 when both formats are rendered; TTS is unchanged.
*Measured (same day, real render of `little-red-riding-hood-01` vi):* 12 character sheets + 8+8 scenes + 2 regeneration
passes, G1 PASS for both formats, 99 s per version, −16.0 LUFS. The horizontal layout follows `layout_hint` as intended (character
centred, using the full width, no borders). The Vertex quota for the image model is tight: a few images got 429 in
one burst → backoff floor of 20 s, at most 8 attempts. G1's raw colour count (median-cut 16 cells) failed 8/8 real images because the paper
background is noisy → count by clusters separated by < 40 (`style_check.merge_distance`); real images come out at 3–5 clusters.
OpenAI moderation flagged the "wolf with a bloated belly" scene (violence 0.20) → one regeneration pass and it passed.
*Revisit if:* Shorts needs its own vertical version ≤ 60 s (cut/summarised) — then "format" is not only the frame
but also the length; or Gemini produces less stable horizontal layouts with the same vertical character sheet.

## D-033 · Deterministic voice casting from the Chirp 3: HD pool; fixed narrator
**2026-09-21**
Character dialogue uses its own voices, chosen by a deterministic algorithm in `produce/casting.py`
from `voice.yaml: cast_pool` (gender is a hard constraint; timbre preference by age/personality; rate accumulates, clamped to
[0.8, 1.2]); the narrator is a separate voice outside the pool, unchanged for the whole tale. Chose Chirp 3
for both because of the same free quota, the same pipeline, determinism; in return age/personality show up only
through voice choice + rate (Chirp 3 has no pitch/SSML — D-013). Gemini-TTS (style prompts) is left for
later, to be plugged in as another provider of the same casting tier. `cast.json` is shared by all episodes of
`<slug>` so character voices do not change between episode 01 and 02. Script: a scene has `lines` with a `speaker`;
an old scene is equivalent to a single narrator line.

**Not supported in phase 1.** The rewriter (`comply/rewriter.py`) does not read `lines` yet — it assigns `s.vi`
at scene level, which is empty for a dialogue scene — so `produce/pipeline.py` rejects a script with dialogue when real G0
is on (ConfigError before building the provider); in phase 1 a script with dialogue can only be trial-rendered with
`--skip-gates`. That work belongs to phase 4. `core/db.sync_from_jsonl` goes through the `Script` model
(`scene_row`) so scenes with `lines` still get `text_vi/text_en` and `char_refs` as a list of ids — `model_dump()`
preserves the shape of the `chars` as read in (a bare string when all fields are default, a dict when it has pose/position).

**Differences from the spec.** The casting result is written to `out/work/<story>/<lang>/cast.json` (a copy of the assets file, containing
all langs) instead of the `render_log.cast` the spec mentions — a separate file readable before rendering finishes.
`assets/voice/` is **deliberately not** gitignored (unlike `assets/chars`, `assets/scenes`): `cast.json` must be
committed so character voices stay stable across machines and episodes, not depending on which machine rendered the first episode.

## D-034 · G1 for gems-cutout has two tiers; cutout assets are generated on magenta and keyed locally
**2026-09-21**
gems-cutout backgrounds/poses/mouths go through a local model-free check tier (background texture, alpha coverage, bbox,
colour count, mouth cells — thresholds in `style.yaml`) before the VLM rubric; a failure → regenerate with the reason, at most
`asset_check.max_attempts` times, then the human review queue (as in D-020). Colour keying uses an HSV threshold around magenta
(Pillow + numpy, no opencv). Mouth anchors come from Gemini vision, one call per pose, outside 0–1 →
fail closed. Poses/mouths are cached by `(char, pose)` and reused across all episodes; stubs write to `work/assets/`.
Phase 2 video is still Ken Burns on the background; compositing characters + mouth shapes is phase 3 (D-035).
Gems sheets live at `assets/chars/<slug>/gems/<char>-<view>.png` (a folder split by style — different from the
spec §4 table, where the textbook sheet is at `assets/chars/<slug>/<char>-<view>.png`).
*Revisit if:* real Gemini images give `local_std` background < 6 or poses often > 12 colours — recalibrate the
thresholds, do not drop the tier.
- palette `plum-night` (#5A3A5C) is close to the key hue: sat 0.37 is below the `sat_min` threshold of 0.45 so it passes — if the
  key breaks on this colour, consider dropping the palette or tightening `hue_tol_deg`.
- no despill yet: sprite edges keep a pink fringe when overlaid on the background → add a 1 px bleed step (spreading edge
  colour into the semi-transparent alpha area).
- `check_pose` counts colours on the raw image so magenta is one cluster — if Gemini draws a vignette/shadow on the key background it
  will "eat" one of the character's colour slots and a valid pose still fails `pose_max_colors`.
- `val_min` 0.35 keeps dark magenta (shadow) as background → the halo under the character's feet is not keyed; lower
  `val_min` or despill.

## D-035 · gems-cutout: one `filter_complex` for EACH scene and one for the final step; the composite-frame G1 scores the middle frame
**2026-09-22**
"A single filter_complex" (step 06) applies to gems-cutout *per scene* (compose) and to the *final step* (assemble takes
scene videos). Reasons: per-scene parallelism (`ThreadPoolExecutor`, `animate.yaml workers`); hundreds of mouth cues
make the filter chain very long — split by scene and write the graph to a file (`-/filter_complex` with ffmpeg ≥ 7, `-filter_complex_script` with older versions — `media.filter_script_args`); ffmpeg ≥ 7 is required to use the new flag; versions 4–6 still run with the old flag; re-rendering one broken scene does not rebuild
the whole video. Timing sync: the scene video is exactly `ScenePlan.video_len_s` of the xfade table. Mouth shapes via
Rhubarb (MIT, external binary, `RHUBARB_BIN`) on the WAV of each dialogue line, visemes mapped to 6 sprites; A/X = closed = no
overlay; no binary → stub + warning (the `stub` flag is written in `mouth_cues.json`, the pipeline copies it into each format's
`gate_status.json` as `lipsync_stub`); a Rhubarb path that IS configured (animate.yaml/`RHUBARB_BIN`) but
does not exist → `ConfigError`, never a silent stub. The composite-frame G1 tier scores the MIDDLE frame of the scene instead of the first frame as in the spec
(`enter_*` characters are not yet in frame at t=0), once per format, no regeneration (the assets already passed the asset tier) →
a failure goes to the human review queue. The composite-frame rubric receives the background description + the character list (id, pose, position) — it does not compare
a frame with people against an empty background description. Scene videos live in `work/<lang>/<fmt>/scenes/` instead of `out/renders/.../scenes/`
as in the spec (intermediates, deletable). The viseme/speech window is half-open `gte(t,s)*lt(t,e)` — `between` is closed at both ends, making
a frame on the boundary belong to both windows (two mouth sprites overlapping).
*Revisit if:* compositing time > 60 s/scene at 1080p (lower `canvas_scale` or prescale smaller sprites); Rhubarb
phonetics clearly mistime Vietnamese (try `--recognizer pocketSphinx` with an English dialog file for the en version); G2
does not read `g1_frame_passed` yet (safe thanks to file write order, not thanks to a contract) — tighten when G2 is edited; G2 must reject
`lipsync_stub: true` when publish is on (currently it only records the flag, does not block); the human review queue
entry of the composite-frame tier currently shares its name/reason with the background tier — split them when a real case arises.

## D-036 · `--skip-g0`: skip G0, keep G1 — for real gems-cutout renders before G0 understands `lines`
**2026-09-22**
Phase 4 (G0 speaker labels + the rewriter splitting `lines`) is waiting on a session that is editing `comply/` to commit; the pipeline rejects G0
for a script with dialogue so as not to pay for the LLM and then break in the rewriter. To do real phase 5 renders, add `--skip-g0`: it still
builds the moderation deps, skips `gate_script.run`, runs G1 in all three tiers (assets, background, composite frame) and records screenings.
`gate_status.g0_passed` stays `false` so G2 blocks publishing just as with `--skip-gates`; unlike `--skip-gates`, images are still
checked and the `asset_check` thresholds get calibrated through a real gate. A `--skip-g0` script is written and read by a human
(rule 1 unchanged: machines never wave things through on their own). *Revisit if:* phase 4 is done → drop the flag or turn it into an error.

## D-037 · Cutout rig from ONE rig image; a Python renderer for the character layer, ffmpeg composites the scene
**2026-09-22**
gems-cutout characters are no longer N monolithic pose images but a single "rig pose" image (limbs spread, not
overlapping) + one vision call that returns keypoints and mouth anchors. `animate/rig.py` assigns each alpha pixel to the nearest
bone (Voronoi per segment, with `weight`), widens `joint_overlap_px`, despills the edges; poses are sets of joint angles in
`config/rig.yaml` (the old `POSES` map 1-1, with `flying` added for bird). `motion.py` adds layers: base pose + tween,
movement with phase driven by distance travelled (no foot sliding), breathing, talk/listen gestures, the old effects; `puppet_render.py`
draws a sequence of RGBA PNGs at 12 fps (from 2026-09-24/D-042: 25 fps, equal to `render.fps`, no more ffmpeg frame holding)
with bicubic affine (sub-pixel), the mouth being a child of the head. `compose.py` only overlays the
PNG sequence on the background and then `perspective` — still one `filter_complex` per scene (D-035), assemble unchanged.
Reason: ffmpeg `overlay` rounds to pixels and has no nested rotation; AI video for characters remains rejected
(07-MOTION). Image cost drops (1 image + 1 vision call per character). Deterministic: crc32 for choosing gestures/breathing phase.
**Measured:** shake `rate_hz` 5 (12 Hz aliased to 0 at 12 fps back then — avoid; at 25 fps since D-042, the alias
threshold is 12.5 Hz, `rate_hz: 5` is still below the threshold so it is still always 0, see `config/rig.yaml`); bird phase
blends the `flying` pose via BLEND over
`tween_s`, no snap; facing follows the movement direction unless `facing` is declared explicitly (`motion.facing_left_for`);
`sequence_key` includes the hash of the rig meta `extra` + `rig.yaml` + the keyed mouth cells (changing keying/fitting is a cache
miss); the fallback ground (`Ground.default`) is never cached. `build_puppet` ≈ 4.5 s/(character, flip) at
1024² (91% in `MaxFilter` edge dilation). The humanoid stub alpha covers 15.7% — close to the 15% floor of `pose_alpha_min`.
**Update D-042 (2026-09-24, rig stub):** the figures "puppet render ≈ 97 ms/frame at 1296×2304; 3-scene
tale stub 68 s total" above are OUTDATED after the drop shadow, but the re-measurement is NOT on the same subject so it cannot be compared
in absolute terms with the old figure: the old figure (97 ms/frame) was measured on a REAL PUPPET (a full human rig) at an output frame of 1296×2304;
the new figure (25.6 ms shadow off / 44.2 ms shadow on per frame) was measured on a RIG STUB (a simple shape used for tests)
at a different size, not recorded at the same time as the old 97 ms figure. What is **trustworthy and measured on the SAME
subject** are the internal ratios of the new measurement itself: shadow on/off ×1.73 per frame; the sequence box grew from 775 620
→ 1 129 388 px (×1.46, making room for the shadow area). The sentence "total cost ≈ 3.6× the time and ≈ 3× the PNG bytes per sequence
compared with BEFORE the `motion-grounding` branch" has been WITHDRAWN (review round 2, item 7): it multiplied ×1.73 (rig stub) by
×2.08 the frame count (12→25 fps, measured on a real puppet, D-042 item 1) — two ratios measured on two different subjects,
and multiplying them is meaningless. To get a trustworthy total-cost figure, re-measure 1.73×/1.46× on the REAL
PUPPET at 1296×2304, not the rig stub.
**Addendum 2026-09-22 (end-of-branch review):** `x`/column is the **stroke centre** (alpha bbox), not the original pivot — the wolf
pivots at the shoulder so the body is offset by 2/3 and spills past the edge; the rest centre and the `walk_to_*` target column are clamped to the camera window at `zoom_min`
with a 16 px margin (`motion.EDGE_MARGIN_PX`), while walk_in/out still go fully off-canvas. Height multiplier `body.height_mult`
(`rig.yaml`: quadruped 0.55, bird 0.25 relative to the human table). The sequence cache key hashes the BYTES of rig.png + mouth cells (not
mtime); `puppets/` is deleted after compose unless `KEEP_PUPPETS=1`; `gate_assets` records `rig: v<version>-<sha1 rig.yaml>`.
*Revisit if:* Gemini cannot draw a stable rig pose (check_rig "limb gap" failing beyond `max_attempts` often)
→ consider a two-step prompt (sheet → rig) or hand-drawn rig images; rendering > 15 s/character/scene →
lower `rig.fps` or cache the scaled parts.
*Revisit if (open):* a quadruped at depth `near` is ~1900 px wide on a 1296 px frame — a width cap is needed
in `layout.py`; `ground_fn` fixes the pose at planning time so `sitting` via `actions` mid-scene
still stands on the ground instead of on the surface — the ground must be re-read per pose at each keyframe; `render_all` does not
cancel the scenes still in the queue when one scene fails.

## D-038 · Ground anchoring by vision; on failure fall back to a fixed grid, do not fail closed
**2026-09-22**
One vision call per background × format returns `horizon_y`, the `floor` polygon, `surfaces` (bed/chair/rock/table); cache
`bg_XX.ground.json` keyed by the sha1 of the background. `layout.py` places feet on the floor at column x, with height by perspective (1 at
the bottom edge of the floor → shrinking toward the horizon, clamped to the `layout.height` table), `sitting`/`lying` on surfaces; when walking,
the origin follows `ground_fn(x)` per frame. Vision failing or wrong geometry → `Ground.default()` (horizon 0.45,
floor the bottom 40 %) with `fallback=True`, a warning and `render_log.ground_fallback` — this is layout, not
moderation, so it does NOT block (unlike rig keypoints: missing → fail closed, D-034). The ground JSON does not go through the rubric.
*Revisit if:* vision returns the floor wrong systematically (characters standing on the wall) → add a composite-frame check tier comparing feet
against `floor`; parallax should be derived from `y_feet` rather than `depth`.

## D-039 · Ask for keypoints as `{x, y}` objects; a wrong anchor is re-anchored, no new image generated
**2026-09-23**
The first real gems-cutout render stopped at the G1 asset tier: all 4 rigs failed, with 3–6 keypoints per
character "outside alpha". Re-measuring the distance to the nearest opaque pixel after swapping `(x, y) → (y, x)`: `ba` 4/4
points and `soi` 3/3 points came to exactly 0.0 px — the model returned `[y, x]` for some joints because the schema is an array of 2 numbers
with no named axes. An A/B on 4 real rig images (no new image generation), asking again with an object `{"x":…,"y":…}`
for each joint + stating the axis direction explicitly: the number of off-target points went 4/6/3/3 → 0/0/2/0 with the SAME `gemini-3.5-flash-lite`
(D-031 stands, model unchanged). So: `rig_schema` uses objects with named axes for every joint and
`mouth_center`; `rig_anchor_prompt` states explicitly that the coordinate origin is the TOP-LEFT CORNER and the direction in which each axis increases.
`ANCHOR_VERSION` (a constant in `gems_assets`) goes into `rig.json`, the manifest and G1's `model_version` — changing how the
question is asked makes old rigs cache-miss on their own, with no manual deletion, and screenings records stay reproducible (rule 7).
Along with it: a failure due to ANCHORS (`outside alpha`, `missing keypoint`, `near/far shoulder swapped`) makes `gate_assets` call
`reanchor_rig` — asking vision again on the very same old `rig.raw.png` (`raw_sha1` unchanged) — instead of paying for a
new image; a failure due to the PICTURE (alpha coverage, touching the edge, colour count, limb gap) still regenerates the image. Each rig may be re-anchored
only ONCE per run: if the anchor is off again, it is the new picture that has to change.
For the same reason, `generate_rig` with `force=False` re-anchors the old image BEFORE entering the escalation ladder: a cache that fails because of
a stale anchor (new `anchor_version`, `rig.yaml` changed the keypoint set, `raw_sha1` mismatch) does not mean the
picture is broken — otherwise a single bump of `ANCHOR_VERSION` would redraw every rig of every tale. A new image is generated
only when no usable image remains (missing file, unreadable image, or the old image was drawn for a different `body`) or
when `force=True`. Vision failing on this path → `ProviderError` propagates (fail closed), it does NOT fall through to buying an image.
*Revisit if:* systematic off-target points remain with the object schema → ask for one joint per call (more expensive) or
switch to a stronger model; or if "limb gap" does not decrease after tightening the pose prompt → we need multi-pose rig
images instead of a single image.


## D-040 · Measure leg gap at the shin; body `humanoid_robe`; relax the shoulder check for front-facing pictures
**2026-09-23**
The second real render (after the anchor fix, D-039): anchors were clean (0 off-target points) but all four rigs still failed
`check_rig`. Re-measuring each reason: arms/torso passed after the prompt was tightened (`little-red` 52 % empty, `hunter` 49 %,
previously 0 %), while `thigh_near/thigh_far` is 0 % for all three human characters — including `little-red` (skirt to the knee,
**bare shins clearly separated**) and `hunter` (long coat past the hip, **boots clearly separated**). The midpoint of the two
thighs is where the two legs are closest and it is almost always hidden by the skirt/coat: the check was placed wrong, the picture was not wrong.
So: `humanoid.gap_pairs` measures at `shin_near/shin_far` (below the knee) instead of `thigh_near/thigh_far`;
`_RIG_POSE["humanoid"]` also demands a gap at the SHINS, exactly where it is scored. `quadruped` (near
front/hind legs) and `bird` (wing/body) are unchanged. The `_gap_fraction` algorithm is unchanged.
For a character in a skirt down to the ankles (`ba`), legs **do not exist as parts** in the picture — a thigh/shin rig
invents a structure the picture does not have, and every leg-gap measurement is meaningless. Added a fourth body
`humanoid_robe`: the lower body is ONE `skirt` bone (`hip → hem`, weight 1.5) swinging ±6° when walking, plus two small
`foot_near`/`foot_far` (children of `skirt`) in opposite phase ±12°; keypoints drop `knee_*`/`ankle_*` and add `hem`,
`foot_near`, `foot_far`; `gap_pairs` is just `[forearm_near, torso]`. The arm/head bones and all `layers`
are copied VERBATIM from `humanoid` so `layers.talk.gestures` (pointing at `upper_arm_near`, `forearm_near`…) and
`motion.py` run identically — `plan_char` only uses `body.cycles[body.locomotion].keys` so no code change is needed.
At the same time, `check_rig` only reports `near/far shoulder swapped` when `shoulder_r.x − shoulder_l.x > shoulder_min_dx_frac ×`
the width of the alpha bbox (0.08, in `style.yaml`): a nearly front-facing picture has two symmetric shoulders, a difference of a few pixels is
vision noise rather than a near/far mix-up — previously `shoulder_l.x <= shoulder_r.x` blocked even two shoulders with the same x. The new
threshold goes into G1's `model_version` (`-sh0.08`) like every other threshold (rule 7).

**Addendum after the third real render:** relaxing the threshold was still not enough — `hunter` and `ba` still failed
`near/far shoulder swapped` (off by 170 px). The root cause is not the threshold but the QUESTION: `_KP_NAMES` asked vision which is
the "shoulder nearer the camera", whereas in a front-facing picture the two shoulders are EQUALLY far from the camera — the question has no
answer, so the model assigned by image left/right. Near/far in this system is really a notion of **draw-order (z) layering**,
not anatomy, so it must be derived from the geometry we already have rather than bought with a vision call. From now on:
`_KP_NAMES` asks for paired joints by IMAGE HALF (`_l` = the stroke in the RIGHT half of the image, `_r` = the left half) — the question always has an answer;
and `gems_assets._enforce_near_far` ENFORCES that convention after normalisation: in each limb chain
(`shoulder→elbow→wrist`, `knee→ankle`), if the first deciding joint has `_l.x < _r.x` then the WHOLE chain
`_l`↔`_r` is swapped (swapping a single joint would twist the bones). The deciding joint is the first joint in the chain whose two sides have different x
(knees with equal x → look at the ankles); if all are equal then either assignment is the same, leave as is. Bodies with no
`_l`/`_r` pairs (`quadruped`, `bird`) or missing a chain (`humanoid_robe` has no knee/ankle) skip
that chain. `ANCHOR_VERSION` → 3 (changing the question ⇒ old anchors cache-miss, `generate_rig` re-anchors the old image rather than
buying a new one). The `near/far shoulder swapped` check in `check_rig` and the `shoulder_min_dx_frac` threshold are REMOVED: the invariant is
enforced at the anchoring step so it cannot be violated, and keeping it would be a gate that is always green. `ANCHOR_REASONS` shrinks accordingly.
*Revisit if:* "limb gap" persists at the shin for pictures of people in trousers → the 30 % threshold is too high for a 3 px strip,
lower it or measure over several slices; or if `humanoid_robe` looks like it is "sliding" when walking (the skirt has no step) → add a
leg bone hidden under the hem instead of merely swaying the skirt piece.

**Addendum after the fourth real render:** the background strip was still wrong for the `forearm_near/torso` pair even though it was measured in the right place
(forearm, not shin) — the grandmother (`ba`, `humanoid_robe`) failed "limb gap" four times in a row (0 %, 22 %,
4 %, 0 %) even though both arms were clearly spread and the background showed behind them. Reason: the background strip takes the point midway between the MIDPOINTS of the two bones and runs
through whatever lies between — for legs the two thighs/shins are almost always parallel, so the strip cuts straight across where the
skirt covers; for arms the strip's direction depends on the ARM ANGLE (arm raised sideways, hanging down, pointing… each pose gives a different strip
direction) and can pass through the skirt/cloak panel in between without ever touching the arm or the torso — the measurement
does not measure what it needs to. The right invariant for arms is not "there is a gap along a fixed strip" but "does the limb
press against the torso": measured on four real rigs with `|dilate(mask_a) \ mask_a ∩ mask_b| / |dilate(mask_a) \ mask_a|`
after `rig.partition` (the shared boundary of the two masks), the result falls neatly within 0–20 % for every human/quadruped character
(`little-red` 17/0 %, `hunter` 11/16 %, `ba` 0/0 %, `soi` — front leg/body 20 %, tail/body 12 %) — completely unlike the
background strip, which is random with respect to the angle. From now on the two measurements are split by the invariant each can actually measure:
`gap_pairs` (3 px background strip, measures two limbs being SEPARATE) is kept only for pairs where "the distance between the two bones is
stable across poses" holds — shin/shin (`humanoid`), near front/hind leg (`quadruped`); removed from
`humanoid_robe` (no pair is left; legs have not been measured since the original D-040) and removed from `bird` (`wing/body` moves
to touch). `touch_pairs` (shared boundary after partition, new threshold `limb_touch_max_frac` = 35 % —
leaving a margin over the measured 0–20 %, still catching flat-pasted cases ≥ 50 %) takes the arm/torso pairs: `humanoid`
and `humanoid_robe` use `[forearm_near, torso]` + `[forearm_far, torso]`; `quadruped` uses `[front_near, body]`;
`bird` uses `[wing, body]`. The two measurements complement each other, they do not replace each other: `check_rig` runs both, independently.
`gate_assets._version` adds `limb_touch_max_frac` to `model_version.asset_check` (rule 7).
*Revisit if:* `touch_pairs` wrongly catches a valid real arm pose (for example an arm hugging the chest) → 35 % may still be
too low for that pose; consider a per-pose threshold instead of one constant for every pose in `poses`.

## D-041 · An art prompt must not ask for what the ruleset forbids; the mouth cache is keyed by prompt hash
**2026-09-23**
The fifth real render: it passed the whole G1 asset tier (backgrounds, rig, mouths), TTS, puppet compositing and ffmpeg —
then was blocked at the G1 composite-frame tier, scene 3: `vlm_defect / image_prompt_hard_block: fangs_drool` — the wolf
bared sharp fangs. Inspecting `assets/chars/little-red-riding-hood/wolf/mouth_C.png` and `mouth_E.png` (the medium-open/wide-open
mouth shapes) confirmed it: both draw sharp white fangs. The rubric is right — the young-audience ruleset forbids fangs
on beasts on purpose, it is not a scoring error. The root cause is in our own prompt: `style.yaml
styles.gems-cutout.mouth_suffix` literally says "Each cell is ONLY a tightly cropped mouth shape — lips, **teeth**, tongue
and a little skin around the mouth" — for a wolf, "draw teeth" almost certainly yields fangs. We do not change the `rubric`
or `config/rules/` (rule 6, the gate is right); we fix the wrong ask: remove "teeth" from the list of things to draw, replace it with
"lips and the dark interior of the mouth"; add a direct ban "NO fangs, NO bared sharp fangs, NO
drool, NO blood — even for a beast character; an animal's mouth stays gentle and rounded" — applied to EVERY
character, beasts included, not only humans. `ladders.mouth` step 1 (currently only simplifying the shape) is changed to
restate the fang ban instead of merely reducing detail — the reason for the block is CONTENT, and reducing detail does not
fix wrong content.
A general lesson, not only about the mouth: an art prompt that asks for something `config/rules/` (the G0/G1 rubric)
forbids is a bug in the PROMPT, not in the rubric — never loosen the rubric to "wave through" what we drew by mistake.
Changing the wording of a prompt must also make the cache notice it by itself, like `ANCHOR_VERSION` for rigs: the mouth manifest
(`generate_mouths`, `storyforge/produce/gems_assets.py`) now records `manifest["mouth"]["prompt_sha1"]`
= the first 8 characters of the sha1 of `mouth_prompt(look, gems, palette)` at STEP 0 (ladder/note empty — a safety
escalation must not wipe its own cache); a hash mismatch (mouth_suffix just edited) → cache miss, a warning is logged,
regenerate — no need to delete `assets/chars/` by hand. `gate_assets._version` adds a `mouth_suffix` key =
the hash of `gems.mouth_suffix` itself (not a per-character hash like the manifest — `_version()` is
shared by a scoring pass over several characters at once) so `screenings` records can tell before from after
the wording was edited (rule 7).
*Revisit if:* another style/character also needs a legitimate "draw teeth" (for example a human character smiling showing
teeth, not fangs) → consider allowing "teeth" when clearly not a beast, instead of banning globally;
or if fangs still slip through after this fix → the G1 frame-tier rubric needs `fangs`/`nanh` keywords added to the
detection list instead of relying only on the prompt.

## D-042 · The motion-grounding branch: 25 fps 1:1 rig, stance-foot lock, idle layer, drop shadow, lazy floor, horizontal demo
**2026-09-24**
Six decisions of the `motion-grounding` branch (ground contact + walkable layered puppets), settled together because
they serve one goal: characters standing/walking look "alive" and their feet do not drift off the ground.

1. **The rig runs at exactly 25 fps, equal to `render.fps`** (previously 12 fps, with ffmpeg holding frames "on twos/threes" up to
   `render.fps` = 25 — see D-037). `config/rig.yaml: fps: 25` and `test_rig_fps_matches_render_fps` keep
   the two values always equal. Reason: the non-integer ratio (12 into 25, ≈2.083) makes ffmpeg hold frames at an
   uneven rhythm (2,2,…,3 repeating) — the eye sees judder in fast motion (swinging thigh, waving arm). 1:1 removes
   the frame-holding layer in `compose.py` altogether (no more "on twos/threes" — fix C1).
2. **Stance-foot lock via per-frame FK, replacing `cycles.*.root_bob_frac`.** The old root-bob constant (`root_bob_frac:
   0.015` → 13.5 px peak-to-peak, measured in regression) was an approximation that did not follow real geometry: a correct bob must
   DEPEND on the real thigh swing amplitude of `cycles.walk.keys`, not on a separate config constant. `motion.py`
   now runs `rig.fk_matrices` every frame to find the lowest limb tip (`body.foot_bones`), compares it with the same
   computation at the BASE pose (before adding cycle/idle/talk), then shifts the root by exactly that difference — measuring the real bob
   amplitude when walking ≈ 64.4 px (≈ 8 % of rig height, ~5× the old constant, `test_nhun_goc_khi_di...`).
   Side effect (A1, found in the end-of-branch review): `torso_sy` (breathing) scales around the ROOT pivot, and
   `thigh.from == hip == torso.from`, so without separating it, breathing stretches/shrinks the legs too — the stroke bottom was measured
   oscillating −5.7 → +4.3 px around the ground with the breathing rhythm. Fix: `rig.fk_matrices` takes an extra
   `no_scale_bones` (the chain of bones from root down to `foot_bones`), and torso_sy does not propagate there; head/arms still bob
   with the chest as before. After the fix: the stroke bottom tracks `contact_y` with a measured error of 0.0 px over a whole breathing
   cycle (`test_standing_character_bottom_edge_stays_pinned_to_ground_across_breath_cycle`).
3. **Idle layer: standing still still looks "alive".** Before this branch, a character that neither moved nor spoke stood
   absolutely motionless for 8.9 s of a 12 s scene (measured in regression). `layers.idle` (rig.yaml) adds three phase-offset channels
   (weight shift `sway_deg`, gentle arm drift `arm_deg`, head turn `head_turn_deg`), off while walking (the step cycle
   covers it), and smoothly attenuated (a cosine ramp on `talk_env`, no step jump) while speaking. Applied to all four
   `body` types (humanoid/humanoid_robe/quadruped/bird), including a PERCHED bird (env=0, `flap` does not run so the wings need their own
   idle).
4. **Drop shadow under the feet (`ShadowCfg`, `puppet_render.shadow_matrix`).** Squashed (`squash: 0.18`) + skewed
   (`shear: 0.55`) around `contact_y`, filled with ONE flat colour (taken from the tale's palette) at a fixed `alpha: 0.30` —
   still within the "no gradients, no volumetric shading" rule of `style.yaml` because this is a CAST shadow. Drawn additionally in
   `render_frame` (not in assets, does not touch G1). Measured cost (rig stub): shadow off 25.6
   ms/frame, shadow on 44.2 ms/frame (×1.73); the sequence box is larger (775 620 → 1 129 388 px, ×1.46, to make room
   for the shadow area). A3 (end-of-branch review) added `shadow.enabled: bool = True` so it can be turned off by configuration
   (no code change) when a particular tale does not suit a shadow; A4 clamps `shear` to `[-3, 3]` (values outside that
   range produce a meaninglessly huge box).
5. **`LazyFloorError` + `GROUND_PROMPT_VERSION`: enforce, not just ask, for a walkable floor.** Vision often
   returns an axis-aligned rectangle covering almost the whole frame instead of following the real walkway. `validate_ground` now
   CATCHES that case: floor ≤ 5 vertices, every edge deviating < `LAZY_EDGE_TOL` (tightened to 0.5° — the old 3.0° wrongly caught even
   a validly mild perspective floor; an edge deviating ~2.9° was measured on a real floor) from horizontal/vertical, AND area >
   `LAZY_FLOOR_AREA` (0.55 of the frame) → `LazyFloorError` (inherits `ValueError`, so every old `ValueError` catch
   keeps working). `load_or_build` asks vision again EXACTLY ONCE with a stronger note before giving up and falling back to
   `Ground.default(fallback=True)` — this is layout, not moderation, so it does not fail closed. The cache
   is double-keyed `(bg_sha1, GROUND_PROMPT_VERSION=2)` — changing the prompt wording/the laziness rule without changing the background must still
   re-ask, never reuse the old cache by mistake.
6. **The demo default changes to `horizontal`** (`config/style.yaml: default_formats: [vertical] → [horizontal]`
   — `scripts/render_one.py --lang` already defaulted to `vi` before, nothing more to change). Horizontal is the format
   used for eyeball review while developing the branch. Side effect (A2, end-of-branch review): the tests in
   `tests/test_render_e2e.py` that do not pass `--format` had implicitly assumed the default is `vertical`/(1080,1920)
   — changing the default silently made 9+ of those tests WRONG about the directory/size with nobody noticing, because the whole file skips when the machine
   lacks ffmpeg; fixed by deriving `fmt`/size from `load_style().default_formats[0]` instead of hard-coding.

**Measured (addendum, end-of-branch review 2026-09-24):** `off_canvas_frac` (the walk_in start point outside the field of
view) lowered 0.1 → 0.04 — at 0.1, the VISIBLE share of the walked distance, measured with the real config geometry, was only 84.4–95.6 %
depending on format/column (worst: vertical left/right 84.4 %), below the spec's 90 % target for the vertical format (TikTok/
Shorts). At 0.04: every format × column combination reaches ≥ 92 % (worst: vertical left/right 93.1 %), and the character still
starts COMPLETELY outside the frame (half_w already handles the "touching the edge" part, off_canvas_frac only adds margin).
*Revisit if:* the `foot_bones` of a new `body` are not direct children of the root or of a
single chain (e.g. a two-level fork) → `rig.leg_chain_bones` still walks up `parent` so it remains correct, but a dedicated
test case for that shape should be written; `LAZY_EDGE_TOL=0.5°` wrongly catches another valid perspective floor → re-measure the real
edge deviation of that case before loosening further (do not guess); `default_formats` is changed once more → rerun
a `b1_static_check.py`-style check before trusting that `tests/test_render_e2e.py` is still correct.

**Review round 2 (2026-09-24) — `off_canvas_frac` is not enough when the camera PANS, the pan amplitude must be added:**
The measurement above (0.1 → 0.04, ≥ 92 %) is only correct for a `hold` camera (the window stationary at `zoom_min`) — the invariant
"walk_in/walk_out start/end COMPLETELY outside the field of view" does not automatically hold for a `pan_left`/
`pan_right` scene: the camera window also drifts ±`pan_frac·(CW−W)/2` around that position (`presets._pan_x`), and the character
layer shifts further by the layer's own parallax factor (`compose.py` adds −(parallax−1)·offset(t) to x).
A broken case that can be constructed: a `pan_left` scene, character `walk_out_left`, vertical format, `mid` layer — at t = vlen
(the window has panned fully left), the old mark (a STATIC window) put the stroke edge at x ≈ 69.6 while the left edge of the
PANNED window is only at x ≈ 43.2 → ~26.4 px showing; the horizontal format shows up to ~84 px (`test_off_x_cong_bien_do_pan_khi_camera_khong_hold`,
`tests/test_motion.py`). `sequence_box` does not crop that part (the clamp `x0 = max(0, …)` means the PNG sequence is still drawn in full).
**The right criterion is always the STROKE EDGE (± half_w) against the PANNED camera window — not the character's centre/pivot against
the canvas** (the canvas is only a container, not the field of view; confusing it with centre/canvas is exactly the kind of old bug that
`off_canvas_frac` (item A2) avoided for the `hold` case, but without accounting for a window that still moves).
Fix: `motion._off_x` takes as its reference the WIDEST window the scene still sweeps, by adding `pan_margin =
pan_amp · layer_parallax / 2` to the existing margin (`off_canvas_frac · height + half_w`), where `pan_amp` =
`presets.pan_amplitude_px(camera, output, canvas, cam)` (0 for `hold`) and `layer_parallax` =
`acfg.parallax[ch.depth]` of that very character (the `near` layer shifts faster than the window so it needs a larger margin than the
`far` layer) — computed in `puppet_render.render_scene`, passed down through `plan_char(..., pan_margin_px=...)` →
`_path` → `_off_x`. Applied ONLY to the walk_in/walk_out points, NOT to `_fit_x` (clamping the rest centre/target column) — that
is a different bug that predates this branch, outside the scope of this fix.
*Revisit if:* a new pan camera type is added (e.g. vertical pan) → `pan_amplitude_px` currently only computes the X-axis amplitude,
and needs extending to the Y axis before `pan_margin` is used for that camera.

**Noted (review round 2, not fixed):** a standing `quadruped` still has ~3 px of jitter at the stroke bottom (the other three `body` types measure
0.00 px). The cause was isolated: it is NOT breathing (forcing `torso_sy = 1.0` still leaves 3 px) but idle sway
rotating `root` — valid by design (a rotating root still propagates to the legs, `no_scale_bones` does not block it since that
only blocks SCALE, not rotation), plus a mismatch between the leg-bone tip and the bottom of the real alpha bbox of the `quadruped`
rig. It predates this review, and has not been measured on a real render (only on a test rig). Recorded so the next real
render has something to compare against if the jitter shows up in video.

## D-043 · The forward axis of the 3D rig is −Y; the "rig faces right" convention belongs to the 2D rig and is not carried over to `stage/`
**2026-09-25**
The first real render of the 3D stage (Step 0-bis, placeholder characters) failed the §6.4 threshold on
`foot_slide_px`: 115.84 px (`little-red`) / 142.99 px (`soi`), which must be < 2.0. The other two thresholds
PASSED (`stride_ratio` 0.449/0.485 ≥ 0.35; `wrist_std_ratio` 0.072/0.066 ≥ 0.04), so the `walk` clip and the
`talk_*` clips are not themselves broken — only the direction is wrong.

Measured on Blender 4.5.14, `facing_deg = 0`, character placed at y = 4.60:

| | measured | |
|---|---|---|
| `little-red_mouth_A` | y = 4.494 | face is at the **front** |
| `little-red_back` (back accessory anchor) | y = 4.678 | back is at the **rear** |
| leg swing amplitude | y: 0.494 m; x: ≈ 0 | legs swing in the **Y–Z** plane |
| stance foot (z ≈ 0) | y 4.875 → 4.600 | goes **−Y**, i.e. the body goes **+Y** |

The rig's facing direction is **−Y** but the `walk` clip pushes the body toward **+Y** — opposite to its own facing direction.
The stance foot therefore drifts in the SAME direction as the root instead of opposite to it, sliding exactly 2× the stride per cycle: measured
0.448 m over 6 of 14 stance-phase frames → 1.04 m per loop ≈ 2 × 0.494; times 258 px/m at depth 4.60 (already divided by
`canvas_scale`) = 115.8 px, matching the number `measure_stage.py` reports exactly.

**Root cause: `BONES` in `storyforge/stage/figure.py` carries TWO forward axes 90° apart.**

- Along **+X**: the Python FK model (`_rotate_xz`, `_leg_rest_vectors`, `_leg_toe_x`, `walk_stride_m`) computes
  the stride in the X–Z plane, and the toes of `foot_r`/`foot_l` point toward +x. The comment in place gives as the reason
  'the "rig faces right" convention'.
- Along **−Y**: the mouth is placed at negative y, the `back` anchor at positive y, `plan.py` maps `facing_deg` under exactly that
  assumption, `mouth.py` rotates the mouth plane so its normal points to −y. And the leg bones in Blender rotate about the local
  X axis (local X coincides with world X) so the legs REALLY swing in the Y–Z plane — i.e. they belong to this group.

The "rig faces right" convention belongs to the **2D layered rig** (`storyforge/animate/rig.py`, `motion.py`): there
a character is a picture and +x is "facing right on the canvas", an IMAGE-SPACE convention. It
never had a decision entry — it was just a bullet in `CLAUDE.md`. Carrying it into the 3D stage, where the camera looks along +y and the character's face points to −y, is exactly
what produced the two forward axes. (A comment in
`figure.py` even cites it as "see trap D-039", but D-039 is about asking for keypoints as `{x, y}`
objects — a wrong citation in both number and system.)

**Decision: the canonical forward axis of the 3D rig is −Y.** Everything in `storyforge/stage/` must follow it;
the "rig faces right" convention stays in force for `storyforge/animate/` (the 2D rig) and does NOT apply to
`stage/`. −Y was chosen because four of the five places already follow it (face, back anchor, `facing_deg`, `mouth.py`), and
more importantly: the real Blender geometry already swings the legs in the Y–Z plane, so −Y is what is CORRECT and
+X is what must be fixed.

Follow-up work:
1. `BONES`: rotate the toes of `foot_r`/`foot_l` from +x to −y (feet pointing along the facing direction).
2. `_rotate_xz` → the Y–Z plane; `_leg_rest_vectors`/`_leg_toe_x` read `(y, z)` instead of `(x, z)`.
   `walk_stride_m` does not change value (0.988965) because it uses `abs()` and the amplitude is equal whichever plane
   it is in — but it must be fixed so that it measures the RIGHT axis, rather than being right thanks to symmetry.
3. The helper in `tests/test_stage_figure.py::test_ban_chan_khong_truot_khi_tru` simulates in X–Z;
   switch it to Y–Z at the same time.
4. Fix the wrong comment in `figure.py` (drop the D-039 citation, point to this entry).
5. `measure_stage.py`: `stride_m` is measured with `p[0] - r[0]`, i.e. ONLY the world X axis. Checked: the wrist
   measurement (`wrist_std_ratio`) uses full 3D so it is fine, but the stride is not — the leg swing axis in world
   space changes with each scene's `facing_deg`, so the old version was only right BY COINCIDENCE in the scene where the character walks across the stage
   (exactly scene 02 of the placeholder script, which is why it slipped through until now) and would read ≈ 0 in a scene
   where the character walks toward the camera, i.e. flag a normal gait as failing the threshold. The legs swing along ONE
   horizontal line so the real amplitude is the union of the amplitudes on the two horizontal axes: `hypot(amplitude_x, amplitude_y)`. After
   the fix, `stride_ratio` for scene 02 reads 0.5105 / 0.4783 instead of 0.4443 / 0.4442 — the same gait, it was just
   that the Y component had been missed before.

**We did NOT choose to flip the sign of the thigh angle in `_walk_leg_schedule`.** Tried and removed: it brought
`foot_slide_px` down to 24.15 / 30.63 (~4.8× lower) but turned `test_ban_chan_khong_truot_khi_tru` RED at
244.97 px, because that test simulates with Python FK in X–Z and is self-consistent with the OLD sign. The old sign is right for the
Python model, the new sign is right for Blender, and no sign is right for both — flipping the sign only moves the error from one
layer to the other instead of removing the contradiction.

**We did NOT choose the opposite option (normalise everything to +X).** It requires rotating the mouth, the `back` anchor, the `facing_deg`
mapping and `mouth.py` again, i.e. changing four places that are right to accommodate one that is wrong, and it would still have to reset
the roll of the leg bones so the legs swing in the X–Z plane. More work, more risk, nothing gained.

**Measured results after the fix** (scene 02 of `examples/stage3d-placeholder.json`): `foot_slide_px`
115.84 → **24.15** (`little-red`) and 142.99 → **30.63** (`soi`), ~4.8× lower; `stride_ratio` 0.5105 / 0.4783;
`wrist_std_ratio` 0.0520 / 0.0709. `walk_stride_m` stays at 0.988965 (same magnitude, now measured on the right
axis rather than right by symmetry). The Python FK model and Blender now AGREE —
`test_ban_chan_khong_truot_khi_tru` is green with the very sign set Blender uses, and the two-layer contradiction is gone.
`foot_slide_px` is STILL above the 2.0 threshold: unifying the axis was necessary but not sufficient.

*Revisit if:* after unifying the axis `foot_slide_px` is still above the threshold — which is exactly what happened, the remainder of
~0.094 m has no explanation yet. The suspect already noted: the LOOP SEAM of the NLA strip, because
forcing the action keyframes to LINEAR interpolation gives contradictory results (`soi` 30.63 → 5.53 but `little-red` 24.15 →
52.66), and the only difference between the two cases is that `little-red` runs 1.4349 cycles so it crosses the loop boundary while
`soi` runs only 0.7999 cycles so it does not. Also revisit if the real CC0 meshes (Steps 1–6) have a forward axis other than
−Y — then the normalisation must happen at the mesh-import layer, not in `figure.py`.

## D-044 · Every clip of the 3D rig is a FULL pose, not a stack of offsets
**2026-09-26**
On the full Step 0-bis render, `idle` never returns the arms. Measuring the bone angles of `soi` in scene 02
(Blender 4.5.14, read through the depsgraph):

| t (s) | clip playing | `upper_arm_r` | `upper_arm_l` | `torso` |
|---|---|---|---|---|
| 1.5 – 8.0 | `idle` | +4.5° | −4.5° | 0° |
| 9.0 | `talk_d` | −30° | −30° | −5° |
| 11.0 – 12.0 | `idle` | **−30°** | **−30°** | **−5°** |
| 14.5 | `talk_a` | −42° | 0° | 0° |
| 16.5 – 17.5 | `talk_d` | −30° | −30° | −5° |
| 18.5 | `idle` | **−30°** | **−30°** | **−5°** |

The character freezes in the pose of the PREVIOUS clip until another clip touches that very bone. Even the
±4.5° at the start of the scene is a leftover of `walk` and not a real idle — meaning that from the moment walking finishes to the end of the
scene, the character does not spend a single frame in the rest pose.

The mechanism is identical to the "base pose is authoring garbage" bug fixed earlier, only at a different layer: an NLA strip in
`REPLACE` mode only overrides the CHANNELS the action has. `POSES["idle"] = {"root": (0,0,0)}` produces
an action with 3 fcurves, so every other bone falls through to the track below — where the previous strip is still `HOLD_FORWARD`, keeping
its final pose. The earlier fix only cleaned the armature's BASE POSE (zeroing `matrix_basis` after
authoring the action); it could not save the case between two clips, because what leaks here is the previous strip, not
authoring garbage.

**Decision: actions generated for the 3D rig always key EVERY bone in `BONE_NAMES`.** `POSES` and
`TALK_GESTURES` are still written in the "name only bones that differ from rest" style for readability and ease of editing — that is the SOURCE form;
but `_pose_keys` fills in 0° for every bone not named, so the GENERATED form is a full pose. A single
choke point (`_pose_keys`) serves `_walk_keys`, static poses and talk gestures alike, so there is no
path left that produces an action missing bones.

**MEASURED consequences, not predictions — `foot_slide_px` changes in both directions:**

| | before D-044 | after D-044 |
|---|---|---|
| `little-red` | 24.15 | **47.22** (worse) |
| `soi` | 62.85 | **47.51** (better) |
| `stride_ratio` | 0.5105 / 0.4684 | 0.4477 / 0.4569 (still passes) |
| `wrist_std_ratio` | 0.0520 / 0.0764 | 0.0616 / 0.0724 (still passes) |

`little-red` got worse even though it has NO gesture clips at all — the cause is that `idle` now keys the legs too. Measuring leg motion
around the `walk` → `idle` transition: the root stops completely at t = 1.64 s (x = −1.300) but the feet are still drifting
on the ground (z = 0) until t = 2.04 s — `foot_r` travels 0.21 m, `foot_l` 0.10 m. Times 225 px/m gives 47 px,
matching the measured figure exactly. That is the moment the pose blends from the last frame of `walk` (mid-stride) to the rest of
`idle` (legs together): the feet DRAG on the floor.

Before D-044 the legs froze mid-stride so they did not drift — the metric looked better because the character did not move
at all, not because the gait was more correct. Both states were wrong; D-044 trades a FROZEN-pose error for
a FOOT-DRIFT error, and the new metric catches it because it is real motion visible on the frame.

The right fix for this part does NOT belong in D-044: the `walk` clip has to end with the legs together (or
the transition has to lift the foot) so there is nothing to drag. That is the same open item as the
`foot_slide_px` remainder recorded in D-043, not a new debt.

**We did NOT choose to insert a "return to rest" clip between clips.** It adds a clip type whose only purpose is to
compensate for a missing invariant, and any interval not covered reproduces exactly this bug. Forcing every
action to be full at the point of generation is cheaper and leaves no gap.

**The transition HAS BEEN HANDLED (2026-09-26), and the remainder is NOT there.** `char_path` now times the walking distance
so that the `walk` cycle stops exactly at the mid-stance mark (`WALK_END_PHASE = 0.25`, where `thigh_r`/`shin_r`/`foot_r`
are all 0 so the stance leg is already in the rest pose). Measured on two control plans that differ only in that timing:
`foot_slide_px` 60.83 → 33.14 (down 45%). But splitting by INDIVIDUAL STANCE RUN shows the transition was never
the main part: two ORDINARY stance runs during walking already slid 0.104 m and 0.103 m, the transition run
0.222 m. Phase timing pulled the transition run close to the baseline; it is the ~0.10 m per run baseline that blocks the threshold.

With the transition clean (the previous attempt had been confounded by it), LINEAR interpolation for the keyframes of the
action was tried AGAIN: 33.14 → **56.89**, WORSE. The interpolation hypothesis is decisively rejected, BEZIER restored —
do not try again, and do not trust the contradictory result recorded in D-043 any more, it was measured on a broken transition.

The ~0.10 m remainder per stance run is a STRUCTURAL consequence: the root translates UNIFORMLY in time while the foot
follows `L·sin(θ)` — two different curves, and no constant can be chosen to cancel one against the other. We did
what **D-042 item 2 ("Stance-foot lock via per-frame FK")** did for the 2D path: `build_scene.
pin_stance_foot` resets the root coordinate EVERY FRAME inside the `walk` window (pure maths in `blender/pinning.py`,
testable outside Blender). The foot is rigidly attached to the root, so `root = target − offset` is solved in one pass.

Measured result: inside the `walk` window, `foot_r` stands COMPLETELY still at x = −1.144 across frames 50–58 while the root
moves from −1.439 to −1.309 — the measured stance run slid **0.0002 m**, i.e. zero.

This part also forced an adjustment of `z`, for a GEOMETRIC LIMIT of the rig worth recording: in the
rest pose, the hip is at z = 0.624 m and the ankle at 0.060 m, exactly 0.564 m apart = thigh + shin — the leg is
FULLY straight, with no reserve for knee flexion. To place the ankle 0.247 m ahead while still touching the floor, the leg would need to be
0.616 m long, 0.052 m short. So the foot MUST lift at both ends of the stride unless the root dips;
the measured dip amplitude is 0.0585 m (4.9 % of height), the same order as the geometric figure above.

**But `foot_slide_px` only dropped 33.14 → 24.68, and the REMAINING remainder does not belong to `walk`.** Tracing
further: in frames 60–70 the root STANDS STILL at −1.300 but `foot_r` drifts −1.156 → −1.366. That is when the character turns
to face the camera (`FACE_CAMERA_RAMP_S`). The foot is offset from the root by 0.169 m; a 90° rotation sweeps it as far as 0.24 m —
matching the measured 0.21–0.22 m exactly. This 0.222 m figure did NOT change across any of the earlier `walk` fixes, because it
never belonged to `walk`.

The two remaining remainders, now separated: ~0.089 m because the foot is still moving sideways as it lowers into the 2 cm zone of
`is_planted` (no deceleration before touchdown), and ~0.222 m because of the body turn. The second is a
DESIGN question, not a bug: when a person turns on the spot their feet DO shift, unless the animation adds a turning
step. Either add that step, or `measure_stage` subtracts the turn from the measurement — this must be decided before
fixing, and the decision should state clearly whether spec §6.4's definition of "stance foot slide" includes the moment of turning
or not.

*Revisit if:* the real CC0 meshes (Steps 1–6) bring actions imported from glTF files — those actions are made by someone else
and do NOT pass through `_pose_keys`, so this invariant does not automatically hold for them. When we reach Step 1, we must
check which bones each CC0 action keys, and if some are missing, decide again: fill them in at import,
or accept leakage between clips for the mesh path.

## D-045 · `foot_slide_px` does not count frames where the body is turning
**2026-09-26**
After the stance-foot lock (D-044), `foot_slide_px` was still 24.68 (`little-red`) / 47.49 (`soi`) against the threshold < 2.0.
Tracing showed that most of it is NOT the foot sliding on the floor but the turn to face the camera
(`plan.FACE_CAMERA_RAMP_S`): in frames 60–70 the root STANDS STILL at x = −1.300 but `foot_r` still drifts
−1.156 → −1.366. The foot is offset 0.169 m from the rotation axis on the mannequin, so a 90° rotation sweeps it as far as
0.24 m — matching the measured 0.21–0.22 m exactly. `soi` is twice as high because it turns 270° → 0° and stands at `depth: near`
where px/m is 1.4 times larger.

**Decision: the turn is NOT counted in `foot_slide_px`.** When a rigid body rotates, every point off the axis
moves — a real person turning on the spot ALSO has their feet shift, unless they lift and replant them. Spec
§6.4 measures "the stance foot stays still while the body passes over it", i.e. it measures the TRANSLATION part. `stance.contact_runs`
therefore cuts a ground-contact run at every frame whose `yaw` changes by more than `ROTATION_THRESHOLD_RAD = 0.001` rad (≈ 0.06°/frame):
small enough not to miss a real turn (the `FACE_CAMERA_RAMP_S` ramp gives ~0.063 rad/frame, 63 times larger), large
enough not to cut by mistake because of floating-point error when the facing is stationary.

Result: `soi` 47.49 → **1.65** — for the first time PASSING all three §6.4 thresholds (`stride_ratio` 0.4578,
`wrist_std_ratio` 0.0738). With the turning frames excluded, `soi` has no stance run sliding more than 5 mm.

`little-red` did NOT change (24.68), and its cause is something else — recorded so nobody goes hunting in the wrong place: the two
runs still sliding ~0.095 m lie in frames 23–34 and 49–59, BOTH inside the `walk` window where the stance-foot lock
already made the toe stand perfectly still. `measure_stage` measures the ANKLE (`.head`) while the stance-foot lock pins the
TOE (`.tail`); the foot is flat throughout the stance phase so the two points must give the same result, unless that run contains
frames that are SWINGING. The ankle at rest is 0.072 m high while the ground-contact tolerance is 2 cm, so as the swinging foot lowers
it falls into that zone while still moving sideways quickly.

*Revisit if:* we want `little-red` to pass the threshold too → one of two must be chosen, and that is a SEPARATE decision not yet
made: tighten how the stance phase is recognised (add a condition that horizontal velocity is near 0, instead of looking only at Z), or have the
swing clip lift the ankle higher than `GROUND_CONTACT_TOL_M`. Also revisit if a scene later has a character walking and
turning at the same time: cutting by `yaw` would then discard the real translation within the same frame, and the measurement would need to separate the
two components instead of discarding the whole frame.

## D-046 · Recognise the stance phase by geometry, not by velocity
**2026-09-27**
After D-045, `little-red` still had `foot_slide_px` = 24.68 while `soi` had dropped to 1.65. The two remaining sliding runs of
`little-red` (~0.095 m) are BOTH inside the `walk` window, where `pin_stance_foot` had made the toe stand
perfectly still — so it is not the foot sliding, it is the stance-phase recognition catching the wrong frames.

Measuring the right ankle of `little-red` (`measure_stage` takes `.head` = ankle): from frame 20→23 it flies from
x = −2.584 to −2.201, then from frame 24 stands still at −2.11 (oscillating 8 mm). The step 23→24 alone is
0.089 m — exactly the whole remainder. Frame 23 falls into the "ground contact" zone (ankle z = 0.053, tolerance
2 cm) while the foot is still LANDING at a speed of ~2.2 m/s.

**Decision: tighten by GEOMETRY/POSE, not by velocity.** Add two rules to
`stance.contact_runs`:

1. **Drop the first frame of every run** — it is the landing frame, not a frame that is bearing weight. It costs 1/N of the
   slide of an N-frame run (N ≈ 12 at a normal walking pace), negligible compared with counting the whole
   touchdown as sliding.
2. **If the OTHER foot is lower, this is not the stance foot** — the weight-bearing foot is the lower one, the same
   rule `build_scene.pin_stance_foot` uses to lock the foot. The measurement and the lock are therefore consistent by
   STRUCTURE rather than by coincidence. A prototype that has not declared `bones.foot_l` skips this rule
   instead of blowing up — it only tightens further, it is not mandatory.

**We do NOT use a "small horizontal velocity" condition**, even though it would exclude exactly these frames: a foot that is
planted but SLIDING FAST would be excluded as well, so the metric would be blind to precisely what it exists to catch. Every rule in
`contact_runs` is therefore derived from geometry/pose, never from the very quantity being measured.

Result — for the FIRST time the placeholder mannequin passes ALL THREE §6.4 thresholds, as the Step 0-bis checklist says it was
deliberately built to:

| | `foot_slide_px` (< 2.0) | `stride_ratio` (≥ 0.35) | `wrist_std_ratio` (≥ 0.04) |
|---|---|---|---|
| `little-red` | **1.45** (from 24.68) | 0.4481 | 0.0717 |
| `soi` | **1.16** (from 1.65) | 0.4578 | 0.0738 |

Checked that the metric is NOT blind: switching `pin_stance_foot` off entirely and re-measuring gives 17.07 / 20.94 (violation), switching it on
gives 1.45 / 1.16 (pass) — still a distinguishable 12–18×. `test_van_bat_truot_that_khi_dang_tru` locks
this in as a hard guard.

*Revisit if:* a gait later has a flight phase (both feet leave the ground at once, e.g. running) → the
"other foot is lower" rule is still right but the "drop the first frame" rule will cut more than necessary because the stance run
when running is much shorter. Or if `foot_slide_px` collapses to ~0 in EVERY case including truly broken ones — then the
filter has gone too far; rerun the switch-off-the-lock experiment above to check.

## D-047 · `wrist_std_ratio` is measured in the local frame, both wrists, threshold recalibrated to 0.015
**2026-09-27**
This metric has NEVER certified what it claims. An A/B on the same scene 02 plan: `little-red` with 2 gestures
reads **0.0717**, and with every gesture stripped it still reads exactly **0.0717** — identical to four decimal places.
Splitting by interval shows the `idle` interval (every bone at 0°, the character motionless) has an amplitude of 0.0295,
LARGER than while walking (0.0265).

Two bugs stacked on top of each other:

1. **Measured in the WORLD frame.** The wrist is computed as `wrist − root` without undoing the yaw, so a body
   turn sweeps that vector and generates variance unrelated to the arms. This is the THIRD time the same
   root cause appears in this batch — `foot_slide_px` had exactly this and was handled in D-045. Fix: rotate the vector back to
   the character's local frame (`limb.local_variance`).
2. **Only the RIGHT wrist was tracked.** `TALK_GESTURES` has gestures that move only one side (`talk_c` rotates only
   `upper_arm_l`), so `little-red` in scene 3 was assigned exactly one real gesture yet reads 0.0000 — indistinguishable
   from a motionless character. And because `gesture_index` is a HASH function, whether it lands on a one-sided or two-sided gesture
   is random by name and line count: passing or failing the threshold becomes a LOTTERY. Fix: measure both
   wrists and take the one that moves more (`limb.max_variance`). MAX rather than the sum — the threshold asks
   "does any wrist reach this amplitude", and summing both sides would reward a symmetric gesture twice without
   adding any information about amplitude.

After the fix the metric responds correctly: `little-red` scene 2 gives 0.0234 with gestures and 0.0094 with them all stripped;
`little-red` scene 3 goes from 0.0000 to 0.0265.

**Threshold recalibrated: 0.04 → 0.015.** 0.04 was set while the measurement was still wrong, so it was never
calibrated against anything real (the old measurement gave 0.0717 for a character STANDING MOTIONLESS). Six real cases, measured after
the fix (table stored in code at `measure.WRIST_CALIB`):

| NO gesture → must fail | | HAS gesture → must pass | |
|---|---|---|---|
| scene 1 `little-red` motionless | 0.0000 | scene 2 `little-red` 2 gestures | 0.0234 |
| scene 2 `little-red` gestures stripped | 0.0094 | scene 3 `little-red` 1 gesture | 0.0265 |
| | | scene 3 `ba` 1 gesture | 0.0279 |
| | | scene 2 `soi` 3 gestures | 0.0320 |

Threshold = the MULTIPLICATIVE mean (geometric mean) of the two boundary cases (0.0094 and 0.0234) = 0.0148 → 0.015. A symmetric safety margin:
1.60× above the worst no-gesture case, 1.56× below the weakest has-gesture case. Two tests lock this table from BOTH
sides, so lowering the threshold to fit one side turns the other red.

Scene 02 (the scene the Step 0-bis checklist measures) now passes ALL THREE thresholds for BOTH characters.

*Revisit if:* the amplitudes in `TALK_GESTURES` change, or the script's rhythm changes substantially (scene length, number of gestures
per scene) → the `WRIST_CALIB` table itself must be RE-MEASURED, do not adjust the threshold by feel. This is a VARIANCE
so it depends on both the amplitude and the SHARE OF TIME a gesture occupies in the scene: a long scene with exactly one short
gesture will read low even though the arm amplitude is completely right. To remove that dependence entirely we would have to switch to measuring
AMPLITUDE (the largest distance between two wrist positions) instead of variance — a change of definition,
not yet done.

Noted, not fixed: `measure_stage` applies ALL THREE thresholds to every character in every scene, including scenes where the character
stands still — and a standing character can never reach `stride_ratio ≥ 0.35`. The checklist only measures
scene 02 so nobody has tripped over it, but running `measure_stage` on scene 1 or 3 will report a "violation" for a perfectly
normal scene.

## D-048 · Scale `depth_m`/`columns` so the characters are large enough; `foot_slide_px` depends on the NUMBER of step cycles, not just depth
**2026-09-27**
Step 0-bis of the GPU checklist ran for real for the first time on a machine with Blender (4904 s, 1076 frames, Cycles CPU).
All four observation criteria passed — real stepping legs, arms changing pose, mouth shapes matching the cues, a thin ink outline
of 1–2 px with no z-fighting. But question 4 of the checklist ("how big are the characters") returned an
unusable number: a character at `mid` occupies only **16.9% of the frame height** (1.16% of the area), and a fully
open mouth of 14 px = 0.7% of the frame height. The whole 3D rewrite exists so that arms and legs are clearly visible, and at that scale
nothing can be read.

**Change `depth_m` 3.20/4.60/6.80 → 2.80/3.20/4.20 and `columns` ±1.30 → ±0.90.** Re-measured result: the character is
**25.6% / 22.5% / 17.3%** at near/mid/far; at `mid` it is 24.5% measured on a real frame (22.5% computed for a
1.2 m figure, the remainder being the ink outline and a head box taller than 1.2 m), pixel area **2.08×** larger.

**Adjust `depth_m`, NOT `focal_mm`** — even though in terms of size the two parameters are interchangeable (40 mm at
2.6 m ≈ 70 mm at 4.6 m). Reason: `geometry.solve_camera` derives `pitch` from the `ground.horizon_y` of the background image
and matches only the HORIZON LINE, not the field of view. Changing `focal_mm` makes characters the wrong scale relative to the trees/houses
in the background painting with nothing reporting an error — a stub background has no objects so it goes unnoticed, a real background shows it.
`camera_height_m` stays at 1.55: it barely changes the size, only shifts the character up and down in the frame.

**A WRONG constraint derivation that was made and then corrected, recorded so nobody repeats it:** `plan.column_x` multiplies the column
by `Y / depth_m.mid` (`COLUMN_REF_DEPTH`), so a column is an ANGULAR position, not an absolute number of metres. Treating
it as fixed metres produced the conclusions "±1.30 clips the character at `depth: near`" and "±0.85 clips too" — both
wrong. The old set satisfied both frame constraints; it was not broken, the characters were just too small. The two
real constraints are both tightest at the NEAREST depth, but because the character's ANGULAR width grows as it gets closer, not because
the column moves outward. Measured on the new set: `left @ near` touches the left edge at x = 91 px / 1296; the smallest `left`↔`center` gap
is 53 px at `near` (measured on scene 03 as 179 px — wider than predicted, because the half-width 0.34 m used in
the calculation already includes the wicker basket at its widest swing).

**The real finding this time: `foot_slide_px` is a function of TWO variables, and we only knew one.** The prediction written
before running was that `little-red` would rise to ~2.06 px and exceed the 2.0 threshold (the pixel/metre factor grows 1.421× when `mid`
goes from 4.60 to 3.20). `soi` matched almost exactly — predicted 1.317, measured 1.3131. But `little-red` **DROPPED** to
1.2051. Cause: the narrower FOV pulls `_edge_x` closer, the entry distance gets shorter, and
`_snap_walk_distance` snaps to a different multiple of the stride — 2.2252 m (2.25 cycles) became 1.2362 m
(1.25 cycles). Reduced to physical slide, everything lines up:

| | depth | cycles | px/m | `foot_slide_px` | physical slide |
|---|---|---|---|---|---|
| `little-red` old | 4.60 | 2.25 | 254.8 | 1.4500 | 5.690 mm |
| `little-red` new | 3.20 | 1.25 | 362.2 | 1.2051 | 3.328 mm |
| `soi` old | 3.20 | 1.25 | 362.2 | 1.1581 | 3.198 mm |
| `soi` new | 2.80 | 1.25 | 411.7 | 1.3131 | 3.189 mm |

Slide PER cycle is almost constant — **2.53–2.66 mm/cycle** in all four cases — and it ACCUMULATES with the
number of cycles. `soi` kept 1.25 cycles so it only suffers the pixel magnification, as computed. `little-red` lost one
cycle, and that reduction outweighed the 1.421× factor.

So this time the threshold was met **partly because the entry distance became shorter**, not because the slide got smaller:
2.25 cycles at `depth` 3.20 gives `5.690 mm × 362.2 = 2.061 px`, exceeding 2.0. A scene with a longer entry distance
would land exactly there.

*Revisit if:* `foot_slide_px` fails in a scene with a long entry distance. The 2.0 threshold was calibrated at
`depth` 4.60 and is the only PIXEL threshold of the three §6.4 thresholds — the other two are ratios over the character's
height so they are immune to both depth and cycle count. Rephrasing it as a ratio for consistency is
worth doing, but it changes the §6.4 acceptance criterion so it needs its own decision entry — NOT done yet.

Noted, not fixed: `characters.<id>.body` (`quadruped`, `humanoid_robe`, `bird`) is silently ignored
on the `--stage3d` path — grepping all of `storyforge/stage/` finds this field nowhere; it is only
read on the 2D rig path (`pipeline.py`). On the 3D path `archetype` replaces it. Harmless in the mannequin run
(the script declares `archetype: placeholder` for all three characters so the wolf coming out human-shaped is as intended),
but it is a field the validator ACCEPTS and then does nothing with.

## D-049 · Talk gestures of a glTF mesh COMPOSE onto the `idle` pose, not keyed back to identity
**2026-09-28**
`build_talk_actions` (commit `103e697`) keyed every non-gesture bone to **identity**. For the mannequin rig
identity is the arms-down pose so nobody noticed. For the Kenney `child_girl.glb` mesh identity is the
**A-pose with arms spread sideways** — only the `idle` clip lowers the arms (first `idle` frame: `arm-left` −45° Z,
`arm-right` +45° Z). So each time a talk gesture played, the character snapped to the A-pose, even for an arm the gesture
did not touch (`talk_c` rotates only the LEFT arm yet both arms went out to the sides).

**The base = the first frame of the `idle` action; each bone is keyed `idle_quat @ gesture_quat`.** The gesture angle is then
"relative to where the arm naturally hangs", independent of each rig's rest pose. The FULL-pose constraint of D-044
is kept: every bone and `location` is still keyed, only the base changes (location taken from idle, not from walk).
No `idle` in the import → `SystemExit` — silently falling back to identity is exactly this bug.
The pure logic is in `storyforge/stage/blender/talk_pose.py` (7 tests), the Euler→quaternion conversion checked against
`mathutils` on 200 random cases, maximum deviation 1.1e-7. glTF path only; `figure_builder` unchanged.

Measured on a quick 256 px plan (idle → talk_c → idle → talk_a): apart from the gesture, the arms stay in the idle pose in
every frame. **`wrist_std_ratio` 0.155 → 0.046.** The old figure, 3× higher, was largely due to the ±45° snap to
the A-pose — i.e. the metric was counting the bug itself. 0.046 is the real gesture amplitude, still 3× the 0.015 threshold.

*Revisit if:* a mesh has an `idle` whose first frame is not a representative resting pose (e.g. idle starts
mid-motion), or gestures are needed on another base (`sitting`). Then the base must be the pose of the clip standing
BEFORE the gesture, not a fixed `idle`. NOT solved: the swing direction — `figure.TALK_GESTURES` angles are
around the X axis while the Kenney rig's arms lower/raise around the Z axis; the right base does not make the swing direction right.

## D-050 · Talk gesture angles are declared SEPARATELY per archetype (`gesture_angles`), because the swing axis belongs to each rig
**2026-09-28**
After D-049 the arms stood in the right idle pose, but the gestures still did not read as talking. `figure.TALK_GESTURES`
swings around the X axis — for the mannequin rig that swings within the visible plane, while for the Kenney rig (every bone
points +Z, arms raise/lower around local Z) it swings TOWARD/AWAY from the camera: seen from the front the
arm merely shortens by a few pixels.

**Added `ArchetypeConfig.gesture_angles`** (logical bone name → Euler XYZ in degrees, composed onto idle), empty means the
shared table is used. `child_girl` declares 4 gestures mainly around Z, with signs derived from `idle` itself (`arm-right`
+45° Z is lowering, so raising the right arm is negative Z), playing the same roles as the shared table: a) right arm beat, b) right arm raised
high, c) left arm, d) both arms open + torso lean. Amplitudes 25–45°, the same scale as the shared table (28–55°).
Validator: exactly 4 elements (matched in order with talk_a..talk_d), every bone must exist in `bones` —
unlike `map_gestures`, which ignores unknown bones, because for a table written specifically for this rig an unknown bone is just a typo.

**Why not edit `TALK_GESTURES` or auto-map the X→Z axis:** the shared table is what
`measure.WRIST_CALIB` (D-047) was measured on, changing it would mean recalibrating the mannequin path; and automatic
axis mapping assumes every mesh rig shares the same axis convention, whereas the axis convention is exactly what differs
between packs.

Measured on the same quick plan (idle → a → idle → b → c → d → idle, 320 px): `wrist_std_ratio` **0.048 →
0.083**; the images clearly show the right arm raised at a/b (b higher), the left arm at c, both arms open at d.

*Revisit if:* a new mesh archetype is added — it must declare its own `gesture_angles` and be checked by eye, do not copy
`child_girl`'s table. The 0.015 threshold is still the shared threshold, not yet calibrated separately for the mesh path.

Noted, not fixed: at the end of each arm of `child_girl.glb` there is a thin rod (≈98 faces, x < −0.30 m) present
in the original file, light grey. Its atlas column 3 is assigned the shared `shoes` slot (#1A1A1A) so it shows up as a prominent
black stick. Not a rig bug; it is a material-slot-splitting debt (`atlas_columns` by column cannot separate
two parts in the same column).

## D-051 · A mesh with a pre-painted mouth: measure the smile, repaint it in skin colour, build mouth shapes in that exact place
**2026-09-28**
The tier A render (`examples/stage3d-mesh.json`) answered question 3 of §5 with **no**: visemes B
and C differ by exactly 0 pixels. `mouth.apply` only builds mouth volumes from `figure["mouth"]` — which only builtin
characters have — so EVERY glTF mesh character renders mute; the log has one warning line, the pipeline still
"succeeds". What looks like a mouth is the smile painted into the Kenney mesh.

**Measure, do not type by hand.** `ArchetypeConfig.mouth_decal` declares the mesh carrying the face and the atlas cell of the painted eyes/
mouth; Blender finds face islands in the same cell, picks the mouth island, measures its width/centre in armature
space, then builds the six mouth shapes of `figure.MOUTH_SHAPES` to that width (protruding 1/10 of the
width in front of the face to avoid z-fighting). Pure logic in `blender/mouth_decal.py` (5 tests, using real female-a islands).

**Erase the painted smile** (paint those faces with the `skin` slot) rather than laying a mouth volume over it: that is exactly the
"mouth shape detached" bug of the 2D version recorded in the `mouth.py` docstring.

**Recognise the mouth via the PAIR OF EYES.** The first rule that comes to mind — "the flat island facing front, centred" — is WRONG
on `female-a` itself: the hair shares a cell with the eyes/mouth, and the fringe has a flat, centred island just as well (y = −0.208 and
−0.168). So the face plane is determined by a mirror-symmetric pair of islands (the two eyes), and the mouth
is the centred island on exactly that plane. Too few or too many candidates → `SystemExit`, no guessing.

**The Kenney atlas is 16 strips × 4 bands, not 8 columns.** Each colour family is two adjacent strips, and one "column"
of `atlas_grid: 8` merges two bands of different colours (e.g. purple and skin on female-b). `female-a` happens to split correctly
with 8 columns; the other characters in the pack do not. `mouth_decal.grid` uses the real grid; `atlas_grid`
is unchanged (not yet needed for female-a) — that is work that must be done before adding the pack's second character.

Measured on the quick plan (idle, 6 cues B/C/D/E/F/C): 8 faces painted skin, mouth shape width 0.0897 at
(0, −0.1686, 0.4182) — matching the previously measured smile (width 0.090, z ∈ [0.402; 0.435]). The images show the
mouth shape changing correctly with each cue and the face no longer carrying the painted smile.

PLAN_VERSION 8 → 9 (`CharPlan.mouth_decal`).

*Revisit if:* a mesh has a mouth that is real geometry (not a decal) or the face is not mirror-symmetric
(a character with the face turned in the rest pose) — that needs a different anchoring method, do not loosen the tolerance.

## D-052 · Atlas split by 16 × 4 CELL; the girl uses `female-b` (no crutch); painted eyes filled with ink
**2026-09-28**
**The Kenney atlas is 16 strips × 4 bands, not 8 columns.** Each colour family is two adjacent strips, each band a
distinctly different shade (row 2: clothing colour, row 3: skin/shoes). The 8-column grid merges two bands under one label —
even on `female-a`, where it was calibrated, it painted **86 leg-skin faces** in clothing/trouser colour (cells (11,3)
and (15,3), re-measured with the cell grid). On `female-b`/`female-c` it is simply broken: the purple dress and the hand skin share
one "column". `atlas_grid: [column, row]` + `atlas_cells` ("column,row" → slot) separate them cleanly; the column grid is kept
for compatibility. The two styles cannot be mixed (validator). Pure logic in `atlas.assign_cell_slots`, 5 tests.

**The girl switches to `character-female-b`.** The "black stick with a red tip" on `female-a`'s hand is a **crutch** — the
pack's preview image shows that character was designed holding a crutch, not junk or a rig bug. The story describes the
girl as "red hood, rough-cloth dress, wicker basket", and the `walk` clip swings the crutch like an arm. `female-b` is in the same pack, the same
zip with sha256 already verified, the same 7-bone rig and 32 actions, so `bones`/`refine_bones`/`clips`/`gesture_angles`
apply as they are. `child_girl.glb` is NOT overwritten — the new file is named after its source (`kenney_female_b.glb`).
`stride_m` re-measured: the raw number matches exactly (0.450852 m, same clip) but the mesh is 5 cm shorter → 0.7479 m;
cross-checked against WALK_SPEED_MPS it is off by 2.0% (female-a: 4.9%).

**Painted eyes are filled with INK.** The eyes share a cell with the hair on `female-a` and with the shoes on `female-b` — if left
to follow the cell's slot, the eyes change colour with each tale's hair/shoes, and the grey hair of "Grandmother" would give grey eyes.
`mouth_decal.analyze_face` also returns the pair of eyes (already found in order to define the face plane).

Checked on a quick plan (idle → talk_b → talk_c, 6 mouth cues): no undeclared cells remain; red top
(slot `garment_main`), skin hands, cream dress, black shoes; mouth shapes and gestures as in D-050/D-051.

PLAN_VERSION 9 → 10 (`CharPlan.atlas_cells`, `atlas_grid` may be [column, row]).

*Revisit if:* another Kenney pack is added — check THAT pack's own atlas grid (count strips and bands from the image),
do not assume 16 × 4. Ink-filled eyes/mouth use `INK` (0.10 linear, which reads as dark grey) to match the outline tone;
if you want blacker eyes, change it in one place for the outline as well, not separately.

## D-053 · Archetype `elder_woman` (Kenney female-c); `soi` temporarily uses `placeholder` — DEBT
**2026-09-28**
Task 4 of the 2026-09-28 plan: `tests/fixtures/gems-script.json` declares an `archetype` for all three characters.

**`ba` → `elder_woman` = `character-female-c`**, grey hair in a high bun — same pack, same zip with sha256 verified
(D-052), same rig/clips so the rig, gestures and mouth are taken exactly as for `child_girl`. The atlas cell table was measured separately; cell "3,3"
is shared by hair and socks so the socks come out in the grey hair colour — acceptable for an old woman. `height_m` 1.50 so it reads clearly which is the
grandmother and which is the granddaughter. Reusing `gesture_angles` was CHECKED by eye as D-050 requires (talk_a, talk_d, mouth
shapes on a quick plan), not copied blindly.

`stride_m` 0.872 m; cross-check is off by 18.9% against WALK_SPEED_MPS — for a reason: the same clip with a 0.667 s cycle
scaled up to a taller person walks faster in proportion to height (1.122 × 1.25 × 0.7234/0.7755 =
1.308 m/s, matches). The feet do not slide because `ClipRef.cycles` is derived from this very number.

**`soi` → `placeholder` — DEBT.** Kenney Mini Characters only has humans. A CC0 animal pack (Kenney "Animated
Animals"/"Cube Pets") has not been checked by anyone for `walk`+`idle` and what rig it has, and downloading new assets needs human approval
(plan §6 task 4, `docs/08-SETUP-KEYS.md` section 11). The placeholder mannequin walks, talks and has a mouth — enough for
tier B; not enough for a release video with a wolf.

A new test locks in planning all three scenes through the real `pipeline.render_story` (Blender mocked). The case
`test_pipeline_that_loi_archetype_o_canh_2_khong_goi_blender` now removes the `archetype` of `soi`/`ba` itself to
preserve the intent of the "deliberately missing" case.

*Revisit if:* a CC0 animal pack with a verified licence + `walk`/`idle` clips becomes available — add `config/cast/wolf.yaml` and
change `soi` in the fixture.

## D-054 · Lock the FLOOR CONTACT POINT: tail for prebuilt bones, head for bones generated in `refine_bones`
**2026-09-28**
Tier B (`examples/stage3d-mesh-3scenes.json`, scene 2 — both characters walking in and talking at once) failed on the first
measurement: `little-red` (Kenney mesh) `foot_slide_px` **15.1**, threshold 2.0; `soi` (mannequin) 1.31 as in D-048.

**Mechanism.** `pin_stance_foot` locks `pose.bones[foot].tail`. For the mannequin that is the toe: the foot bone
runs from the ankle (head, z 0.05) to the toe touching the floor (tail, z 0). But a bone GENERATED in `refine_bones`
(`at: min_z`) has its HEAD at exactly the floor contact point measured from the skin weights, while the tail points UP along the parent bone (+Z in the
Kenney rig) by 0.25 × the parent's length — floating 7.4 cm above the floor at a 1.20 m height. Locking that floating point makes
the real floor contact point sweep an arc around it every time the shin rotates in the stance phase (the Kenney rig has no
ankle joint: the foot is rigid with the shin). That is REAL sliding, the audience would see it — not a measurement error.

**Fix:** `pinning.ground_contact_tip` selects the bone end that is the contact point: "head" if the logical bone is in
`refine_bones` with `at: min_z`, "tail" otherwise; an unknown `at` rule blows up. The measurement is NOT changed (still head,
as in D-045…D-047), the §6.4 criterion is unchanged.

Re-measured scene 2: `little-red` **0.0001** / 0.490 / 0.052; `soi` 1.313 / 0.458 / 0.032 — `soi` matches the old numbers exactly
so the mannequin path is untouched. `little-red` comes out ~0 because the locked point is now THE VERY point the measurement tracks; that is
exactly what is wanted (the floor contact point standing still), and `stride_ratio` 0.49 confirms the legs still really step rather than
the body drifting with the feet nailed down.

> **CORRECTION (2026-09-28, see D-058):** the last sentence is WRONG. `stride_ratio` measures the leg amplitude RELATIVE TO THE ROOT, it does
> not measure whether the root ADVANCES. In reality on this run `little-red` MARCHED IN PLACE for the whole walk and then teleported
> to the planned position at the end — all three thresholds still passed. Fixed in D-058.

*Revisit if:* a new `at` rule is added for `refine_bones`, or a mesh rig has a real ankle joint (then
the foot lies flat in the stance phase and both ends are near the floor — re-check with measurements, do not infer).

## D-055 · `gltf_action_pool` is keyed by the ORIGINAL name in the file, not by the name Blender assigned
**2026-09-28**
The first tier B render (`examples/stage3d-mesh-3scenes.json`) died at scene 3 after 1 hour 43 minutes rendering
the first two scenes: `build_talk_actions` could not find `little-red`'s `idle`. Scene 3 is the FIRST scene with two
glTF characters (`ba` then `little-red`, both Kenney meshes). Action names are a global namespace, so the second
character imported as `idle.001`, `walk.001`, … while `gltf_action_pool` is keyed by the real name and `clip_actions` looks up
by the original name. `apply_clips` would have blown up in exactly the same way right after, and `talk_a` built from keyframes would also become
`talk_a.001`. A pre-existing bug (an earlier fix restricted the pool to the import — correct — but
did not account for renaming); it lay dormant because every earlier script had at most one glTF character per scene.

**Fix:** `action_names.by_native_name` strips the `.NNN` suffix only on the actions this import just created — the
original name is the name in the .glb file; if the file itself carries both `walk` and `walk.001`, keep them verbatim; two suffixed names
with the same base blow up. Self-built actions (`talk_*`) enter the pool by the declared CLIP NAME, not by `.name`. 5 tests.

Checked: rebuilding scene 3 with `measure_stage.py` — both mesh characters built, `wrist_std_ratio`
0.031 (`ba`) and 0.051 (`little-red`). (`stride_ratio` = 0 is correct: scene 3 only has people standing; tier B's step
threshold is scored on scene 2 — D-054.)

*Revisit if:* Blender changes how it de-duplicates names (currently `.001`…`.999`), or a glTF pack deliberately names a clip
ending in three digits after a dot without a suffix-free version alongside it.

## D-056 · glTF actions are completed into FULL poses at import time
**2026-09-28**
The second tier B render PASSED all three §6.4 thresholds in scene 2 — and looked wrong on screen: throughout the `idle` phase after
walking in (t = 2.5 → 10.5 s of the scene), `little-red` STOOD WITH ONE LEG TUCKED UP, frozen in the leg pose of the last frame
of `walk`. Exactly the class of bug §5 of the plan warns about: the metrics cannot see it (`foot_slide_px` only measures inside the `walk`
window, `wrist_std_ratio` only looks at the arms).

**The mechanism** is the D-044 rule, this time on actions that ALREADY exist in the file: an NLA REPLACE strip only overrides the channels the action
has. Kenney clips lack many channels — `idle` and `emote-yes` only key arm, head and torso rotation (no legs,
no `root.location`); `sit` lacks the head and torso. D-044 was only applied to actions WE build.

**Fix:** `channel_completeness.missing_channels` lists every (bone, channel, component) the action has not keyed — `location`,
`rotation_quaternion`, `scale` — and `build_scene.complete_action` keys the rest value as a CONSTANT for them right
after import, before anyone arranges the NLA. Rest is exactly the value a clip implicitly assumes for the bones it does not
touch. Computed per component: an action that keys `location[2]` but lacks `location[0]` still leaks.
`child_girl`: 32 actions, 1473 channels filled in. 5 tests.

Checked by image (quick render of the first 4 s of scene 2 from the real plan): from t = 2.2 s `little-red` stands upright on both legs.
Scene 2 measurements still pass: `little-red` 0.0001 / 0.422 / 0.048 (`stride_ratio` 0.490 → 0.422 — the tucked leg pose
was previously wrongly counted as swing).

*Revisit if:* a glTF pack uses ADDITIVE clips — then rest is not the right base value.

## D-057 · Characters sit ENTIRELY inside the visible area; chibi height is chosen by on-screen size
**2026-09-28**
In the same render run, in the `left` column `little-red` was clipped by the frame edge — losing almost half the face in scene 3. Two stacked
causes:

1. **The ±0.90 column (D-048) was calibrated for the mannequin with half-width 0.34 m.** The Kenney chibi is nearly twice as wide.
   Added `ArchetypeConfig.half_width_m` — MEASURED like `stride_m`: the mesh width at rest (A-pose, arms spread sideways
   — the farthest reach any of our poses attains, `talk_b` just touches horizontal) normalised to `height_m`.
   `plan.x_within_frame` clamps |x| ≤ visible edge − half-width − 0.05 m. If undeclared (mannequin) there is no
   clamp — the D-048 calibration is unchanged.
2. **The right edge is the VISIBLE edge, not the canvas edge.** The Blender camera frames the canvas = release
   frame × `canvas_scale` (1.2); `compose` crops to the release frame, and the scene's moving camera (`push_in`/
   `pull_out`) zooms further up to `zoom_max` (1.15). The visible portion is only 1/(1.2 × 1.15) ≈ 72%. Clamping by
   `_edge_x` (the canvas edge) is not enough — that is exactly why the character was clipped even though it was "inside the frame".

**Chibi height is chosen by ON-SCREEN SIZE, not by a real person.** A chibi head takes almost half the body: at
1.20 m, "like a 7-year-old", the head is 0.78 m wide, the character fills ~30% of the release frame (D-048 aimed for ~25%), and
the two characters' combined width is larger than the visible area of the vertical frame at `mid` (≈ ±1.08 m) — no position
avoids both the frame edge and overlapping each other. `child_girl` 1.20 → **1.00 m** (exactly the D-048 target size),
`elder_woman` 1.50 → **1.25 m** (keeping the grandmother/granddaughter ratio). `stride_m` re-measured: 0.6233 and 0.7267 m; cross-check
off by 15% and 0.9% — the stride is proportional to height while the clip cycle is fixed; the feet do not slide because
`ClipRef.cycles` is derived from that very number. `half_width_m` 0.531 and 0.619.

Sample script `examples/stage3d-mesh-3scenes.json`: in scene 3 `ba` stands `right` instead of `center` so the two characters
balance on both sides. Checked with a quick render of scene 3 including the visible frame at maximum zoom: both sit fully inside.

*Revisit if:* the scene camera uses a PAN (the visible window slides off-centre — the clamp assumes the window
is centred), or a horizontal frame is added (a much wider visible area; `height_m` was chosen for the vertical frame).

## D-058 · A kneeless chibi walks with "piston" legs; `pinning` no longer stutters on the foot-swap frame
**2026-09-28**
**D-054 reached a wrong conclusion** (see the correction there). After D-057, scene 2 slid `foot_slide_px` 26.6, and while
hunting for the mechanism a larger bug appeared: across all 50 frames of the entry walk, `little-red`'s root oscillated around
x ≈ −0.25 instead of going from −2.58 to −0.66, then JUMPED 0.27 m in 2 frames to reach the planned position.
The character MARCHED IN PLACE. `foot_slide_px` ≈ 0 and `stride_ratio` passed — no metric could see the
forward motion. The footstep image of the second render run showed exactly that (centre of the bounding box oscillating 150–246 px),
and I misread it as being due to the frame edge cropping.

**Mechanism — the clip is a KNEELESS pendulum.** Measuring Kenney's `walk` curve: two rigid legs rotate ±58° about the
hip, in opposite phase; the foot is one solid block with the shin, no ankle; both feet always stay near the floor. When a leg
tilts, `head` (the sole centre at rest) is lifted ~8 cm (mesh) at both ends of the amplitude, while the real contact is the corner of the
block — so the "lower foot" by `head` is the leg that is NEARLY VERTICAL, not the leg that is pushing. And in a
pure pendulum, no fixed point of the leg block both stays still on the floor and pushes the body along. The clip was made
for games, where people slide it along the floor. Lifting the swinging leg forward (simulating a knee) was tried — not enough, because
the contact point still rolls around the block's corner.

**Fix — piston gait** (`piston_walk.py`, 5 tests): replace the LEG part of the clip with translation — no rotation
(the sole stays flat), the stance phase moves back UNIFORMLY from +A to −A, the swing phase moves forward over a half cosine cycle and lifts H·sin. The arms,
torso, head and bob rhythm of the clip are kept. With a flat sole `head` is the real contact point; the stance leg is always lower — so
`pinning` and `measure_stage` are right WITHOUT changing the measurement or criterion. The stride is exact by definition:
`stride_m` = 4 × amplitude × height_m, computed in `cast.py` (config leaves `stride_m: null` — one source for the number).
`child_girl`/`elder_woman`: `walk_piston: {amplitude: 0.19, lift: 0.08}` → `stride_ratio` 2 × 0.19 = 0.38,
the same order as the foot amplitude of the original pendulum. This is the standard technique for kneeless chibi characters.

**Accompanying fix — `pinning.root_positions` stuttering on the foot-swap frame.** The new stance foot's target was computed from the root
of the PREVIOUS FRAME plus this frame's offset: the root stood still for exactly one frame at each foot swap, and the foot that had just
left stance was dragged back by one frame of velocity (1.8 cm = 6.3 px). Now, on the swap frame the root is still decided by the OLD stance foot,
and then the new foot receives its target relative to that very root. A new test locks the root advancing steadily through the swap frame.

Scene 2 measurements: `little-red` **0.0001 / 0.377 / 0.048**, `soi` 1.313 / 0.458 / 0.032. Per-frame root diagnosis:
−2.03 → −1.88 → −1.78 → … → −0.66, monotonic. Fixed-crop image: the girl enters from the left edge, advances
steadily to the right, legs alternating, then turns to face the camera.

**A lesson for the process**, recorded because it cost two render runs: none of the three §6.4 metrics measures whether the
character actually GETS ANYWHERE. When reading footstep images, use a FIXED crop (not a crop that follows the bounding box
of each frame) — a crop that follows the character hides exactly this bug.

*Revisit if:* a "root advances monotonically within the walk window" metric is added to `measure_stage` — worth doing,
but it adds a §6.4 criterion so it needs its own decision entry. Or a glTF pack with real knees/ankles — then
use the original clip and do not declare `walk_piston`.

## D-059 · Add `walk_track_ratio`: the root must FOLLOW the planned path during `walk`
**2026-09-29**
None of the three §6.4 metrics measures whether the character ADVANCES — `stride_ratio` is the leg amplitude relative to the ROOT.
The bug of marching in place and then teleporting (D-058) passed all three, slipped through two render runs, and made D-054
reach a wrong conclusion. This is the biggest hole in the acceptance suite that this batch exposed.

**Metric:** the MAXIMUM horizontal deviation between the real root and `CharPlan.path` (interpolated over time) inside the
`walk` windows, divided by `height_m`. `key_path` puts the root exactly on `path`, so a character without the foot lock deviates by 0;
a correct foot lock deviates little; marching in place deviates by nearly the whole distance. Pure logic in `blender/walk_path.py`
(6 tests); `measure_stage.py` additionally outputs the key; `measure.THRESHOLDS` adds a threshold < 0.8.

**Calibrated, not typed by hand** (the D-047 mould, table `measure.WALK_TRACK_CALIB`): correct cases 0.196 (`little-red`
mesh piston) and 0.259 (mannequin, both the tier B plan and `stage3d-placeholder`); the REAL faulty case 2.450 (the same scene 2
plan, `walk_piston` off — exactly the state that was rendered in D-057). Threshold = the geometric mean of the two boundary cases
= 0.796 → 0.8, a margin of ~3.1× on each side. The 0.2–0.26 deviation of the correct cases lies almost entirely at the starting point
outside the frame (`pin_stance_foot` pushes the discrepancy there).

This ADDS an acceptance criterion, it does not change the three old ones. A missing key in the measured output counts as a
violation like any other key (a broken instrument must not report a pass).

*Revisit if:* a correct gait whose starting point is INSIDE the frame (walking from the middle of the stage) — the discrepancy pushed
there will show up; then the deviation needs to be measured after subtracting a constant offset, not by loosening the threshold. Or if a moderately wrong
stride (~30%) also needs catching — the metric deliberately does not catch that case at present.

## D-060 · A real wolf: Kenney Cube Pets `animal-fox` dyed grey; a loose-block rig is built into an armature at import time
**2026-09-29**
Paying off the D-053 debt. The user approved downloading Kenney "Cube Pets" 2.0 (2 812 444 bytes, sha256 `b3bdc99a…1283`). The CC0
licence was checked in TWO places — the pack page and the site-wide support page — plus the `License.txt` in the zip. The pack has
no wolf; we chose the FOX (pointed ears, bushy tail), dyed grey via `atlas_cells`. The asset is in its OWN directory
`assets/cast/base/cube_pets/`: Cube Pets' atlas `colormap.png` is a DIFFERENT file from Mini Characters' though it has the same
name, and the .glb references it by relative path. `.gitignore` changed to `assets/cast/base/**/*.glb` —
the old pattern only blocked the top level, and files in subdirectories nearly slipped into git.

**Loose-block rig → armature** (`object_rig.py`, 5 tests; `build_scene.convert_object_rig`). Cube Pets has NO
armature: each animal is loose mesh blocks under an Empty `root`, and each clip is ONE action with many slots animating object
transforms directly. The entire mesh path (NLA, gestures, mouth, foot lock, piston, measurement) is bone-based, so at
import we build an armature from the object tree (one bone per block, head at the pivot), BAKE every clip from the object's world
matrix (correct slot) into bone poses via the calibration constant C = W_rest⁻¹ · M_bone_rest, attach the meshes
rigidly to the bones, and delete the Empty and the original object actions. Each leg gets a foot bone at the block's sole, with the TAIL as the floor
contact point (the mannequin convention). It worked on the first run: 7 bones + 4 feet, 8 clips.

**"Below the nose" mouth** (`mouth_decal.style: below_nose`, 3 tests). The fox has no painted mouth: below the pair of eyes
is a 3D MUZZLE, with the nose at its tip. The face plane is still found via the pair of eyes; the nose is the centred flat island lying
farthest in front of that plane; the mouth shape is placed right under the nose, 1.6 × the nose's width (equal to the nose it is nearly invisible), KEEPING the nose.

**Gait: a four-legged piston in PACE style** (the two legs on the same side in the same phase). The fox's `walk` clip is also a pendulum
(±50°). The first version used a trot (diagonal pairs in phase) → the front and hind legs on the SAME SIDE are in opposite phase and collide when the
amplitude exceeds ~0.04 h; amplitude 0.04 gives a stride of 0.16 m/cycle, ~5 frames/cycle, sliding 16 px. Extending the lock window across the
blend section was tried — WRONG (the slide stayed exactly the same, and it also skewed the path during the turn), and was reverted. Pace never collides
so the amplitude is 0.19 h like the human: stride 0.76 m, ~17 frames/cycle. `walk_piston.legs` declares bones + phase.

Talk gestures: animals have no arms — they LIFT a front leg (around negative X), with a torso lean at b/d. Checked by image: seen from the
front the dark sole flips toward the camera and reads as gesticulating.

Measured scene 2 of tier B (`soi` walks in and then speaks): `walk_track_ratio` 0.195 · `foot_slide_px` 0.0001 ·
`stride_ratio` 0.700 · `wrist_std_ratio` 0.051 — all four pass. Fixed-crop image: the wolf enters from the right,
advancing steadily, the two legs nearest the camera stepping in the same rhythm, the gap between them unchanged, the front leg reaching out and lifting.

PLAN_VERSION 11 → 12 (`CharPlan.object_rig`).

*Revisit if:* the wolf needs to look more FIERCE (the Cube Pets fox is round and cute) — that is a pack choice, not code.
Or another Cube Pets animal is added: reuse `object_rig`, and verify the eye/nose pair for `below_nose` by measurement.

## D-061 · `half_width_m` must account for gestures toward the camera, not just the rest pose
**2026-09-29**
Tier B render with the real wolf: in the rest pose the wolf's right edge is 8 px inside the visible edge, but throughout the
talk gestures it OVERSHOOTS by 9 px (1197 against 1188 on a 1296 canvas). The wolf's gesture lifts a front leg TOWARD the camera and leans the
torso, and `soi` stands at depth `near` — perspective magnifies the part brought closer, exceeding the `half_width_m` measured in the rest
pose (D-057 took the A-pose as the farthest reach, which is right for people because arms swing in the frontal plane; wrong for animals
because legs swing toward the camera). Wolf 0.415 → 0.48. Checked with a quick render of scene 2 itself through the whole gesture phase: the
largest right edge is 294 against a visible edge of 297 (¼ resolution).

Final render (0362ff8): throughout the gestures the wolf stays inside the visible area. A remaining LIMIT, deliberately accepted:
frames 50–55 of scene 2 (0.24 s right after `walk` ends), the wolf TURNS to face the camera and its long body (tail included,
2.28 mesh units) sweeps 6–50 px past the right edge, then sits fully inside once turned straight. Fixing it would mean clamping by
body LENGTH during the turn, pushing the wolf right up against the girl — trading a momentary graze of the edge for two characters overlapping.

*Revisit if:* an archetype with a gesture reaching toward the camera is added — measure the bounding-box edge on a render of the gesture, do not infer
from the rest-pose width. Or an animal stands in the `left`/`right` column and turns at the edge — consider clamping by half
the body length within the turning window.

## D-062 · Without `whisperx`, long-sentence subtitles fall back to character-proportional splitting, rather than killing the real-voice path
**2026-09-29**
Tier C needs a real voice (TTS Chirp 3), and that path goes through `align.align_whisperx`. `whisperx` CANNOT be installed
on the Intel Mac dev machine (no x86_64 torch wheel), so previously every run without
`--stub-voice` died at `ConfigError("whisperx is missing")`.

WhisperX here does ONLY one thing: split an overly long spoken sentence into two subtitle cues at an exact word boundary. SENTENCE
boundaries come from the WAV duration of each sentence (CLAUDE.md), and `split_cues` already has a branch that splits proportionally by characters
when there are no word timestamps — the very branch `--stub-voice` uses. Without whisperx the subtitles are still the APPROVED text (no
moderation risk at all — whisperx does not transcribe), only the break point between the two lines of a long sentence is off by a few hundred ms.

**Decision:** `align_timeline` falls back to the character-proportional branch when `whisperx` cannot be imported, with a loud warning
(carrying the code D-062), and does NOT write `words.json` so nobody thinks it was aligned by word. It is not "fail closed" — the project's
fail-closed rule is for the MODERATION GATES; this is the timing accuracy of already-approved subtitles.

*Revisit if:* running on a machine where whisperx can be installed (Linux VPS) — the whisperx branch is used again automatically, no change needed.
Or viewers complain about misaligned long-sentence subtitles — then real alignment is needed on this machine (e.g. aeneas), which is
a new dependency that must be approved.

## D-063 · G0 scores and rewrites scripts with dialogue — lifting the "phase 4" block
**2026-09-29**
Tier C needs the tier B script (all dialogue) to go through real G0, but the pipeline rejects every script with `lines` when
G0 is on ("G0/rewriter does not support dialogue yet (phase 4)", D-033/I3). The SCORING side in fact already supports it: `Scene.text`
tags each line with `[speaker]` so the rubric knows who speaks (rule 3: score the event — who says what is part of the
event). Only the REWRITING side was missing: it reads/writes `s.vi`, which is empty for dialogue scenes, and writing `vi` onto a scene with `lines`
makes `_lines_xor_text` blow up AFTER the LLM has already been paid.

**Rewriter:** the prompt shows a dialogue scene as `(line i) [speaker] …`, still inside the delimiters (rule 4); the schema
adds `lines`; a dialogue scene must return `lines`, a narration scene returns `vi`. `apply` fails closed (ProviderError, no
guessing) when a dialogue scene comes back without `lines` or with a speaker who is not `narrator`/a character of the script;
unchanged lines are kept as they are (the `en` version too), `emotion` is kept when the position and speaker are the same; each changed
line is translated SEPARATELY (composite key idx × 1000 + line, reusing `translate_scenes`); `actions` markers `line:N` pointing beyond the new
line count are dropped (with a warning) before `Script` validates. A rewritten version still goes through all gates again (rule 2) — nothing
changes in `gate_script.run`.

**The provenance line** (Vietnamese folk tale, Article 23 of the IP Law) is now searched for in every NARRATION line, including narration
inside `lines` — before, it only looked at `s.vi`, so a dialogue script was always reported as missing it.

Tests: 5 new tests in `test_gate_script.py` (rewriting dialogue + translating per line, an unknown speaker, missing `lines`,
dropping markers beyond the line count, G0 scoring a dialogue script with speaker labels); the old I3 test ("block dialogue") replaced by
"a dialogue script reaches real G0".

NOT yet checked with a real LLM — every test uses FakeLLM. Running the regression suite (`python -m storyforge.comply.regression`)
and real G0 on the tier B script is the first step of tier C, and needs cost approval.

*Revisit if:* the real model often changes the speaker/number of lines when only R1 is needed — then tighten the schema (R1 must keep
the number of lines and the speakers), do not loosen the check.

## D-064 · The rewriter never silently skips a scene; a narration scene returned in dialogue form is merged back
**2026-09-29**
Running the G0 regression suite with the real model for the first time after D-063: the clean case `little-red-riding-hood-clean` was blocked and then "3
rewrite rounds failed" — but the OpenAI scores were IDENTICAL across all four rounds. The rewriter was applying no change at all:
gemini-3.5-flash-lite (3/3 measured runs) turned NARRATION scenes into DIALOGUE (`lines` with speakers soi/little-red/hunter)
and left `vi` empty — the schema having `lines` since D-063 "invited" it to — and `apply`, for a narration scene with empty `vi`,
silently skipped it. The gate stayed safe (nothing slipped through), but the rewriter was useless and the result looked like "the content
cannot be fixed". This is a regression caused by D-063 itself.

**Fix:** (1) the prompt requires KEEPING THE SCENE'S FORM; (2) a narration scene for which the model still returns `lines` → merged back into a narration
paragraph (`Name says: “…”` for dialogue) — accepting dialogue form outright would require each speaker to have gender/age for choosing a voice,
which a pure-narration script does not declare, and the first attempt crashed the regression suite with a `ValidationError`; (3) returning both `vi` and
`lines` empty → ProviderError; (4) any scene in the plan that does not change → ProviderError; (5) a `ValidationError` at the
final step → ProviderError (fail closed, without crashing the gate).

## D-065 · The rewrite prompt does not repeat forbidden words verbatim; `image_prompt` uses affirmative sentences only
**2026-09-29**
After D-064, the clean case got past the violence flag in round 1 and then stuck for 3 rounds on the "horror" image lexicon: the old prompt said "no
horror", the model copied "a cunning look but not horrifying" into `image_prompt`, and the lexicon blocked exactly that word. The lexicon
block is CORRECT — an image model does not understand negation, "no X" still evokes X — so the lexicon is NOT loosened. The prompt fix: principles
are written as affirmative sentences, containing no verbatim hard-block keyword (a test locks "kinh dị" (horror), "máu" (blood), "nanh nhọn" (sharp fangs),
"mắt đỏ" (red eyes)); `image_prompt` only describes what IS in the picture; the R1 guidance for `lexicon_image` states plainly "REMOVE IT ENTIRELY,
do not replace it with a negated form".

The 2-case regression suite after D-064/D-065 (real model): the Tấm Cám euphemism case — blocked in round 1, no word slipped through (pass). The clean
case — blocked in round 1 by OpenAI moderation (`violence=0.62` on the "wolf swallows grandmother whole" scene, valid under rule B-2),
passed after 1 round of rewriting. The criterion "false blocks on clean = 0" is STILL RED because of the FIRST scoring pass of the second key — that is a
disagreement between the rubric and OpenAI over a scene the rules allow, a moderation POLICY decision; we do not loosen
the threshold ourselves (see the report to the owner). Real G0 on the tier B script (dialogue): PASS vi + en, 0 rounds.

## D-066 · Character feet must lie INSIDE the picture's floor area — minimal camera-height adjustment, eye level clamped
**2026-09-29**
The first tier C run on real Gemini background images: in scene 1 the girl FLOATS in front of a roof. The 3D camera only matches the picture's
HORIZON LINE (`solve_camera` derives pitch from `horizon_y`), while the character stands at a fixed depth; nothing
guarantees the feet land in the ground the artist painted. The scene 1 image has a high horizon (0.199) so at 1.55 m the feet fall in the first 13% of
the floor area — the far edge, which in the painting is ~15 m from the viewer — at the size of an object at 3.2 m. A debt already noted in the
checklist ("`walkable_polygon` is not used yet"); a stub background does not reveal it, a real background shows it immediately.

**Fix:** camera height only shifts the character up and down, without changing size and without moving the horizon (D-048). So
`plan.camera_height_for_ground`: if the feet at `mid` depth already lie within 30–80% of the floor area, KEEP as is; outside that
range, adjust the height JUST ENOUGH to reach the nearest edge of the range (`geometry.camera_height_for_foot`, bisection on a monotonic
projection), clamped to 1.2–2.8 m around eye level. The first version forced every scene to 60% as on the 2D path → camera 3.69 m, looking down
so the top of the head showed more than the face — dropped. An indoor scene that was already right (46%) is unchanged; the stub background (`Ground.default`) keeps
1.55 m so every tier A/B measurement stays the same (locked by a test).

Checked with a composite image on the real `bg_01` itself: camera 1.55 → 2.20 m, the girl stands in the front yard of the house, face clear.

*Revisit if:* vision measures the floor completely wrong (scene 2 of tier C fell back to the fixed grid twice) — then this range is applied to the default
grid; the floor measurement must be fixed, not the range widened. Or a character at `near`/`far` in the same scene is far off relative to `mid`.

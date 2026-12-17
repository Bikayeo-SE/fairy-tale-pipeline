# 02 — Implementation plan

Ordered by critical path, not by how interesting the work is. The two tasks that wait on outside approval are placed in week 1
because they do not depend on code, and code does not wait for them.

---

## Week 1 — Unlock access and set the data trap

> Write no pipeline code in this phase.

- [ ] Create a Google Cloud project
- [ ] Enable YouTube Data API v3, YouTube Analytics API, YouTube Reporting API
- [ ] **`jobs.create()` for the 4 report types — DO IT NOW, DO NOT POSTPONE**
  - [ ] `channel_basic_a3`
  - [ ] `channel_reach_basic_a1`   ← the ONLY place with impressions and CTR
  - [ ] `channel_traffic_source_a3`
  - [ ] `channel_demographics_a1`
- [ ] Submit the "YouTube API Services – Audit and Quota Extension Form"
- [ ] Register a TikTok for Developers app, add the Content Posting API product
- [ ] Request scopes: `video.publish` (or `video.upload`), `video.list`, `user.info.stats`
- [ ] Turn on Direct Post configuration in the app settings (a separate toggle)
- [ ] Create YouTube channels and TikTok accounts for both languages
- [ ] Rent a VPS, install Python 3.12, ffmpeg, Postgres

**Why create the Reporting jobs right away:** the API only backfills **30 days counted from the moment the job is created**,
not from the moment data is fetched. Every day of delay is a day of per-day history lost
for good, never to be recovered.

**Exit condition:** applications submitted, Reporting jobs running and accumulating.

---

## Weeks 2–3 — Render pipeline, working end to end

- [x] Postgres schema and queue layer (`core/db.py`, `core/queue.py`)
- [x] Fix the palette, the prompt suffix, the spot-colour set rotating per story → `config/style.yaml`
- [x] `produce/chars.py` — character sheet, cached per story *(not run for real yet)*
- [x] `produce/images.py` — picture generation + escalation ladder on content blocks *(not run for real yet)*
- [x] `produce/voice.py` — TTS **per sentence**, joined using `ffprobe` *(written, not run for real yet)*
- [x] `produce/align.py` — WhisperX → `.ass`, font Be Vietnam Pro *(the stub path has run)*
- [x] `produce/assemble.py` — Ken Burns, xfade, subtitles, ducking, loudnorm
- [ ] Render **one** complete story in both languages
- [ ] Watch it by eye at real size on a phone

**Exit condition:** you watch the whole video without being bothered by any spot. If there is one, fix it
here — do not replicate a defect 90 times.

---

## Weeks 3–4 — Compliance layer (BEFORE mass rendering)

- [ ] Encode the tier A/B/C ruleset → `config/rules/ruleset-v1.yaml`
- [ ] Rule packs for the stories planned first → `config/tales/*.yaml`
  - [x] Tấm Cám (the heaviest case, done first)
  - [x] Little Red Riding Hood
  - [x] The Little Mermaid
  - [x] Hansel and Gretel
- [x] `comply/rewriter.py` — R1 word swap, R2 scene swap, at most 3 attempts
- [x] `comply/gate_script.py` (G0) — fail closed, two-key, scores each language separately *(not run with real keys yet)*
- [x] `comply/gate_image.py` (G1) — free moderation + VLM rubric + colour count *(not run for real yet)*
- [x] `comply/ip_check.py` — a ban list of proper names
- [x] Regression suite of 30 scripts with known right/wrong outcomes → `tests/regression/` *(30/30 cases, not run for real yet)*
- [x] `comply/watcher.py` — 3 RSS feeds + 4 HTML diffs + 2 headless diffs *(has run for real, baseline of 18 sources)*

**Exit condition:** the regression suite runs clean, and when an original Tấm Cám script is pushed
through the pipeline it must be **rewritten**, the rewrite must pass the gates, and the fish-sauce ending
(kết làm mắm) must **be gone**, not euphemised.

---

## Week 5 — Distribution

- [x] `publish/youtube.py` — OAuth, upload, thumbnail, playlist, multilingual titles *(not run for real yet)*
- [x] Flags `status.selfDeclaredMadeForKids` and `status.containsSyntheticMedia`
- [x] The **Private → wait for Checks → publish** flow *(D-021: waiting = processing finished + a 2 h window)*
- [x] `publish/tiktok.py` — confirmation queue, one screen one button, `is_aigc` flag *(not run for real yet)*
- [x] Handle 429 (stop the upload queue for the day, no continuous retrying)
- [ ] Posting schedule by audience time zone

**Exit condition:** the video is on the channel. It may still be private if the audit is not done, that is fine.

---

## Weeks 6–7 — Observation and advisor

- [x] `observe/yt_reporting.py` — ingest CSVs every night, including the backfill accumulated since week 1 *(not run for real yet)*
- [x] `observe/yt_analytics.py` — per-video retention curve *(not run for real yet)*
- [x] `observe/tiktok_poll.py` — poll and compute deltas *(not run for real yet)*
- [x] `observe/enforcement.py` (G3) — poll new videos in their first 7 days
- [x] `advise/rules.py` — diagnostic ruleset → `findings` table
- [x] `advise/report.py` — morning report via Telegram *(email: not yet)*

**Exit condition:** every morning a report arrives that, once read, tells you what to do.

---

## Week 8+ — Trends and the feedback loop

- [x] Scan `videos.list?chart=mostPopular` across regions, accumulating our own dataset *(not run for real yet)*
- [x] Mine YouTube autocomplete for niche phrases
- [x] Trend scoring formula, with a channel-match component *(D-026)*
- [ ] Review TikTok Creative Center 20 minutes a week (manual, no API)
- [x] A rule that blocks the queue by itself when the last 7 videos use the same spot colour *(finding spot_color_streak → the worker stops, D-024)*
- [ ] *If the numbers are clear enough:* step up to deterministic animation for the scene type that retains best

**Exit condition:** next week's topic is suggested by data, and you find the suggestion reasonable.

---

## Not done in this phase

- **Deterministic animation.** Technically right but wrong in timing. Still pictures plus
  Ken Burns are enough to answer the only question worth asking in the first two months:
  does anyone watch. See `docs/07-MOTION.md`.
- **AI image-to-video.** See `docs/07-MOTION.md` — there is a hard policy block, not
  only a quality problem.
- **Self-hosted GPU.** 7–75 times more expensive than the API at this volume.
- **A web dashboard.** A report pushed through Telegram is enough. Do not force yourself to open a page
  to read the numbers.

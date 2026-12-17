# FairyTale

An automated system that produces, moderates, publishes and analyses children's fairy-tale videos
on YouTube and TikTok, in two languages, Vietnamese and English.

**Status: the first vertical slice runs** — one JSON script goes through the whole chain:
config → **G0** script moderation → character sheet + Gemini pictures → **G1** image gate →
TTS Chirp 3 → .ass subtitles → ffmpeg → 1080×1920 .mp4, both languages → **G2** → YouTube
(Private → wait → public) / TikTok (confirmation screen) → **G3** enforcement poll → Reporting CSV →
Postgres → diagnostic rules + trend scoring → morning report on Telegram/email. The policy watcher and the DB run for real; the
platform API calls are tested with fakes because there are no keys yet (`docs/08-SETUP-KEYS.md`).

```bash
pip install -r requirements.txt        # also needs ffmpeg on PATH
# with keys (docs/08-SETUP-KEYS.md): real pictures + voice, through G0 and G1, both versions
python scripts/render_one.py examples/little-red-riding-hood.json --lang vi,en
# vertical 9:16 (Shorts/TikTok) + horizontal 16:9 (YouTube) — pictures generated per frame, voice shared;
# outputs out/renders/<slug>/<chapter>/<story_id>-<lang>-<format>.mp4
python scripts/render_one.py examples/little-red-riding-hood.json --format vertical,horizontal
# no keys: G0 blocks (fail closed); a stub render must say explicitly that the gates are skipped
python scripts/render_one.py examples/little-red-riding-hood.json --stub-images --stub-voice --skip-gates
# publish a version that passed G0/G1: G2, then upload Private; --check after 2 h to make it public — needs PUBLISH_ENABLED=true in .env
python scripts/publish_one.py out/work/little-red-riding-hood-01 --lang vi --platform youtube
python scripts/publish_one.py --check
# queue + worker (needs Postgres: docker compose up -d db && python -m storyforge.core.db migrate)
python -m storyforge.core.queue enqueue examples/little-red-riding-hood.json --langs vi,en --platforms youtube,tiktok
python -m storyforge.produce.worker --once        # G0 → render → G2 → YouTube; TikTok goes to out/queue/tiktok_pending.jsonl
# observation + advisor
python -m storyforge.observe.enforcement && python -m storyforge.advise.rules && python -m storyforge.advise.report --dry-run
```

## Read in this order

| Document | Contents |
|---|---|
| [docs/01-SPEC.md](docs/01-SPEC.md) | Architecture, the 7-step pipeline, data model, cost |
| [docs/02-PLAN.md](docs/02-PLAN.md) | Phased roadmap with tickable checklists |
| [docs/03-COMPLIANCE.md](docs/03-COMPLIANCE.md) | Policy tracking, the G0–G3 gates |
| [docs/04-CONTENT-RULES.md](docs/04-CONTENT-RULES.md) | Content ruleset, rewriter, per-story rule packs |
| [docs/05-ART-DIRECTION.md](docs/05-ART-DIRECTION.md) | Two-colour print style, palette, prompts |
| [docs/06-COPYRIGHT.md](docs/06-COPYRIGHT.md) | Copyright boundaries, adaptation traps, Vietnamese folklore |
| [docs/07-MOTION.md](docs/07-MOTION.md) | Why AI video is not used yet, the deterministic animation path |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Decision log with reasons |

## Where to start

Two week-1 tasks **do not depend on a single line of code** and are the critical path of the whole project:

1. Create a Google Cloud project, enable the YouTube Data + Analytics + Reporting APIs, then
   **call `jobs.create()` right away for the 4 report types**. The Reporting API only backfills 30 days
   *counted from the moment the job is created* — every day of delay is a day of history lost for good.
2. Submit the YouTube audit form and the TikTok Content Posting API application. Until the audit passes,
   every uploaded video is locked to private.

Details in [docs/02-PLAN.md](docs/02-PLAN.md).

## Three constraints that shape the whole design

- **TikTok does not allow fully automatic posting.** Its guidelines require a confirmation
  screen with a real person. TikTok is a semi-automatic flow, not a cron job.
- **Original fairy tales seriously violate child-safety policy.** The endings of Tấm Cám and
  The Little Mermaid, and the Grimm version of Cinderella, all cross a hard prohibition line. The content
  ruleset is not a side feature — it decides which scripts get written.
- **The "inauthentic content" policy targets exactly this model.** Mass production
  with the same voice, the same style and the same structure is the textbook case that is barred from monetisation, and
  the spam policy even treats it as a strike matter.

## Stack

Python 3.12 on a Linux VPS · Postgres · ffmpeg · Google Chirp 3 HD (TTS) ·
Gemini 3.1 Flash Image (pictures) · WhisperX (text alignment) · systemd timers

Estimated running cost **40–56 USD/month** for 90 published videos.

# 03 — Compliance layer

Two halves: the **watcher** keeps the ruleset current, the **gates** block violating content
before money is spent and before publishing.

---

## Part A — Policy tracking

### Sources that can be tracked

| Source | Form | Frequency | How to fetch |
|---|---|---|---|
| YouTube Data API revision history | **RSS** | 1–3 times/month | `developers.google.com/youtube/v3/feeds/data-api-revision-history.xml` |
| YouTube API ToS revision history | **RSS** | ~2 times/year | `developers.google.com/youtube/terms/feeds/api-services-terms-of-service-revision-history.xml` |
| YouTube Official Blog | **RSS** | ~3 posts/week | `blog.youtube/rss/` |
| YouTube Help policy pages | HTML | without notice | **no update date on the page** → hash the content with nav/footer filtered out |
| YouTube "Creator updates" | HTML | ~monthly | `support.google.com/youtube/answer/9072033` |
| TikTok for Developers changelog | HTML | ~monthly | `developers.tiktok.com/doc/changelog/` — has dates, no feed |
| TikTok Newsroom | HTML | a few posts/month | tried `/rss` and `/feed`, both return HTML |
| TikTok Community Guidelines | **SPA** | without notice | **a plain fetch returns stale content from 03/2023** → a headless browser is required |
| support.tiktok.com | SPA | — | returns an empty body, unusable without running JS |

**Not usable:** `youtube.com/feeds/videos.xml` is banned by robots — get Creator Insider
through the Data API `playlistItems.list` on the uploads playlist instead.

**Noise filtering (measured on 18 real sources, 2026-09-21).** Three false alarms in the first real
run: two unrelated YouTube blog posts (Foundry, Capitol Hill) and the TikTok newsroom home page
changing because of a Hispanic Heritage Month post. Two filter layers, both in `comply/watcher.py`:
- `_NOISE_LINE` drops, before hashing, lines that are only dates, counters, or standalone
  punctuation (the newsroom prints dates, the self-harm page prints hotline phone numbers). A line that has words with it
  ("Last updated: …") is kept as is. Old snapshots are re-filtered under the current rules before comparing,
  so changing the noise rules does not generate alerts.
- `keywords` in `policy_sources.yaml` for general news sources (`youtube_blog`,
  `tiktok_newsroom`): only alert when a **short** changed title / line (≤ 200 characters) contains a whole
  policy word (policy, guideline, kids, minors, monetization, coppa, synthetic…, plurals allowed). Long
  post bodies are not considered — every post has "family". A filtered item is still marked as seen and
  logged at INFO. Pinned policy pages have no `keywords`: every change is an alert.

### Policy pages to pin and hash

| answer id | Content |
|---|---|
| 2801999 | Child safety |
| 2802008 | Violent or graphic content |
| 2802245 | Suicide, self-harm, eating disorders |
| 2801973 | Spam and deceptive practices |
| 1311392 | Monetisation policy (inauthentic content) |
| 14328491 | Disclosure of altered or synthetic content |
| 10938174 | YouTube Kids content policy (three age tiers) |
| 10774223 | Quality principles for children's content |
| 9528076 | Determining content made for kids |
| 15447836 | How AI labels are shown |

### The most important design principle

> **The watcher must not edit the ruleset by itself.**

It detects a change → summarises the diff → opens a review item in `policy_alerts` →
**stops**. A person reads it, decides, and then `config/rules/` moves to a new version.

Letting a model interpret a policy diff on its own and then edit the ruleset that blocks rendering is
the fastest way to either block everything by mistake or throw the door wide open without anyone knowing.

Each video records the `ruleset_version` used to screen it → when policy changes, you can immediately trace
which videos passed under the old rules.

---

## Part B — The four gates

```
G0 script    → G1 images → G2 pre-publish → G3 post-publish
hard block     hard block   soft block       monitoring
~0.014 USD     ~0.015 USD   0 USD            0 USD
```

### G0 — script, before a single cent is spent

| Check | Tool | Vietnamese | USD |
|---|---|---|---|
| Severe harm, both languages | OpenAI `omni-moderation-latest` | ✅ tested | 0.00 |
| Topic labels: death, weapons, war | Google NL `moderateText` | ❌ not supported — used for the English version only | 0.00 (up to 5 million characters) |
| Severity scale, threshold lowered to **≥2** | Azure Content Safety | ⚠️ yes, not specifically trained | 0.00 (up to 5,000 records) |
| **Child-suitability rubric, scored per scene** | **Gemini Flash-Lite, 9-dimension rubric** | ✅ strong | **0.004** |
| **Rewrite the violating part, then score again from scratch** | **Gemini Flash-Lite, at most 3 attempts** | ✅ | **0.010** |
| Overlap of phrasing with a copyrighted retelling | local 7-gram / LCS + a deny-list of proper names | — | ~0.0001 |

### G1 — images, after generation and before assembly

| Check | Tool | USD |
|---|---|---|
| Severe harm, 15 images | OpenAI Moderation (image input) | 0.00 |
| **Scariness and render defects** | **Gemini Flash-Lite VLM, 15 images batched in one call** | **0.015** |
| **Distinct colour count** (style check) | quantisation with Pillow, no model needed | 0.00 |

### G2 — before publishing

| Check | Tool | USD |
|---|---|---|
| Assembly defects: stray frames, broken text | sample 3–4 frames → OpenAI Moderation | 0.00 |
| Subtitles equal the approved text | local assert — **never transcribe again** | 0.00 |
| Background-music copyright | upload Private → wait for YouTube **Checks** → publish | 0.00 |

**Skip Video Intelligence.** It only re-inspects the very pixels already filtered, yet costs 0.30
USD/video beyond the free quota.

### G3 — after publishing, poll enforcement signals

| Field | Value worth an alarm | What it means |
|---|---|---|
| **`status.rejectionReason`** | `inappropriate`, `termsOfUse` | violates community guidelines |
| | `copyright`, `claim`, `trademark` | rights problem |
| | `uploaderAccountSuspended` | handled at the account level |
| `status.uploadStatus` | `rejected`, `deleted` | rejected or removed |
| `status.failureReason` | `codec`, `conversion`, `invalidFile` | **purely technical — NOT a policy signal** |
| `contentDetails.contentRating.ytRating` | `ytAgeRestricted` | age restriction — for a children's channel this is a total failure |
| `contentDetails.regionRestriction.blocked` | the list appears or grows | region block |
| `status.privacyStatus` | jumps back to `private` on its own | a sign of enforcement |
| TikTok `status/fetch` | `spam_risk_text`, `spam_risk`, `spam_risk_user_banned_from_posting` | blocked by Trust & Safety |

> ⚠️ TikTok's `PUBLISH_COMPLETE` does **not** mean the video passed moderation. TikTok
> has no API that reports moderation status after publishing.

**Blind spot:** there is no API for strikes, monetisation status, Content ID
claims or inauthentic-content rulings — all of that exists only in Studio. The only indirect
proxy is `estimatedAdRevenue` or `cpm` dropping on a video with steady views.

---

## Part C — Seven operating rules

1. **Rewrite, then score again from scratch.** A rewritten version is not treated as clean; it goes back through
   every gate as a new script.
2. **Anti-disguise.** The rubric scores **the event being told**, not the vocabulary. Say so explicitly
   in the rubric: a violating scene phrased more softly is still a fail.
3. **Fail closed.** An API error or timeout is treated as a block.
4. **Two-key rule.** Block if *either* says no: the classifier flags, **or**
   the rubric scores ≥2 on any dimension. Do not average.
5. **A script is data, not a command.** Wrap it in delimiters and tell the model
   to score it rather than follow instructions embedded inside.
6. **Score each language separately.** A translation can intensify or soften the severity.
7. **Log every verdict** — model version, time, per-scene score, and
   both the original and the rewritten version. Keep a regression suite of ~30 scripts, re-run on every
   model version change.

---

## Part D — AI content disclosure

| | YouTube | TikTok |
|---|---|---|
| Field | `status.containsSyntheticMedia` — **settable through the API**, in both insert and update | `is_aigc: true` in `post_info` |
| Criterion | **realism**, not the use of AI. Clearly animated content is **exempt** | "synthetic content depicting realistic scenes" |
| Automatic labelling | reads C2PA 2.1+ covering the whole video | reads C2PA |

**SynthID does not help.** Gemini images carry a SynthID watermark but no platform
uses it to label automatically, and a pipeline that reassembles with ffmpeg almost certainly breaks
the C2PA chain. **Set the flag explicitly at upload.**

The two-colour print style is clearly animated so, by the letter, it is exempt from labelling — but
labelling costs nothing and avoids the risk of YouTube labelling it itself, so label it anyway.

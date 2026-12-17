# 07 — Motion: why AI video is not used yet

**Conclusion: do not move the pipeline to AI image-to-video.** Intuition says that a flat picture
with little detail makes it easier for a video model to hold the character. In practice the opposite is true — this style is
the *worst* case for AI video.

## Two hard blocks, more important than quality

1. **Veo 3.1 cannot be used for stories with child characters.** Google's documentation states plainly:
   image-to-video, interpolation and reference images only run with
   `personGeneration: allow_adult` — that is, they **exclude children** — and there is no
   `allow_all` path for image-to-video. Non-photorealistic animation is not exempt either.
   There is an allowlist request mechanism but it is manual, with no SLA.
2. **This layer is not yet stable enough to build a production line on.** The Sora 2 API shuts down
   on 24/09/2026. The last four Wan releases are API-only, with no weights released.

## Four technical reasons

| Problem | Detail |
|---|---|
| **The prior is realistic physics** | Video models learn mostly from real footage so they internalise "real-world physics". Animation **deliberately violates physics**. The model either flattens the exaggeration for smoothness, or collapses under style variation |
| **Line boil** | A hard black ink line either lands on exactly the same pixel in the next frame, or **visibly jitters**. A flat picture has **nowhere to hide** inconsistency between frames |
| **Color crawl** | Large flat areas of colour are the harshest surface for noise — a tiny hue shift shows as flicker. An ivory paper background filling a 1080×1920 frame is the largest flat area possible |
| **Drift toward photorealism** | Lightricks itself writes in the LTX documentation that the model "may start in the right style and gradually drift toward photorealism", and recommends keeping clips at 2–4 seconds and adding the negative "not photorealistic". That is the provider saying up front that the model will add volume on its own |

In addition: **smooth is wrong.** Even when it succeeds technically, the model produces smoothly
interpolated motion. The two-colour print aesthetic reads the way it does partly because of held poses and the cutting rhythm.

And on resolution: we need 1080×1920, but every model tuned for 2D animation is
open source, needs rented GPU, targets Japanese anime, and tops out at 720p.

---

## In exchange: this style gives us what AI video is trying to imitate

Every character-holding feature of a video model is an attempt to **approximate** what we already have
for free: reusing exactly one PNG file.

And because the palette is **closed** — black, one spot colour, ivory paper — we can **separate layers with a plain
colour threshold** in Pillow or OpenCV. No matting model, no chroma
key, fully repeatable. A watercolour picture does not allow that.

## The deterministic animation path (phase 2)

| Tool | Headless Linux | Used for | Note |
|---|---|---|---|
| **python-lottie** | ✅ pure Python | Build motion in code, export straight to MP4/WebM/PNG | **Vector, so lines stay mathematically intact — boil is zero by design.** Exporting video needs extra `cairosvg`, `opencv` |
| Remotion | ✅ Node + headless Chrome | Build with React | ⚠️ source-available, not open source — free for individuals and organisations of ≤3 people |
| Synfig CLI | ✅ separate package with the GUI | Vector cutout with real bones | Unclear whether it runs without X11 — must be tried in a container |
| **Rhubarb Lip Sync** | ✅ Linux CLI | Mouth-shape matching | **Works for Vietnamese** via `--recognizer phonetic`, which is language-independent. 9 mouth shapes A–F + G, H, X |
| ffmpeg multi-layer overlay | ✅ | Multi-layer parallax, 2.5D depth | Each layer's coordinates are an expression in `t` |
| Blender headless | ✅ | A true multiplane camera | Use Cycles or Workbench to be safe |
| Rive | ❌ | — | **No official headless render path.** Ruled out |

There is no mature Python library for Spine-style 2D bones running server-side —
but **none is needed**. For flat cut-out pictures a "joint" is just a rotation
about a pivot; nesting the layers in python-lottie is enough.

**Done (2026-09-22, D-037; fps updated 2026-09-24, D-042):** neither python-lottie nor Synfig is used —
the rig is hand-written numpy + Pillow (`animate/rig.py`, `motion.py`, `puppet_render.py`): one rig image per character,
keypoints from Gemini vision, Voronoi by bone, affine FK, a PNG sequence at exactly `render.fps` (25 fps 1:1 — D-042,
formerly 12 fps with frames held "on twos"); ffmpeg only overlays and does the camera. The "smooth is wrong" point above applies to
AI interpolation; cut-out motion with held poses still has the right character — it just no longer holds frames at a cadence mismatched with the fps.

## But do not do it now

*(History — done earlier than planned because a real render showed that standing-still characters were unwatchable.)*

Deterministic animation is the right upgrade, not the first build. Still pictures plus
Ken Burns are enough to answer the only question worth asking in the first two months: **does anyone
watch**. Building a whole animation line before knowing that is optimising the wrong thing.

Put it at week 8 onward, after the daily report has shown which videos retain viewers —
then animate those scene types first.

When it is done, image cost rises moderately: only scenes with motion need layer separation, about
5 of 15 scenes, that is ~5 extra calls per story — about **7 USD/month**. The motion cost
is almost zero, against 0.10–0.40 USD per second for AI video.

## Where AI video still deserves a place

Elements that are **not characters**, where line jitter does not show or is even a plus:
drifting clouds, water surface, fire, falling leaves, smoke. Generate them separately as elements on a green background, key them out,
and layer them over the deterministic scene. 2–4 second clips, cheap, and the flat-area problem does not apply to
a small moving element.

## If you want to verify it yourself

A bounded experiment of ~20 USD: run three real frames through **Kling 3.0 Pro**
(0.112 USD/second, accepts both `start_image_url` and `end_image_url`) and **Luma Ray3.2**
(up to 16 keyframes per clip), at 3–5 seconds, **supplying both the first and the last frame** so the model
only has to interpolate — the most tightly constrained mode and the best chance.

Score exactly two things: do the ink lines jitter, and does the spot colour shift in hue.

**Do not start with Veo** — the policy will block it before you can evaluate it.

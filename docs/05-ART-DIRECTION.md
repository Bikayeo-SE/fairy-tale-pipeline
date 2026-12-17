# 05 — Art direction

**Two-colour print in the style of late-20th-century Vietnamese primary-school textbooks.**
Black ink lines, a single flat patch of colour, an ivory paper background — the visual language of the
1980s–1990s when offset printing only allowed two colours.

## Why this style

Four reasons, only one of them aesthetic.

1. **Policy safety.** Every provider tightens as realism rises, and child
   characters are where they tighten most. Flat line art keeps us as far from that zone as possible.
   In addition: YouTube exempts clearly animated content from the synthetic-content label.
2. **Characters drift far less.** Black lines + flat patches have fewer degrees of freedom than a picture with
   volume and lighting. Less for the model to improvise means less to drift across 15 scenes.
   This is the most expensive problem in the pipeline, and this style makes it cheaper.
3. **Adults are the ones who press the button.** Children watch, but parents aged 30–45 choose and
   share — and to them this style evokes something no glossy AI rendering can.
4. **A deliberate art direction.** The inauthentic-content policy explicitly allows
   "using AI to visualise a character and a story that you thought up". A
   style chosen for reasons is evidence; the default AI look is not.

## But it makes the variation requirement HARDER, not easier

The spam policy gives as a verbatim example "a channel that uses exactly one background track and repeated AI
imagery across many videos". A beautiful fixed style is still a fixed style.

**The answer lies in the printing technique of the time: rotate the second colour per story.**
In two-colour books of that era every book had its own spot colour. One colour per story is real
variation, visible at a glance, while still keeping a single house style.

Record that colour in `stories.spot_color` and let the variation check read it
(see `docs/03-COMPLIANCE.md` and `config/style.yaml`).

## Palette

```
# paper and ink — fixed
paper      #F2EAD8   warm ivory, no yellower or it looks muddy on a phone
ink        #1A1A1A   near-black, not pure black

# spot colours — rotated per story
blue       #2E5FA3
rust       #A6462E
green      #2F6B4F
indigo     #4A4A7A

# absolutely not
gradient · volumetric shadow · heavy paper texture · a third colour · text inside the picture
```

## The fixed prompt suffix for every scene

```
late-20th-century Vietnamese primary-school textbook illustration,
two-colour offset print,
even, clear black ink lines,
a single flat patch of colour {spot_color},
ivory paper background,
no gradient, no volumetric shading, no texture,
no text in the picture,
vertical composition, character in the centre of the frame,
leave empty space above and below
```

The empty space above and below is to leave room for subtitles in the 9:16 frame.

## Four REQUIRED technical adjustments

| Adjustment | Why |
|---|---|
| **Thicken the lines compared with the original print** | The thin lines of a paper print **vanish on a phone screen**. The original is held 30 cm from the eye; the video is watched in a 6-inch vertical frame. Ask for thick, even lines in the prompt itself, and check by eye at real size |
| **Tighten the Ken Burns amplitude to `z` 1.0→1.15** | Zooming in blurs thin lines — a weakness specific to line art compared with pictures with volume. Compensate with more horizontal panning. Less motion with sharp lines beats more motion with blur |
| **Consider generating at 2K** | If you still want heavy Ken Burns: image cost rises to **34.09 USD/month** instead of 22.63. In most cases, keeping 1K and tightening the zoom is the better choice |
| **Count colours, block automatically** | The model very often adds volume and gradients on its own even when the prompt forbids them. Add a cheap check to G1: **quantise the image and count the distinct colours**; above the threshold, render again. One of the rare style checks that runs in a few lines of code, with no model |

## Copyright boundary

**A style is not protected** — imitating the visual language of an entire printing era
is entirely legal, and that is exactly what we are doing.

But **the specific pictures in a book are copyrighted works** of the illustrator and the
publisher. Two things to avoid:

- Do not put photos of book pages in as reference images for the character sheet.
- Do not put an illustrator's name, a book title or a publisher's name in a prompt.

Describe the style by **technical features** — two-colour print, ink lines, flat patches — and not
by whose work it resembles.

## Note for step 02

**The character sheet must be drawn from the start in exactly this style.** If the reference image
carries a different style, it will pull every scene off in that direction and it will take many render rounds
to find out why.

## The second style: `gems-cutout`

2D cut-out animation: characters are flat patches of colour with a thin dark outline, simple round faces; a gouache background with brush texture.
Each story has a `palette_key` (6 palettes in `style.yaml styles.gems-cutout.palettes`, 5–6 earth-tone colour codes; magenta
`#FF00FF` is the key colour so it is banned). Prompts describe technique only — no studio name, series, or director, no reference images
from films (P-3 applies to the style, not only to characters). Poses face right; when placed on the right side of the
frame, both the pose and the mouth anchor are flipped horizontally. Choose the style with `style_key` in the script.

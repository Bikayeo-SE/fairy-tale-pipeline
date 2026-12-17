# Licences of the 3D character meshes

This directory is NOT in git (`.gitignore:30` blocks `assets/cast/base/*.glb`, line 16 blocks `*.png`).
Only this file is committed — it is a record so a later person can re-download exactly the right asset, not a distribution.

## child_girl.glb

- **Source:** https://kenney.nl/assets/mini-characters — the "Download" button → "Continue without donating"
  downloads `kenney_mini-characters.zip` directly from kenney.nl (not via itch.io).
- **File taken out:** `Models/GLB format/character-female-a.glb` in the zip, renamed to `child_girl.glb`.
- **Author / publisher:** Kenney (www.kenney.nl) — the "Mini Characters" pack (1.0),
  creation date given in the pack's `License.txt`: 17-07-2024.
- **Licence:** **CC0 1.0** (Creative Commons Zero) — http://creativecommons.org/publicdomain/zero/1.0/
  The pack's `License.txt` states verbatim: "You can use this content for personal, educational, and
  commercial purposes" and "Support by crediting 'Kenney' or 'www.kenney.nl' (this is not a requirement)".
- **Download date:** 2026-09-28
- **sha256 zip:** `9e1d48e6d7b8479ebbe84df71eb5bd8e1b3f0da546dea641890dccc8a02d0999`
- **sha256 child_girl.glb:** `8cfcff43460da8b421f2a7fdfb43ec177321cad2746db9497cbf128d5806e2a8`

### Accompanying texture — REQUIRED

This GLB **does not embed its texture**: it references `Textures/colormap.png` by relative path.
Without that file Blender still finishes the import but prints `ERROR: Missing image file`. Copy
`Models/GLB format/Textures/colormap.png` from the same zip to `assets/cast/base/Textures/colormap.png`.

## kenney_female_b.glb and kenney_female_c.glb

- **Source:** the SAME zip `kenney_mini-characters.zip` as `child_girl.glb` above — not downloaded again. The zip's
  sha256 was re-checked on 2026-09-28 and matches `9e1d48e6…0999`.
- **Files taken out:** `Models/GLB format/character-female-b.glb` → `kenney_female_b.glb` (archetype
  `child_girl`, replacing female-a since D-052) and `character-female-c.glb` → `kenney_female_c.glb` (archetype
  `elder_woman`). Named after the SOURCE, so `child_girl.glb` is not overwritten.
- **Licence:** CC0 1.0, as above (the pack's `License.txt`).
- **sha256 kenney_female_b.glb:** `2288438e7baf9acc91a870c82dc00d66710bb486592cfc3474ef8ed93a03863a`
- **sha256 kenney_female_c.glb:** `3cd9e1b5d6409fce0ba1af617d9e008c3069493185a4c100f49fb99a2626a055`
- Shares `Textures/colormap.png` with `child_girl.glb` — compared byte for byte, identical.

**Why female-a is no longer used for the little girl:** `character-female-a` was designed by Kenney to HOLD CRUTCHES
(the pack's `Previews/character-female-a.png` image). The two bars at the ends of the arms are not packaging junk but
a deliberate support aid; the pack's `walk` clip swings them like arms, and the story describes a girl in a "red
hood, coarse cloth dress, wicker basket".

## cube_pets/animal-fox.glb (archetype `wolf`)

- **Source:** https://kenney.nl/assets/cube-pets — direct download of
  `https://kenney.nl/media/pages/assets/cube-pets/44e58e945f-1774520254/kenney_cube-pets_1.0.zip`
  (2,812,444 bytes) on 2026-09-29, the user having approved the download beforehand.
- **Author / publisher:** Kenney (www.kenney.nl) — the "Cube Pets" pack (2.0), `License.txt` gives the creation date
  26-03-2026.
- **Licence:** **CC0 1.0**. Checked in TWO places (the Quaternius lesson below): the pack page says "Creative Commons
  CC0", and the site-wide support page (https://kenney.nl/support) says every asset on an asset page is public
  domain (CC0), with no exception stated. The `License.txt` in the zip says CC0.
- **sha256 zip:** `b3bdc99a2ec92c687b875718c5d01e9231d2711ed0e2845f295b474bb42a1283`
- **Files taken out:** `Models/GLB format/animal-fox.glb` → `cube_pets/animal-fox.glb`, and
  `Models/GLB format/Textures/colormap.png` → `cube_pets/Textures/colormap.png`.
- **A SEPARATE DIRECTORY is required:** Cube Pets' `colormap.png` atlas is a DIFFERENT file from the Mini
  Characters atlas yet has the same name, and both .glb files reference `Textures/colormap.png` by relative path — if they
  share a directory, one of the two gets the wrong colours and no error is raised.
- **Why a fox and not a dog:** the pack has no wolf; the fox has pointed ears and a bushy tail — the closest shape to a wolf.
  The fur colour is changed to grey through `atlas_cells` (config/cast/wolf.yaml).

## Why Quaternius is NOT used, even though the project documents propose it

Step 0 of the stage3d GPU checklist plan and the risk table of the stage3d design document both say
"Prefer true CC0 (e.g. Quaternius)". Re-checked on 2026-09-28:

- Quaternius's site-wide licence page (https://quaternius.com/license.html, updated 28/08/2026)
  **is no longer CC0**. It is the "Quaternius Asset License (QAL) v1.0": it allows commercial use and does not require
  attribution, **but** Quaternius keeps all intellectual-property rights (section 4) and **forbids redistributing the
  assets themselves**, even modified (section 3a).
- Individual pack pages still say `License: CC0`. The two statements conflict and it is unclear which one governs.
- In addition, every Quaternius download path goes through itch.io, which currently has a Cloudflare bot-verification gate.

Kenney is unambiguously CC0, has a canonical URL in the pack's own `License.txt`, and downloads directly — so
Kenney was chosen. If Quaternius is revisited later, the licence conflict above must be recorded here.

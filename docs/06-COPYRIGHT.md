# 06 — Copyright

> This is not legal advice. A lawyer should review it before the channel goes commercial.

## Root principle

The original stories are in the public domain, but **modern translations, character names
coined by film studios, and specific designs are not**. The copyright of a derivative work only covers
what was newly added, not the public-domain material underneath.

Grimm's rights expired 1859/1863, Perrault 1703, Andersen 1875 — long past life + 70 years.
**The original-language texts are public domain worldwide.**

But: **a modern translation is a separate copyrighted work.** The 1812 German text is
free; an English translation from 1987 is not.

**Only take from translations before 1930, or translate yourself from the original, or rewrite from the plot.**

## Free / protected table

| Element | Status | Note |
|---|---|---|
| Plot, setting, lesson | ✅ free | ideas are not protected |
| Generic character roles: a mermaid, a prince, a sea witch, dwarfs | ✅ free | stock characters |
| Traditional names: Cinderella, Snow White, Rapunzel | ✅ free | present in the original |
| **Glass slipper, pumpkin carriage** | ✅ free | **Perrault's, not Disney's** |
| The name "Ariel" for the mermaid | ⚠️ avoid | Andersen gave no name; Ariel belongs to the 1989 film |
| **The seven dwarf names: Doc, Grumpy, Happy, Sleepy, Bashful, Sneezy, Dopey** | ❌ hard block | **Grimm left the seven dwarfs UNNAMED**; these seven names were born in the 1937 film |
| Sebastian, Flounder, Scuttle, Triton, Ursula | ❌ hard block | characters the studio added in 1989 |
| Red hair + green tail + purple shell top, *together* | ❌ block | a protected combination of design; a mermaid with just a green tail is fine |
| The pale-blue ball gown of the 1950 Cinderella, the mice Jaq and Gus | ❌ block | the 1950 film |
| Elsa, Anna, Moana, Merida, the Tangled version of Rapunzel | ❌ hard block | original modern characters |

## Six prompt-writing rules

| ID | Rule |
|---|---|
| P-1 | Never mention a film studio's name or its characters' names in a prompt |
| P-2 | Never write "in the style of [studio]". Use a neutral technical description |
| P-3 | Describe a character **by features, not by resemblance to someone** — "a mermaid with silver-green hair and a turquoise tail", not "red hair, green tail, shell top" |
| P-4 | Give the seven dwarfs your own names, or none |
| P-5 | Avoid the colour + costume combinations in the table above, even when no character name is given |
| P-6 | Titles and cover images must not imply sponsorship by a film studio |

**The test of infringement is what the final image looks like, not the label written in the prompt.**

The machine-readable ban list is in `config/rules/ruleset-v1.yaml`, key `ip_denylist`.

## Vietnamese folk tales — Vietnamese law adds two obligations

Tấm Cám, Sọ Dừa and Thạch Sanh belong to no one and need no permission. But **Article 23 of the
Law on Intellectual Property** sets two obligations that US and European law do not have:

1. **Cite the origin**
2. **Preserve the authentic value** of the work

**How to handle it:** every Vietnamese folk-tale script must carry one credit line
on screen *and* in the narration:

> "Phỏng theo truyện cổ tích Việt Nam, kể lại cho thiếu nhi" (Adapted from a Vietnamese fairy tale, retold for children)

That line satisfies the citation obligation and also states clearly that this is an adjusted retelling — which
resolves the tension with the tier B rewrite rules in the same stroke.

Enforced through `ruleset.required_attribution` when `tale.origin == "vn_folklore"`.

## The real trap: modern retellings

*Kho tàng truyện cổ tích Việt Nam* by **Nguyễn Đổng Chi** is still under protection
until about **2034** (the author died in 1984, life + 50 years). The editions from Kim Đồng Publishing House and NXB Trẻ
are the same.

**Do not copy wording from any printed edition — rewrite from the plot.**

## Translation is not a way to launder copyright

Translating a modern English retelling into Vietnamese is a **derivative work**, that is,
an infringement of the author's translation right. Machine translation does not change that.

Three safe routes: (a) translate from the public-domain original, (b) rewrite from the plot — the plot
is not protected, (c) buy the rights.

## Background music

There is no public API to pre-check against YouTube Content ID — the Content ID API is
for partners only. **The official free substitute is the "Checks" step in YouTube's upload
flow**, which runs before publishing on a video that is Private.

The process: upload Private → wait for Checks → publish if clean. The result is not a final
ruling but it is the strongest signal available.

The root-cause approach: use the YouTube Audio Library (free, safe against Content ID) or a
library with a channel whitelist.

## Rhubarb Lip Sync

**Rhubarb Lip Sync** — MIT (Daniel Wolf). The binary is called via `subprocess` and is not distributed with the repo;
credit the source when packaging.

## 3D character mesh (the `--stage3d` path)

`child_girl.glb` is **Kenney "Mini Characters"**, the file `character-female-a.glb`, licence **CC0 1.0**
(http://creativecommons.org/publicdomain/zero/1.0/), downloaded directly from https://kenney.nl/assets/mini-characters
on 2026-09-28. Attribution is not required; Kenney says explicitly "this is not a requirement". The source, sha256 and
accompanying texture are recorded in full in `assets/cast/base/LICENSES.md`.

The asset itself is **not in git** (`.gitignore` blocks `assets/cast/base/*.glb` and `*.png`) — the repo only keeps
a record so it can be downloaded again, and does not distribute the asset.

**Quaternius was ruled out although the project documents once proposed it.** Since 28/08/2026 their site-wide licence is
"QAL v1.0", no longer CC0: they keep the intellectual-property rights and forbid redistributing assets even when modified, while
individual pack pages still say CC0 — two conflicting statements. The full reason is in `assets/cast/base/LICENSES.md`.

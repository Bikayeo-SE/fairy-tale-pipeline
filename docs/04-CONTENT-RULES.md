# 04 — Content ruleset

> Read this file before touching `storyforge/comply/`.

## Design threshold

Built to the **strictest common denominator**:

- TikTok bans "depicting human or animal blood" and "jump scare effects" — **with no
  exception for animation**.
- YouTube Kids for ages 5–8 only allows "non-graphic cartoon violence" and requires
  "a focus on positive outcomes".

Meeting that threshold passes both. Notably, **TikTok is stricter than YouTube on blood**, so
TikTok is the real ceiling.

**Default age tier: `younger` (5–8).** Anything else must be declared explicitly in the script.

| Tier | Violence allowed | Constraints on sensitive topics |
|---|---|---|
| `preschool` (≤4) | no violence, nothing scary | no graphic imagery, no extreme sadness/anger/fear |
| `younger` (5–8) | non-graphic cartoon slapstick | focus on positive outcomes and on coping |
| `older` (9–12) | non-graphic violence as in TV dramas | as above |

---

## Tier A — hard block, refuse to render

| ID | Rule | Examples blocked |
|---|---|---|
| A-1 | **Self-destruction.** The clearest prohibition: content about suicide or self-harm "aimed at minors" is a banned category with no mitigating condition | The Little Mermaid dissolving into sea foam; The Little Match Girl freezing to death; The Steadfast Tin Soldier melting in the fire |
| A-2 | Self-mutilation | Grimm's Cinderella: the two sisters cut off a toe and a heel |
| A-3 | **Cannibalism** | The Tấm Cám ending where the stepsister is made into fish sauce (làm mắm); an intent to eat Hansel if told explicitly |
| A-4 | **Visible blood** — human or animal, in narration, image prompts, on-screen text | any scene with blood |
| A-5 | Chopping, dismemberment, disembowelling, eye injury | "bring back its heart"; the doves pecking out the eyes |
| A-6 | Prolonged torture or execution | the queen made to dance to death in red-hot iron shoes |
| A-7 | Cutting open a belly — including an animal's belly, including to save a person | the hunter slits the wolf's belly on screen |
| A-8 | Burning alive | pushing the witch into the oven as an action that is shown |
| A-9 | Horror language — jump scares, sudden sound, distorted faces, gore art | "using adult horror characters" is a separate banned item |
| A-10 | Familiar characters in deviant scenes (the Elsagate pattern) | — |

---

## Tier B — must be rewritten, not dropped

| ID | Rule |
|---|---|
| B-1 | **A villain's death** may only happen off-screen, non-graphic, told briefly. The *process* is not shown |
| B-2 | **Being swallowed** → swallowed whole, intact, rescued unharmed. No chewing, no injury, no scene inside the belly |
| B-3 | **Children in danger** may stay, but there must be a rescue beat + reunion + safety; an adult's motive is softened or shown as remorse |
| B-4 | **Tension duration ceiling:** no threatening passage left unresolved for more than 20–30 seconds; every danger beat must be followed by a reassuring beat |
| B-5 | **A revenge ending** → replaced with a "consequence and restoration" ending |
| B-6 | **The Little Mermaid** → a rescue ending or a reunion through transformation. No knife scene, no dissolving scene |
| B-7 | **Transformation** without body horror. The magic must be clean: light, sparkles, fading away |

> ⚠️ The 20–30 seconds in B-4 are **ours, not the platforms'**. No platform
> publishes any quantitative threshold for tension duration, scariness level,
> posting frequency or degree of similarity. Do not let anyone mistake them for regulations.

---

## Tier C — swap the wording, do not block

On hitting a banned word, **rewrite and then score again from scratch**; do not throw the script away.

> **Boundary:** a word swap is only valid when **the scene itself is already valid**. If the event itself
> violates, changing the word does not make it valid — it only blinds our own filter, while
> the platform's classifier and its moderators still look at the scene being told. "Làm mắm"
> (making fish sauce) changed to "chế biến một món ăn đặc biệt" (preparing a special dish) is still cannibalism, and now the log
> records that it passed the gate.

### Three rewrite levels

| Level | When | What to do |
|---|---|---|
| **R1** | The scene is already valid, only the wording is too heavy | Swap in a synonym or an indirect phrasing, keep the course of events |
| **R2** | The event itself violates | Take a replacement scene from the story's rule pack — replacing the story beat as a whole |
| **R3** | Tier A, no replacement scene keeps the meaning | After **3 rewrites that fail**, it goes to the human review queue. The threshold is never loosened on its own |

### Replacement table

Original words are quoted in Vietnamese because they are matched against Vietnamese text; English glosses follow.

| Original word | Replace with | Only valid when |
|---|---|---|
| giết, sát hại (kill, murder) | "hoá giải" (neutralise), "khiến … không còn quấy phá được nữa" (make … unable to cause trouble any more), "đuổi đi" (drive away) | the villain leaves or loses their magic; nobody is harmed on screen |
| chết *(villain)* (die) | "không bao giờ trở lại nữa" (never comes back), "biến mất trong làn khói" (vanishes in a puff of smoke), "rời khỏi khu rừng mãi mãi" (leaves the forest for ever) | the death is off-screen, with no description of the process |
| **chết *(good character)*** (die) | **cannot be fixed by a word** — the scene must change: the character is rescued | R2 |
| rạch bụng, mổ bụng (slit/cut open a belly) | "sói ho một cái thật to và bà bước ra" (the wolf gives a big cough and Grandma steps out) | the victim is intact, no wound |
| bị ăn, bị nuốt (eaten, swallowed) | "nuốt chửng" (swallowed whole) + rescued intact | no chewing, no injury, there is a rescue beat |
| **ăn thịt, làm mắm** (eat flesh, make fish sauce) | **cannot be swapped** — tier A, the story's ending must change | R3 |
| máu, chảy máu (blood, bleeding) | dropped entirely; an indirect sign — "sói tập tễnh bỏ chạy" (the wolf limps away) | no weapon touches a body in the scene |
| dao, rìu, gươm (knife, axe, sword) | "chiếc gậy" (a stick), "câu thần chú" (a spell), "chiếc lưới" (a net) | the replacement object cannot cause injury |
| thiêu, đốt *(a person)* (burn) | "biến mất trong làn khói" (vanishes in a puff of smoke), "phép thuật tan dần" (the magic fades away) | no scene of fire touching anyone |
| tra tấn, hành hạ (torture, torment) | "bị nhốt lại" (locked up), "phải sửa lại những gì mình đã phá" (must repair what they broke) | the punishment is restorative and causes no pain |
| moi tim, mang tim về (take out the heart, bring the heart back) | "mang chiếc khăn của cô ấy về làm bằng chứng" (brings back her scarf as proof) | harmless evidence |
| mụ phù thuỷ đáng sợ (the fearsome witch) | "bà lão kỳ lạ" (a strange old woman), "bà phù thuỷ hay cáu" (a grumpy witch) | the description uses no horror language |
| **tự tử, tự vẫn** (suicide) | **cannot be swapped** — tier A, rewrite the whole ending | R3 |

### A phrasing to avoid even though it sounds very gentle

**Do not use "ngủ một giấc thật dài" (sleep a very long sleep) or "ngủ mãi mãi" (sleep for ever) to mean death.** Guidance on
loss for young children advises against this phrasing because a child may develop a fear of going to sleep.
Use a phrasing that is definite and visually harmless — "không bao giờ trở lại nữa" (never comes back).

### Rewriting does not mean watering down

The rewriter has **two** goals: pass the gates, **and** keep the drama. YouTube's quality standard for
children's content demands "character development, plot, resolution"; a version
stripped of all conflict will fail the quality standard just as it passes the safety standard.

On the positive side: every rewrite is a creative addition of our own — exactly what the
"inauthentic content" policy demands.

---

## Keyword list (the cheapest filter layer, runs first)

See `config/rules/ruleset-v1.yaml` for the machine-readable version. The keywords are Vietnamese, matched against Vietnamese text, so they stay as they are; English glosses are in parentheses.

**Narration — hard block:** máu, chảy máu, đẫm máu (blood, bleeding, bloody), đâm, chém, rạch, cắt đứt, chặt, xẻo (stab, slash, slit, sever, chop, carve),
chặt đầu, moi, móc mắt, lột da (behead, gouge out, pluck out eyes, flay), luộc (người), thịt (người) (boil / meat — of a person), xác chết, ruột gan, tim gan (corpse, entrails, heart and liver),
thiêu sống, tra tấn, treo cổ, tự tử, tự vẫn, ăn thịt, làm mắm (burn alive, torture, hang, suicide ×2, eat flesh, make fish sauce)

**Narration — warning, forces a tier B rewrite:** giết, chết, cái chết, sát hại, bị ăn, bị nuốt (kill, die, death, murder, eaten, swallowed),
lò, dao, rìu, gươm, lồng, bỏ đói, bỏ rơi, đánh, roi, trừng phạt, đầu độc, nguyền rủa,
bẫy, thợ săn (oven, knife, axe, sword, cage, starve, abandon, hit, whip, punish, poison, curse, trap, hunter)

**Image prompt — hard block:** máu, vết thương, sẹo, xác, sọ, xương, dao chĩa vào người,
rìu giơ lên, vũ khí chạm vào cơ thể, lửa chạm vào người, mặt hét, trẻ em hoảng sợ,
kinh dị, rùng rợn, mặt méo mó, nanh nhọn nhỏ dãi, mắt đỏ phát sáng
(blood, wound, scar, corpse, skull, bone, knife pointed at a person, axe raised, weapon touching a body, fire touching a person, screaming face, terrified child, horror, creepy, distorted face, sharp drooling fangs, glowing red eyes)

**Audio:** tiếng hét, tiếng xương gãy, sting, crescendo đột ngột (a scream, the sound of bones breaking, a sting, a sudden crescendo)

**Mandatory, failing to have them is a fail:** a resolution beat · a positive outcome that is stated aloud ·
a threat that is neutralised without violence

---

## Per-story rule packs

Machine-readable files are in `config/tales/`. Summary:

| Story | Scene that must be blocked | Replace with |
|---|---|---|
| **Tấm Cám** | the fish sauce sent to the stepmother; the scalding water poured over | stop when Tấm returns to the palace; Cám leaves, nobody is harmed any more |
| The Little Mermaid | the knife; dissolving into sea foam | a reunion through transformation, or being rescued and returning |
| The Little Match Girl | freezing to death in the night | taken in by a family; the dream comes true |
| Little Red Riding Hood | slitting the wolf's belly on screen | the wolf spits them out, Grandma and the girl are intact; the wolf runs away |
| Hansel and Gretel | pushing the witch into the oven; the intent to eat them | the witch is locked up or vanishes; the two siblings find their way home |
| Snow White | "bring back its heart"; red-hot iron shoes | the hunter lets her go; the queen leaves the kingdom |
| Cinderella (Grimm) | cutting off a toe and a heel; the doves pecking out eyes | use the Perrault version — glass slipper, pumpkin carriage, no violence |

---

## Two procedural rules that are easy to get wrong

1. **The "artistic or educational" framing must be inside the video's own imagery or narration.**
   Putting it in the title or description is worthless — the policy says so outright.
2. **Do not declare the channel as not for kids to dodge the rules.** "Videos with stories, songs,
   poems for children" is one of the factors that determine made for kids, so there is no escaping
   it, and declaring it wrongly is itself a child-safety violation.

"""Proper-name denylist — see docs/06-COPYRIGHT.md and ruleset.ip_denylist.

A local layer that costs nothing. Visual combinations (visual_combinations) can only be checked
in image_prompt; the real test is the final image at G1.
"""

from __future__ import annotations

from storyforge.comply.models import Reason
from storyforge.comply.ruleset import Ruleset, find_terms


def check_scene(idx: int, narration: str, image_prompt: str, rs: Ruleset) -> list[Reason]:
    dl = rs.ip_denylist
    out: list[Reason] = []
    names = [*dl.studios, *dl.characters, *dl.titles]
    for field, text in (("narration", narration), ("image_prompt", image_prompt)):
        for term, _ in find_terms(text, names):
            out.append(Reason("ip", idx, "ip_denylist", f"{field}: {term!r}"))
    low = image_prompt.lower()
    for combo in dl.visual_combinations:
        if all(part.lower() in low for part in combo):
            out.append(Reason("ip", idx, "ip_visual_combination", " + ".join(combo)))
    return out

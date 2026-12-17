"""Title / description / hashtags for one post: a template in publish.yaml, overridden by the script.

The source-attribution line (Article 23) is mandatory in the description for Vietnamese folk tales — but
docs/06-COPYRIGHT.md is explicit: putting it in the description is NOT enough, it must also be in the narration (G0 already checks).
"""

from __future__ import annotations

from dataclasses import dataclass

from storyforge.comply.ruleset import Ruleset
from storyforge.core.config import PublishTemplate, TaleConfig
from storyforge.ingest.script_parser import Script


@dataclass(frozen=True)
class Metadata:
    title: str
    description: str
    hashtags: list[str]

    @property
    def hashtag_line(self) -> str:
        return " ".join(f"#{h}" for h in self.hashtags)


def build(script: Script, tale: TaleConfig, lang: str, tpl: PublishTemplate, rs: Ruleset) -> Metadata:
    title = tale.title_vi if lang == "vi" else tale.title_en
    attribution = ""
    if tale.origin == "vn_folklore":
        attribution = rs.required_attribution.text_vi if lang == "vi" else "Adapted from a Vietnamese folk tale, retold for children."
    pm = script.publish
    t_over = getattr(pm, f"title_{lang}", None) if pm else None
    d_over = getattr(pm, f"description_{lang}", None) if pm else None
    hashtags = list(pm.hashtags) if pm and pm.hashtags else list(tpl.hashtags)

    fields = {"title": title, "attribution": attribution, "hashtags": " ".join(f"#{h}" for h in hashtags)}
    full_title = t_over or tpl.title.format(**fields)
    desc = d_over or tpl.description.format(**fields).strip()
    if attribution and attribution not in desc:
        desc = f"{desc}\n{attribution}"
    return Metadata(full_title[:100], desc, hashtags)

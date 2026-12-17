"""Topic scoring → `trend_scores` (runs after trends, before rules). Formula (D-026):

    score = w_g·growth + w_f·fit + w_s·(1 − saturation) + w_c·channel_match

- growth: how many times the topic appears (mostPopular titles + autocomplete suggestions) this week compared
  with last week, squashed to [0, 1] with (now − prev)/(now + prev + 1) and then shifted to 0…1.
- fit: 1.0 if a rule pack already exists (`slug`); 0.7 if public domain with no pack yet; 0 if it hits the
  ruleset's ip_denylist; not public domain → 0.
- saturation: mostPopular videos matching the topic within 7 days / saturation_cap, capped at 1.
- channel_match: 0.5 base + 0.5 × the share of the channel's published videos with the same `origin` (a new channel
  with nothing yet → 0.5).

Every scoring function is pure and testable; `run()` only queries and writes.

    python -m storyforge.advise.score
"""

from __future__ import annotations

import json
import logging
import sys
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from storyforge.comply.ruleset import Ruleset, load_ruleset
from storyforge.core import db as dbmod
from storyforge.core.config import ConfigError, TrendsConfig, TrendTopic, load_trends

log = logging.getLogger(__name__)


def _norm(s: str) -> str:
    """lower-case, strip diacritics (so "tấm cám" matches "tam cam")."""
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d")


def mentions(topic: TrendTopic, texts: list[str]) -> int:
    kws = [_norm(k) for k in topic.keywords]
    return sum(1 for t in texts if any(k in _norm(t) for k in kws))


@dataclass(frozen=True)
class TopicScore:
    key: str
    growth: float
    fit: float
    saturation: float
    channel_match: float
    score: float


def growth_score(now_count: int, prev_count: int) -> float:
    delta = (now_count - prev_count) / (now_count + prev_count + 1)  # −1 … 1
    return round((delta + 1) / 2, 4)


def fit_score(topic: TrendTopic, rs: Ruleset) -> float:
    names = {_norm(n) for n in (*rs.ip_denylist.characters, *rs.ip_denylist.studios, *rs.ip_denylist.titles)}
    # match on whole words so "doc" does not hit "dot" and "gus" does not hit "august"
    if any(set(_norm(k).split()) & names for k in topic.keywords):
        return 0.0
    if not topic.public_domain:
        return 0.0
    return 1.0 if topic.slug else 0.7


def saturation_score(matching_popular: int, cap: int) -> float:
    return round(min(1.0, matching_popular / cap), 4)


def channel_match_score(topic: TrendTopic, published_origins: list[str]) -> float:
    if not published_origins:
        return 0.5
    same = sum(1 for o in published_origins if o == topic.origin) / len(published_origins)
    return round(0.5 + 0.5 * same, 4)


def score_topic(topic: TrendTopic, *, now_texts: list[str], prev_texts: list[str], popular_now: list[str],
                published_origins: list[str], rs: Ruleset, cfg: TrendsConfig) -> TopicScore:
    w = cfg.scoring.weights
    g = growth_score(mentions(topic, now_texts), mentions(topic, prev_texts))
    f = fit_score(topic, rs)
    s = saturation_score(mentions(topic, popular_now), cfg.scoring.saturation_cap)
    c = channel_match_score(topic, published_origins)
    total = w.growth * g + w.fit * f + w.saturation * (1 - s) + w.channel_match * c
    return TopicScore(topic.key, g, f, s, c, round(total, 4))


# ---------------------------------------------------------------- query + write


def _texts(conn, since: datetime, until: datetime) -> tuple[list[str], list[str]]:
    """(all texts: titles + suggestions, mostPopular titles only) in [since, until)."""
    rows = conn.fetchall("SELECT source, payload FROM trend_raw WHERE captured_at >= %s AND captured_at < %s", (since, until))
    all_texts, popular = [], []
    for source, payload in rows:
        p = json.loads(payload) if isinstance(payload, str) else payload
        if source == "yt_most_popular":
            titles = [it.get("title", "") for it in p.get("items", [])]
            popular += titles
            all_texts += titles
        elif source == "yt_autocomplete":
            all_texts += list(p.get("suggestions", []))
    return all_texts, popular


def run(cfg: TrendsConfig | None = None, rs: Ruleset | None = None, now: datetime | None = None) -> list[TopicScore]:
    cfg = cfg or load_trends()
    rs = rs or load_ruleset()
    now = now or datetime.now(UTC)
    w = timedelta(days=cfg.scoring.window_days)
    with dbmod.connect() as conn:
        now_texts, popular_now = _texts(conn, now - w, now + timedelta(minutes=5))
        prev_texts, _ = _texts(conn, now - 2 * w, now - w)
        slug_origin = {t.slug: t.origin for t in cfg.topics if t.slug}
        origins = [slug_origin[slug] for (slug,) in conn.fetchall(
            """SELECT s.slug FROM publications p JOIN stories s ON s.id = p.story_id
               WHERE p.status IN ('public', 'tiktok_published')"""
        ) if slug in slug_origin]
        scores = [score_topic(t, now_texts=now_texts, prev_texts=prev_texts, popular_now=popular_now,
                              published_origins=origins, rs=rs, cfg=cfg) for t in cfg.topics]
        for sc in scores:
            conn.execute(
                """INSERT INTO trend_scores (topic, date, growth, fit, saturation, channel_match, score)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (topic, date) DO UPDATE SET growth = EXCLUDED.growth, fit = EXCLUDED.fit,
                       saturation = EXCLUDED.saturation, channel_match = EXCLUDED.channel_match, score = EXCLUDED.score""",
                (sc.key, now.date(), sc.growth, sc.fit, sc.saturation, sc.channel_match, sc.score),
            )
    return sorted(scores, key=lambda s: -s.score)


def suggestions(conn, cfg: TrendsConfig, day=None) -> list[tuple[str, float, str]]:
    """Top N topics of the day (default: latest) for the report: (key, score, note)."""
    row = conn.fetchone("SELECT MAX(date) FROM trend_scores") if day is None else (day,)
    if not row or row[0] is None:
        return []
    rows = conn.fetchall("SELECT topic, score, fit, growth FROM trend_scores WHERE date = %s ORDER BY score DESC LIMIT %s",
                         (row[0], cfg.scoring.top_n))
    out = []
    for topic, score, fit, growth in rows:
        if score < cfg.scoring.min_score_to_suggest:
            continue
        note = "rule pack already exists" if fit >= 1.0 else ("needs a rule pack" if fit > 0 else "DO NOT do — hits IP / not public domain")
        out.append((topic, float(score), f"{note}, growth {growth:.2f}"))
    return out


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for sc in run():
        print(f"{sc.score:.3f}  {sc.key:22s} g={sc.growth:.2f} f={sc.fit:.1f} s={sc.saturation:.2f} c={sc.channel_match:.2f}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

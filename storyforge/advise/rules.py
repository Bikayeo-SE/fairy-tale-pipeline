"""Diagnostic rules — read the metrics, produce `findings` (05:00 daily).

Each rule is a pure function that takes already-queried data and returns a list of Finding; `run()` only
handles querying and writing. Each (rule_key, publication_id) has at most one open finding; when a rule
no longer holds, its finding is closed (resolved_at). The variation thresholds come from ruleset.variation_checks
— OUR OWN NUMBERS, not the platform's (docs/04-CONTENT-RULES.md).

    python -m storyforge.advise.rules
"""

from __future__ import annotations

import json
import logging
import statistics
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from storyforge.comply.ruleset import Ruleset, load_ruleset
from storyforge.core import db as dbmod
from storyforge.core.config import ROOT, ConfigError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Finding:
    rule_key: str
    severity: str  # info | low | medium | high | critical
    action_text: str
    publication_id: str | None = None
    detail: dict = field(default_factory=dict)


@dataclass
class PubStats:
    """Metrics of the last 7 days for one YouTube post (already public)."""

    id: str
    story_id: str
    lang: str
    spot_color: str
    published_at: datetime
    views: float = 0
    impressions: float = 0
    ctr: float | None = None
    avg_view_pct: float | None = None
    duration_s: float | None = None


def _median(xs: list[float]) -> float | None:
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


# ---------------------------------------------------------------- pure rules


def rule_low_ctr(pubs: list[PubStats], min_impressions: int = 500, ratio: float = 0.6) -> list[Finding]:
    med = _median([p.ctr for p in pubs if p.impressions >= min_impressions])
    if med is None:
        return []
    return [
        Finding("low_ctr", "medium",
                f"CTR {p.ctr:.1%} is well below the channel level ({med:.1%}). Change the thumbnail (another scene, a clearer character) or the title.",
                p.id, {"ctr": p.ctr, "median": med, "impressions": p.impressions})
        for p in pubs if p.impressions >= min_impressions and p.ctr is not None and p.ctr < med * ratio
    ]


def rule_low_retention(pubs: list[PubStats], min_views: int = 200, ratio: float = 0.7) -> list[Finding]:
    med = _median([p.avg_view_pct for p in pubs if p.views >= min_views])
    if med is None:
        return []
    return [
        Finding("low_retention", "medium",
                f"Retention {p.avg_view_pct:.0f}% against {med:.0f}% for the channel. Look at the retention curve: does it drop in the first 30 seconds or at one specific scene?",
                p.id, {"avg_view_pct": p.avg_view_pct, "median": med})
        for p in pubs if p.views >= min_views and p.avg_view_pct is not None and p.avg_view_pct < med * ratio
    ]


def rule_breakout(pubs: list[PubStats], min_views: int = 500, factor: float = 3.0) -> list[Finding]:
    med = _median([p.views for p in pubs])
    if not med:
        return []
    return [
        Finding("breakout", "info",
                f"{p.views:.0f} views, {p.views / med:.1f}× the channel level. Make another episode of the same tale or the same kind of scene; look at what was different about it.",
                p.id, {"views": p.views, "median": med})
        for p in pubs if p.views >= min_views and p.views >= med * factor
    ]


def rule_spot_color_streak(recent: list[PubStats], rs: Ruleset) -> list[Finding]:
    """`recent` is sorted by published_at descending, all platforms. The spam policy targets exactly this."""
    limit = rs.variation_checks.same_spot_color_max_streak
    streak = 0
    color = None
    for p in recent:
        if color is None or p.spot_color == color:
            color = p.spot_color
            streak += 1
        else:
            break
    if streak >= limit:
        return [Finding("spot_color_streak", "high",
                        f"The last {streak} videos share the spot colour {color}. STOP the queue and change the colour for the next tale — variation is an anti-spam requirement.",
                        None, {"streak": streak, "color": color, "limit": limit})]
    return []


def rule_duration_uniformity(recent: list[PubStats], rs: Ruleset, window: int = 10) -> list[Finding]:
    durs = [p.duration_s for p in recent[:window] if p.duration_s]
    if len(durs) < 5:
        return []
    sd = statistics.pstdev(durs)
    limit = rs.variation_checks.duration_stddev_min_seconds
    if sd < limit:
        return [Finding("duration_uniform", "medium",
                        f"The last {len(durs)} videos are nearly the same length (deviation {sd:.0f}s < {limit}s). Make one tale clearly longer/shorter.",
                        None, {"stddev": sd, "limit": limit})]
    return []


def rule_music_streak(recent_music: list[str | None], rs: Ruleset) -> list[Finding]:
    """`recent_music` is sorted by published_at descending (track name from render_log.music). The spam policy names
    "one background track repeated across many videos" explicitly."""
    limit = rs.variation_checks.same_music_track_max_streak
    streak, track = 0, None
    for m in recent_music:
        if not m:
            break
        if track is None or m == track:
            track = m
            streak += 1
        else:
            break
    if track and streak > limit:
        return [Finding("music_streak", "high",
                        f"The last {streak} videos share the background track “{track}” (> {limit}). Change the track for the next tale.",
                        None, {"streak": streak, "track": track, "limit": limit})]
    return []


def rule_stale_channel(last_published: datetime | None, now: datetime, days: int = 3) -> list[Finding]:
    if last_published is None:
        return [Finding("stale", "low", "No video has been published yet. Run render_one + publish_one for the first tale.", None, {"days": days})]
    if now - last_published > timedelta(days=days):
        return [Finding("stale", "low", f"Nothing published for {(now - last_published).days} days. A new channel needs a steady cadence: check the queue and the human review queue.", None, {"days": days})]
    return []


@dataclass
class RetentionCurve:
    publication_id: str
    story_id: str
    points: list[tuple[float, float]]  # (ratio_bucket, watch_ratio) ascending
    scene_ends: list[tuple[int, float]]  # (scene_idx, end_s) from render_log; empty if unavailable
    duration_s: float | None


def scene_at(curve: RetentionCurve, ratio: float) -> int | None:
    if not curve.scene_ends or not curve.duration_s:
        return None
    t = ratio * curve.duration_s
    for idx, end in curve.scene_ends:
        if t <= end:
            return idx
    return curve.scene_ends[-1][0]


def rule_retention_intro(curves: list[RetentionCurve], at: float = 0.1, min_ratio: float = 0.5) -> list[Finding]:
    """More than half the audience gone within the first 10 % — the first 30 seconds have a problem."""
    out = []
    for c in curves:
        pts = [w for r, w in c.points if abs(r - at) < 0.011]
        if pts and pts[0] < min_ratio:
            out.append(Finding("retention_intro", "medium",
                               f"Only {pts[0]:.0%} of the audience is left at the 10 % mark. Slow opening: put the character/conflict in the first sentence, cut the lead-in narration.",
                               c.publication_id, {"watch_ratio_at_10pct": pts[0]}))
    return out


def rule_retention_cliff(curves: list[RetentionCurve], drop: float = 0.25) -> list[Finding]:
    """A drop of > 25 points between two adjacent marks (after the 10 % mark) — map it to a SCENE so the fix lands in the right place."""
    out = []
    for c in curves:
        pts = sorted(c.points)
        worst = None
        for (r0, w0), (r1, w1) in pairwise(pts):
            if r0 >= 0.1 and w0 - w1 > drop and (worst is None or w0 - w1 > worst[2]):
                worst = (r0, r1, w0 - w1)
        if worst:
            # the drop happens INSIDE the interval (r0, r1) → take the midpoint; taking r0 would point at the previous scene whenever r0 falls exactly on a boundary
            sc = scene_at(c, (worst[0] + worst[1]) / 2)
            where = f"scene {sc}" if sc else f"mark {worst[0]:.0%}"
            out.append(Finding("retention_cliff", "medium",
                               f"The audience drops {worst[2]:.0%} at {where} ({worst[0]:.0%}→{worst[1]:.0%}). Look at that scene: too long, repetitive, or scary?",
                               c.publication_id, {"from": worst[0], "to": worst[1], "drop": worst[2], "scene": sc}))
    return out


def rule_tiktok_stall(snaps: list[tuple[str, datetime, float]], now: datetime, hours: int = 48, min_views: int = 100) -> list[Finding]:
    """snaps: (publication_id, published_at, latest view_count). Still < 100 views after 48 h = not being distributed."""
    return [
        Finding("tiktok_stall", "low",
                f"TikTok after {(now - pub_at).days} days has only {views:.0f} views. Check the hook in the first second, the hashtags, and whether the video is restricted from being shown.",
                pid, {"views": views})
        for pid, pub_at, views in snaps if now - pub_at >= timedelta(hours=hours) and views < min_views
    ]


# ---------------------------------------------------------------- query + write


def load_stats(conn, days: int = 7) -> tuple[list[PubStats], list[PubStats], datetime | None]:
    since = datetime.now(UTC) - timedelta(days=days)
    rows = conn.fetchall(
        """SELECT p.id::text, p.story_id, p.lang, p.platform, p.published_at, COALESCE(s.spot_color, '?'),
                  (SELECT duration_s FROM renders r WHERE r.path = p.render_path LIMIT 1),
                  COALESCE(SUM(m.views), 0), COALESCE(SUM(m.impressions), 0),
                  CASE WHEN SUM(m.impressions) > 0 THEN SUM(m.ctr * m.impressions) / SUM(m.impressions) END,
                  CASE WHEN SUM(m.views) > 0 THEN SUM(m.avg_view_pct * m.views) / SUM(m.views) END
           FROM publications p
           LEFT JOIN stories s ON s.id = p.story_id
           LEFT JOIN metrics_daily m ON m.publication_id = p.id AND m.date >= %s
           WHERE p.status IN ('public', 'tiktok_published', 'uploaded_private')
           GROUP BY p.id, s.spot_color
           ORDER BY p.published_at DESC""",
        (since.date(),),
    )
    all_recent: list[PubStats] = []
    yt_public: list[PubStats] = []
    last = None
    for pid, story, lang, platform, pub_at, color, dur, views, imps, ctr, avp in rows:
        ps = PubStats(pid, story, lang, color, pub_at, float(views), float(imps), ctr, avp, dur)
        all_recent.append(ps)
        if platform == "youtube":
            yt_public.append(ps)
        last = max(last, pub_at) if last else pub_at
    return yt_public, all_recent, last


def load_recent_music(conn, limit: int = 12) -> list[str | None]:
    return [m for (m,) in conn.fetchall(
        """SELECT r.render_log->>'music' FROM publications p LEFT JOIN renders r ON r.path = p.render_path
           WHERE p.status IN ('public', 'tiktok_published', 'uploaded_private')
           ORDER BY p.published_at DESC LIMIT %s""", (limit,))]


def scene_ends_from_render_log(rl: dict) -> list[tuple[int, float]]:
    """(scene_idx, end second) accumulated from render_log.scenes[].audio_len_s."""
    ends, t = [], 0.0
    for sc in rl.get("scenes", []):
        t += float(sc.get("audio_len_s", 0))
        ends.append((int(sc.get("idx", len(ends) + 1)), t))
    return ends


def resolve_scene_ends(
    render_log: dict | str | None, duration_s: float | None, story_id: str, lang: str, work_root: Path,
    render_path: str | None = None,
) -> tuple[list[tuple[int, float]], float | None]:
    """Scene marks for retention_cliff. Prefer `renders.render_log` in the DB; for a render made before
    the DB existed (not synced yet) read out/work/<story_id>/<lang>/render_log.json; neither available → empty,
    the rule still reports by % mark. It does not insert into the DB itself — syncing is the job of `db import-jsonl`."""
    rl = json.loads(render_log) if isinstance(render_log, str) else (render_log or {})
    if not rl.get("scenes"):
        # out/work/<story>/<lang>/<format>/render_log.json — prefer the one whose output = render_path,
        # otherwise the first one by format name (vertical before horizontal)
        rl = {}
        lang_dir = work_root / story_id / lang
        paths = sorted(lang_dir.glob("*/render_log.json"), key=lambda p: (p.parent.name != "vertical", p.parent.name))
        for path in paths if lang_dir.is_dir() else []:
            try:
                cand = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                log.warning("render_log %s is unreadable (%s) — retention_cliff reports by %% mark", path, e)
                continue
            if not rl or (render_path and cand.get("output") == render_path):
                rl = cand
    if duration_s is None and rl.get("timeline_total_s"):
        duration_s = float(rl["timeline_total_s"])
    return scene_ends_from_render_log(rl), duration_s


def load_retention(conn, days: int = 30, work_root: Path = ROOT / "out" / "work") -> list[RetentionCurve]:
    since = datetime.now(UTC) - timedelta(days=days)
    rows = conn.fetchall(
        """SELECT p.id::text, p.story_id, p.lang, r.ratio_bucket, r.watch_ratio, rd.render_log, rd.duration_s, p.render_path
           FROM retention r JOIN publications p ON p.id = r.publication_id
           LEFT JOIN renders rd ON rd.path = p.render_path
           WHERE p.published_at >= %s ORDER BY p.id, r.ratio_bucket""",
        (since,),
    )
    curves: dict[str, RetentionCurve] = {}
    for pid, story, lang, ratio, watch, render_log, dur, render_path in rows:
        if pid not in curves:
            ends, dur = resolve_scene_ends(render_log, dur, story, lang, work_root, render_path)
            curves[pid] = RetentionCurve(pid, story, [], ends, dur)
        curves[pid].points.append((float(ratio), float(watch)))
    return list(curves.values())


def load_tiktok_latest(conn) -> list[tuple[str, datetime, float]]:
    return [
        (pid, pub_at, float(views or 0))
        for pid, pub_at, views in conn.fetchall(
            """SELECT DISTINCT ON (s.publication_id) s.publication_id::text, p.published_at, s.view_count
               FROM tiktok_snap s JOIN publications p ON p.id = s.publication_id
               ORDER BY s.publication_id, s.captured_at DESC"""
        )
    ]


def write_findings(conn, findings: list[Finding], rule_keys: list[str]) -> dict:
    """Open new findings, close the findings of rules that no longer hold. Return {'opened': n, 'closed': n}."""
    opened = closed = 0
    still = {(f.rule_key, f.publication_id) for f in findings}
    for fid, rk, pid in conn.fetchall(
        "SELECT id, rule_key, publication_id::text FROM findings WHERE resolved_at IS NULL AND rule_key = ANY(%s)", (rule_keys,)
    ):
        if (rk, pid) not in still:
            conn.execute("UPDATE findings SET resolved_at = now() WHERE id = %s", (fid,))
            closed += 1
    for f in findings:
        exists = conn.fetchone(
            "SELECT 1 FROM findings WHERE resolved_at IS NULL AND rule_key = %s AND publication_id IS NOT DISTINCT FROM %s::uuid",
            (f.rule_key, f.publication_id),
        )
        if exists:
            continue
        conn.execute(
            "INSERT INTO findings (date, rule_key, publication_id, severity, action_text, detail) VALUES (CURRENT_DATE, %s, %s, %s, %s, %s::jsonb)",
            (f.rule_key, f.publication_id, f.severity, f.action_text, json.dumps(f.detail, ensure_ascii=False)),
        )
        opened += 1
    return {"opened": opened, "closed": closed}


RULE_KEYS = ["low_ctr", "low_retention", "breakout", "spot_color_streak", "duration_uniform", "stale",
             "retention_intro", "retention_cliff", "tiktok_stall", "music_streak"]


def run(rs: Ruleset | None = None, now: datetime | None = None) -> dict:
    rs = rs or load_ruleset()
    now = now or datetime.now(UTC)
    with dbmod.connect() as conn:
        yt, recent, last = load_stats(conn)
        curves = load_retention(conn)
        snaps = load_tiktok_latest(conn)
        findings = [
            *rule_low_ctr(yt), *rule_low_retention(yt), *rule_breakout(yt),
            *rule_spot_color_streak(recent, rs), *rule_duration_uniformity(recent, rs),
            *rule_stale_channel(last, now),
            *rule_retention_intro(curves), *rule_retention_cliff(curves), *rule_tiktok_stall(snaps, now),
            *rule_music_streak(load_recent_music(conn), rs),
        ]
        res = write_findings(conn, findings, RULE_KEYS)
    res["findings"] = len(findings)
    return res


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    dbmod.sync_from_jsonl()
    print(json.dumps(run(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

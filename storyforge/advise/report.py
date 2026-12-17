"""Morning report (06:00) — read it and know what to do. Sent to Telegram, saved to out/reports/.

No dashboard (docs/02-PLAN.md): a single message, ordered by urgency — enforcement
and policy alerts first, then yesterday's numbers, then the items waiting for a person.

    python -m storyforge.advise.report [--dry-run]
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx

from storyforge.core import db as dbmod
from storyforge.core.config import ROOT, ConfigError, load_comply, load_settings
from storyforge.core.retry import api_retry

log = logging.getLogger(__name__)

SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"]
SEVERITY_ICON = {"critical": "🚨", "high": "🔴", "medium": "🟠", "low": "🟡", "info": "💡"}


@dataclass
class ReportData:
    day: date
    totals: list[tuple[str, str, float, float, int]]  # platform, lang, views, watch_minutes, n_videos
    top: list[tuple[str, str, float]]  # story_id, lang, views 7d
    bottom: list[tuple[str, str, float]]
    findings: list[tuple[str, str, str, str | None]]  # severity, rule_key, action_text, story_id
    policy_alerts_pending: int
    human_queue: list[str]
    pending_private: int
    topics: list[tuple[str, float, str]] = field(default_factory=list)  # (key, score, note)
    stats_note: str = ""
    extras: dict = field(default_factory=dict)


def gather(conn, day: date | None = None) -> ReportData:
    day = day or (datetime.now(UTC).date() - timedelta(days=1))
    totals = conn.fetchall(
        """SELECT p.platform, p.lang, COALESCE(SUM(m.views), 0), COALESCE(SUM(m.watch_minutes), 0), COUNT(DISTINCT p.id)
           FROM publications p LEFT JOIN metrics_daily m ON m.publication_id = p.id AND m.date = %s
           WHERE p.status IN ('public', 'tiktok_published') GROUP BY p.platform, p.lang ORDER BY 1, 2""",
        (day,),
    )
    ranked = conn.fetchall(
        """SELECT p.story_id, p.lang, COALESCE(SUM(m.views), 0) AS v
           FROM publications p LEFT JOIN metrics_daily m ON m.publication_id = p.id AND m.date >= %s
           WHERE p.platform = 'youtube' AND p.status = 'public' GROUP BY p.id ORDER BY v DESC""",
        (day - timedelta(days=6),),
    )
    findings = conn.fetchall(
        """SELECT f.severity, f.rule_key, f.action_text, p.story_id
           FROM findings f LEFT JOIN publications p ON p.id = f.publication_id
           WHERE f.resolved_at IS NULL
           ORDER BY array_position(ARRAY['critical','high','medium','low','info'], f.severity), f.date DESC""",
    )
    (pending,) = conn.fetchone("SELECT COUNT(*) FROM policy_alerts WHERE decision IS NULL")
    (private,) = conn.fetchone("SELECT COUNT(*) FROM publications WHERE status = 'uploaded_private'")
    qdir = ROOT / load_comply().human_queue_dir
    human = sorted(p.stem for p in qdir.glob("*.json")) if qdir.exists() else []
    try:
        from storyforge.advise import score as score_mod
        from storyforge.core.config import load_trends

        topics = score_mod.suggestions(conn, load_trends())
    except ConfigError:
        topics = []
    return ReportData(
        day=day, totals=[tuple(r) for r in totals],
        top=[tuple(r) for r in ranked[:3]], bottom=[tuple(r) for r in ranked[-3:]] if len(ranked) > 3 else [],
        findings=[tuple(r) for r in findings], policy_alerts_pending=int(pending), human_queue=human,
        pending_private=int(private), topics=topics,
    )


def render(d: ReportData) -> str:
    lines = [f"📖 StoryForge — morning of {(d.day + timedelta(days=1)).isoformat()} (figures for {d.day.isoformat()})", ""]

    urgent = [f for f in d.findings if f[0] in ("critical", "high")]
    if urgent or d.policy_alerts_pending:
        lines.append("— URGENT —")
        for sev, rk, text, story in urgent:
            lines.append(f"{SEVERITY_ICON[sev]} [{rk}] {story or ''} {text}")
        if d.policy_alerts_pending:
            lines.append(f"📜 {d.policy_alerts_pending} policy changes waiting for you to read (out/policy/alerts.jsonl)")
        lines.append("")

    lines.append("— Yesterday —")
    if not d.totals:
        lines.append("no public video yet")
    for platform, lang, views, minutes, n in d.totals:
        lines.append(f"{platform}/{lang}: {views:.0f} views · {minutes:.0f} minutes watched · {n} videos")
    lines.append("")

    if d.top:
        lines.append("— 7 days: top —")
        lines += [f"▲ {s} ({lang}): {v:.0f}" for s, lang, v in d.top]
        if d.bottom:
            lines.append("— bottom —")
            lines += [f"▽ {s} ({lang}): {v:.0f}" for s, lang, v in d.bottom]
        lines.append("")

    rest = [f for f in d.findings if f[0] not in ("critical", "high")]
    if rest:
        lines.append("— Should do —")
        for sev, rk, text, story in rest[:8]:
            lines.append(f"{SEVERITY_ICON[sev]} [{rk}] {story or ''} {text}")
        if len(rest) > 8:
            lines.append(f"… and {len(rest) - 8} more")
        lines.append("")

    if d.topics:
        lines.append("— Topics for next week (from the data) —")
        lines += [f"★ {k} · {sc:.2f} · {note}" for k, sc, note in d.topics]
        lines.append("")

    todo = []
    if d.human_queue:
        todo.append(f"🙋 {len(d.human_queue)} items waiting for a person: {', '.join(d.human_queue[:5])}")
    if d.pending_private:
        todo.append(f"🔒 {d.pending_private} YouTube videos are Private, waiting for the safety window (publish_one --check)")
    if todo:
        lines.append("— Waiting for you —")
        lines += todo
    if not urgent and not rest and not todo and not d.policy_alerts_pending:
        lines.append("✅ Nothing to do today.")
    return "\n".join(lines).strip()


# ---------------------------------------------------------------- sending


def send_telegram(text: str) -> None:
    s = load_settings()
    s.require("telegram_bot_token", "telegram_chat_id")

    @api_retry(exceptions=(httpx.HTTPError,), attempts=3, max_wait_s=15)
    def _go():
        r = httpx.post(
            f"https://api.telegram.org/bot{s.telegram_bot_token}/sendMessage",
            json={"chat_id": s.telegram_chat_id, "text": text[:4000], "disable_web_page_preview": True},
            timeout=30,
        )
        r.raise_for_status()

    _go()


def send_email(text: str, subject: str) -> None:
    import smtplib
    from email.message import EmailMessage

    s = load_settings()
    s.require("smtp_host", "smtp_user", "smtp_password", "report_email_to")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = s.smtp_user
    msg["To"] = s.report_email_to
    msg.set_content(text)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


def save(text: str, day: date) -> Path:
    d = ROOT / "out" / "reports"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{(day + timedelta(days=1)).isoformat()}.md"
    p.write_text(text + "\n", encoding="utf-8")
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print, do not send")
    ap.add_argument("--day", default=None, help="YYYY-MM-DD (default: yesterday)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    dbmod.sync_from_jsonl()
    with dbmod.connect() as conn:
        data = gather(conn, date.fromisoformat(args.day) if args.day else None)
    text = render(data)
    path = save(text, data.day)
    print(text)
    if args.dry_run:
        return 0
    s = load_settings()
    if s.report_channel == "telegram":
        send_telegram(text)
        log.info("sent to Telegram; saved copy %s", path)
    elif s.report_channel == "email":
        send_email(text, text.splitlines()[0])
        log.info("sent by email; saved copy %s", path)
    else:
        raise ConfigError(f"REPORT_CHANNEL={s.report_channel!r} — only telegram | email are accepted")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

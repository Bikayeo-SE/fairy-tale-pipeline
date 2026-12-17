"""Job queue on Postgres — the `jobs` table (migration 002).

- `claim()` uses `FOR UPDATE SKIP LOCKED`: several workers run in parallel without stepping on each other.
- Temporary failure → `fail(retry=True)`: push the schedule back with backoff, up to `max_attempts`.
- Needs a person → `human`: never retried automatically; a person looks at `out/queue/human/` and then runs `retry`.
- The queue STOPS ITSELF when: the file `out/queue/PAUSE` exists (set by a person), `paused_until.json` is still in effect
  (upload 429), or a `spot_color_streak` finding is open (spam policy — docs/02-PLAN week 8+).

    python -m storyforge.core.queue enqueue examples/x.json --langs vi,en --platforms youtube
    python -m storyforge.core.queue list | retry <id> | cancel <id> | pause | resume | status
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from storyforge.core import db as dbmod
from storyforge.core.config import ROOT, ConfigError, load_publish

log = logging.getLogger(__name__)

PAUSE_FILE = ROOT / "out" / "queue" / "PAUSE"
BACKOFF_MINUTES = [5, 30, 120]  # by number of attempts so far


@dataclass
class Job:
    id: int
    kind: str
    payload: dict
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None = None


def enqueue(kind: str, payload: dict, priority: int = 0, max_attempts: int = 3, run_after: datetime | None = None) -> int:
    with dbmod.connect() as c:
        (jid,) = c.fetchone(
            "INSERT INTO jobs (kind, payload, priority, max_attempts, run_after) VALUES (%s, %s::jsonb, %s, %s, COALESCE(%s, now())) RETURNING id",
            (kind, json.dumps(payload, ensure_ascii=False), priority, max_attempts, run_after),
        )
    return int(jid)


def paused_reason() -> str | None:
    if PAUSE_FILE.exists():
        return f"file {PAUSE_FILE.relative_to(ROOT)} (set by a person)"
    try:
        from storyforge.publish.pipeline import is_paused

        until = is_paused(load_publish())
        if until:
            return f"upload paused until {until} (429)"
    except ConfigError:
        pass
    with dbmod.connect() as c:
        row = c.fetchone("SELECT action_text FROM findings WHERE rule_key = 'spot_color_streak' AND resolved_at IS NULL LIMIT 1")
    if row:
        return f"finding spot_color_streak is open: {row[0][:80]}"
    return None


def claim(worker_id: str) -> Job | None:
    with dbmod.connect() as c:
        row = c.fetchone(
            """UPDATE jobs SET status = 'running', locked_by = %s, locked_at = now(), attempts = attempts + 1, updated_at = now()
               WHERE id = (SELECT id FROM jobs WHERE status = 'queued' AND run_after <= now()
                           ORDER BY priority DESC, id FOR UPDATE SKIP LOCKED LIMIT 1)
               RETURNING id, kind, payload, status, attempts, max_attempts, last_error""",
            (worker_id,),
        )
    if not row:
        return None
    jid, kind, payload, status, attempts, max_attempts, err = row
    payload = json.loads(payload) if isinstance(payload, str) else payload
    return Job(int(jid), kind, payload, status, attempts, max_attempts, err)


def complete(job_id: int, result: dict) -> None:
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET status = 'done', result = %s::jsonb, locked_by = NULL, updated_at = now() WHERE id = %s",
                  (json.dumps(result, ensure_ascii=False), job_id))


def fail(job: Job, error: str, *, retry: bool = True, run_after: datetime | None = None) -> str:
    """Return the new status: 'queued' (retry) or 'failed'."""
    can_retry = retry and job.attempts < job.max_attempts
    if can_retry:
        when = run_after or datetime.now(UTC) + timedelta(minutes=BACKOFF_MINUTES[min(job.attempts - 1, len(BACKOFF_MINUTES) - 1)])
        new = "queued"
    else:
        when = datetime.now(UTC)
        new = "failed"
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET status = %s, run_after = %s, last_error = %s, locked_by = NULL, updated_at = now() WHERE id = %s",
                  (new, when, error[:2000], job.id))
    return new


def mark_human(job_id: int, path: Path | None, note: str) -> None:
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET status = 'human', last_error = %s, result = %s::jsonb, locked_by = NULL, updated_at = now() WHERE id = %s",
                  (note[:2000], json.dumps({"human_queue_path": str(path) if path else None}), job_id))


def requeue(job_id: int) -> None:
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET status = 'queued', run_after = now(), attempts = 0, last_error = NULL, updated_at = now() WHERE id = %s", (job_id,))


def cancel(job_id: int) -> None:
    with dbmod.connect() as c:
        c.execute("UPDATE jobs SET status = 'cancelled', updated_at = now() WHERE id = %s", (job_id,))


def release_stale(minutes: int = 180) -> int:
    """A job 'running' for too long (the worker died) → return it to the queue."""
    with dbmod.connect() as c:
        rows = c.fetchall(
            "UPDATE jobs SET status = 'queued', locked_by = NULL, updated_at = now() WHERE status = 'running' AND locked_at < now() - (%s || ' minutes')::interval RETURNING id",
            (str(minutes),),
        )
    return len(rows)


def list_jobs(limit: int = 50) -> list[tuple]:
    with dbmod.connect() as c:
        return c.fetchall("SELECT id, kind, status, attempts, max_attempts, run_after, payload->>'script_path', last_error FROM jobs ORDER BY id DESC LIMIT %s", (limit,))


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enqueue")
    e.add_argument("script", type=Path)
    e.add_argument("--langs", default="vi,en")
    e.add_argument("--platforms", default="youtube")
    e.add_argument("--formats", default=None, help="vertical,horizontal — default: style.yaml default_formats")
    e.add_argument("--stub-images", action="store_true")
    e.add_argument("--stub-voice", action="store_true")
    e.add_argument("--priority", type=int, default=0)
    e.add_argument("--run-after", default=None, help="ISO 8601, e.g. 2026-09-20T09:00+07:00 — publish at the time the audience is online")
    sub.add_parser("list")
    sub.add_parser("status")
    sub.add_parser("pause")
    sub.add_parser("resume")
    for name in ("retry", "cancel"):
        p = sub.add_parser(name)
        p.add_argument("id", type=int)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if args.cmd == "enqueue":
        if not args.script.exists():
            raise ConfigError(f"{args.script} not found")
        jid = enqueue("render_publish", {
            "script_path": str(args.script), "langs": args.langs.split(","), "platforms": args.platforms.split(","),
            "stub_images": args.stub_images, "stub_voice": args.stub_voice,
            **({"formats": args.formats.split(",")} if args.formats else {}),
        }, priority=args.priority, run_after=datetime.fromisoformat(args.run_after) if args.run_after else None)
        print(f"job {jid} enqueued" + (f", runs after {args.run_after}" if args.run_after else ""))
    elif args.cmd == "list":
        for row in list_jobs():
            print(" · ".join("" if v is None else str(v)[:60] for v in row))
    elif args.cmd == "status":
        r = paused_reason()
        print("PAUSED: " + r if r else "running normally")
    elif args.cmd == "pause":
        PAUSE_FILE.parent.mkdir(parents=True, exist_ok=True)
        PAUSE_FILE.write_text(datetime.now(UTC).isoformat(), encoding="utf-8")
        print("queue paused")
    elif args.cmd == "resume":
        PAUSE_FILE.unlink(missing_ok=True)
        print("resumed (if a spot_color_streak finding or a 429 is still active it stays paused)")
    elif args.cmd == "retry":
        requeue(args.id)
        print(f"job {args.id} → queued")
    elif args.cmd == "cancel":
        cancel(args.id)
        print(f"job {args.id} → cancelled")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

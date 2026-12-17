"""Postgres — connection, migrations, loading the existing JSONL into tables.

The production/compliance layer still writes JSONL (it runs without a DB); `sync_from_jsonl()` loads
them into Postgres idempotently (by id). The observe/advise layer writes straight to the DB because it needs queries.

    docker compose up -d db
    python -m storyforge.core.db migrate
    python -m storyforge.core.db import-jsonl
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from storyforge.core.config import ROOT, ConfigError, load_settings
from storyforge.ingest.script_parser import Scene, Script

log = logging.getLogger(__name__)

MIGRATIONS_DIR = ROOT / "migrations"


class DB:
    """Thin wrapper over psycopg or pg8000 — the same API: execute(sql, params) -> cursor."""

    def __init__(self, url: str):
        self.driver, self._conn = _open(url)

    def execute(self, sql: str, params: tuple | list | None = None):
        cur = self._conn.cursor()
        if self.driver == "pg8000" and params is None:
            cur.execute(sql)
        else:
            cur.execute(sql, params or ())
        return cur

    def fetchall(self, sql: str, params: tuple | list | None = None) -> list[tuple]:
        return list(self.execute(sql, params).fetchall())

    def fetchone(self, sql: str, params: tuple | list | None = None):
        return self.execute(sql, params).fetchone()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def _open(url: str):
    """psycopg if it loads (Linux VPS); pure-Python pg8000 when an App Control policy blocks the DLL (Windows)."""
    try:
        import psycopg

        return "psycopg", psycopg.connect(url, connect_timeout=5)
    except ImportError:
        pass
    try:
        from urllib.parse import urlparse

        import pg8000.dbapi as pg

        u = urlparse(url)
        return "pg8000", pg.connect(
            user=u.username, password=u.password, host=u.hostname or "localhost",
            port=u.port or 5432, database=u.path.lstrip("/"), timeout=5,
        )
    except ImportError as e:
        raise ConfigError("Postgres driver is missing — pip install 'psycopg[binary]' (or pg8000 if the DLL is blocked)") from e


def database_url() -> str:
    import os

    load_settings()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise ConfigError("DATABASE_URL is missing from .env (see .env.example, docker-compose.yml)")
    return url


@contextmanager
def connect() -> Iterator[DB]:
    try:
        db = DB(database_url())
    except ConfigError:
        raise
    except Exception as e:
        raise ConfigError(f"Cannot connect to Postgres ({e}). Did you run `docker compose up -d db`?") from e
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def available() -> bool:
    """True if DATABASE_URL is set and the connection works — used to skip integration tests."""
    try:
        with connect() as c:
            c.execute("SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


def split_sql(text: str) -> list[str]:
    """Split a migration file into single statements (pg8000 does not accept several at once). The schema has no $$."""
    out, buf = [], []
    for ln in text.splitlines():
        if ln.strip().startswith("--"):
            continue
        buf.append(ln)
        if ln.rstrip().endswith(";"):
            stmt = "\n".join(buf).strip()
            if stmt.strip(";").strip():
                out.append(stmt)
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        out.append(tail)
    return out


# ---------------------------------------------------------------- migration


def migrate() -> list[str]:
    applied: list[str] = []
    with connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        done = {r[0] for r in conn.fetchall("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            for stmt in split_sql(path.read_text(encoding="utf-8")):
                conn.execute(stmt)
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
            log.info("migration %s", path.name)
    return applied


# ---------------------------------------------------------------- JSONL loading


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def scene_row(story_id: str, scene: Scene) -> tuple:
    """One scene → a tuple for the `scenes` table (story_id, idx, text_vi, text_en, image_prompt, char_refs).

    Goes through the model rather than reading the raw dict: a scene with `lines` has an empty scene-level `vi`/`en`, the text lives
    in each line; `chars` in the JSON can be a string or a dict, the TEXT[] column only takes ids.
    """
    return (story_id, scene.idx, scene.text("vi"), scene.text("en"), scene.image_prompt, scene.char_ids)


def sync_from_jsonl(base: Path = ROOT / "out") -> dict[str, int]:
    """Load screenings/rewrites/publications/policy alerts. Idempotent: ON CONFLICT DO UPDATE by id."""
    def J(x):
        return json.dumps(x, ensure_ascii=False)

    counts = {"stories": 0, "renders": 0, "screenings": 0, "rewrites": 0, "publications": 0, "policy_alerts": 0, "policy_sources": 0}
    with connect() as conn:
        # policy_sources from the watcher's state
        wstate = base / "policy" / "state.json"
        if wstate.exists():
            for name, st in json.loads(wstate.read_text(encoding="utf-8")).items():
                if name.startswith("_") or not isinstance(st, dict):
                    continue
                conn.execute(
                    """INSERT INTO policy_sources (id, name, url, kind, last_hash, last_seen_at, needs_headless)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (id) DO UPDATE SET last_hash = EXCLUDED.last_hash, last_seen_at = EXCLUDED.last_seen_at""",
                    (name, name, st.get("url", ""), st.get("kind", "?"), st.get("last_hash"), st.get("last_seen_at"),
                     bool(st.get("needs_headless", False))),
                )
                counts["policy_sources"] += 1
        # stories + scenes + renders from out/work/<story>/ (only the version that passed G0: script.gated.json)
        for gated in sorted((base / "work").glob("*/script.gated.json")):
            # Goes through the model (C1): the file is a model_dump() so it can be reloaded; a scene with `lines` takes its text from the lines
            sc = Script.model_validate(json.loads(gated.read_text(encoding="utf-8")))
            conn.execute(
                """INSERT INTO stories (id, slug, title_vi, title_en, style_key, spot_color, target_age_tier, status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,'gated')
                   ON CONFLICT (id) DO UPDATE SET spot_color = EXCLUDED.spot_color, status = 'gated'""",
                (sc.story_id, sc.slug, sc.story_id, sc.story_id, sc.style_key, sc.spot_color, sc.target_age_tier),
            )
            for scn in sc.scenes:
                conn.execute(
                    """INSERT INTO scenes (story_id, idx, text_vi, text_en, image_prompt, char_refs)
                       VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (story_id, idx) DO UPDATE SET text_vi = EXCLUDED.text_vi, text_en = EXCLUDED.text_en,
                                                                image_prompt = EXCLUDED.image_prompt""",
                    scene_row(sc.story_id, scn),
                )
            counts["stories"] += 1
            for rl in gated.parent.glob("*/*/render_log.json"):
                r = json.loads(rl.read_text(encoding="utf-8"))
                conn.execute(
                    """INSERT INTO renders (story_id, lang, duration_s, path, style_key, render_log)
                       VALUES (%s,%s,%s,%s,%s,%s::jsonb)
                       ON CONFLICT (path) DO UPDATE SET duration_s = EXCLUDED.duration_s, render_log = EXCLUDED.render_log""",
                    (sc.story_id, rl.parent.parent.name, r.get("probe", {}).get("duration"), r["output"], sc.style_key, J(r)),
                )
                counts["renders"] += 1
        for r in _rows(base / "screenings" / "screenings.jsonl"):
            conn.execute(
                """INSERT INTO screenings (id, story_id, lang, gate, ruleset_version, model_version, verdict, scores,
                                           blocked_by, attempt, text_snapshot, created_at)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb,%s,%s,%s::jsonb,%s)
                   ON CONFLICT (id) DO NOTHING""",
                (r["id"], r["story_id"], r["lang"], r["gate"], r["ruleset_version"], J(r["model_version"]),
                 r["verdict"], J(r.get("scores")), r.get("blocked_by", []), r["attempt"],
                 J(r.get("text_snapshot")), r["created_at"]),
            )
            counts["screenings"] += 1
        for r in _rows(base / "screenings" / "rewrites.jsonl"):
            conn.execute(
                """INSERT INTO rewrites (id, screening_id, scene_id, level, text_before, text_after, rule_id, attempt, accepted, created_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING""",
                (r["id"], r["screening_id"], r["scene_id"], r["level"], r.get("text_before"), r.get("text_after"),
                 r.get("rule_id"), r["attempt"], r.get("accepted"), r["created_at"]),
            )
            counts["rewrites"] += 1
        for r in _rows(base / "publications.jsonl"):
            conn.execute(
                """INSERT INTO publications (id, render_path, story_id, lang, platform, platform_video_id, published_at,
                                             caption, hashtags, made_for_kids, is_aigc, contains_synthetic_media,
                                             status, status_at, note, extra)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                   ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status, status_at = EXCLUDED.status_at,
                                                  note = EXCLUDED.note, extra = EXCLUDED.extra""",
                (r["id"], r["render_path"], r["story_id"], r["lang"], r["platform"], r["platform_video_id"],
                 r["published_at"], r.get("caption"), r.get("hashtags", []), r["made_for_kids"], r["is_aigc"],
                 r["contains_synthetic_media"], r["status"], r["status_at"], r.get("note"), J(r.get("extra", {}))),
            )
            counts["publications"] += 1
        for r in _rows(base / "policy" / "alerts.jsonl"):
            conn.execute(
                """INSERT INTO policy_alerts (id, source_id, detected_at, diff_summary, url, reviewed_by, reviewed_at, decision)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (id) DO UPDATE SET reviewed_by = EXCLUDED.reviewed_by,
                                                  reviewed_at = EXCLUDED.reviewed_at, decision = EXCLUDED.decision""",
                (r["id"], r["source_id"], r["detected_at"], r["diff_summary"], r.get("url"),
                 r.get("reviewed_by"), r.get("reviewed_at"), r.get("decision")),
            )
            counts["policy_alerts"] += 1
    return counts


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Postgres: migrate | import-jsonl | check")
    ap.add_argument("cmd", choices=["migrate", "import-jsonl", "check"])
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.cmd == "migrate":
        applied = migrate()
        print(f"applied {len(applied)} migrations: {applied}")
    elif args.cmd == "import-jsonl":
        print(json.dumps(sync_from_jsonl(), ensure_ascii=False))
    else:
        print("ok" if available() else "cannot connect")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

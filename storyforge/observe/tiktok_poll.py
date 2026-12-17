"""Snapshot TikTok metrics → the `tiktok_snap` table (03:30). TikTok has no daily report,
so take one snapshot a day and compute the differences in the advise layer.

    python -m storyforge.observe.tiktok_poll
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime, timedelta

from storyforge.comply.models import ProviderError
from storyforge.core import db as dbmod
from storyforge.core.config import ConfigError, load_publish
from storyforge.publish import tiktok

log = logging.getLogger(__name__)


def run(clients: dict[str, tiktok.TikTokClient], max_age_days: int = 60) -> dict:
    out = {"videos": 0, "errors": 0}
    since = datetime.now(UTC) - timedelta(days=max_age_days)
    with dbmod.connect() as conn:
        rows = conn.fetchall(
            "SELECT id::text, lang, extra FROM publications WHERE platform = 'tiktok' AND status = 'tiktok_published' AND published_at >= %s",
            (since,),
        )
        by_lang: dict[str, list[tuple[str, str]]] = {}
        for pid, lang, extra in rows:
            extra = json.loads(extra) if isinstance(extra, str) else (extra or {})
            for vid in extra.get("post_ids", []):
                by_lang.setdefault(lang, []).append((pid, str(vid)))
        for lang, pairs in by_lang.items():
            client = clients.get(lang)
            if client is None:
                continue
            vid_to_pid = {vid: pid for pid, vid in pairs}
            ids = list(vid_to_pid)
            for i in range(0, len(ids), 20):
                try:
                    videos = client.query_videos(ids[i:i + 20])
                except ProviderError as e:
                    out["errors"] += 1
                    log.error("tiktok query: %s", e)
                    continue
                for v in videos:
                    pid = vid_to_pid.get(str(v.get("id")))
                    if not pid:
                        continue
                    conn.execute(
                        "INSERT INTO tiktok_snap (publication_id, view_count, like_count, comment_count, share_count) VALUES (%s,%s,%s,%s,%s)",
                        (pid, v.get("view_count"), v.get("like_count"), v.get("comment_count"), v.get("share_count")),
                    )
                    out["videos"] += 1
    return out


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    dbmod.sync_from_jsonl()
    cfg = load_publish()
    clients = {}
    for lang in cfg.tiktok.accounts:
        try:
            clients[lang] = tiktok.build_client(cfg.tiktok, lang)
        except (ConfigError, ProviderError) as e:
            log.warning("%s: %s — skipped", lang, e)
    print(json.dumps(run(clients)))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

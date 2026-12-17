"""The `publications` table when there is no DB yet — JSONL, with the columns from docs/01-SPEC.md.

The join key across the whole system is `platform_video_id`. Write it IMMEDIATELY when the platform
returns the id, before any other step; without it every later metric becomes an orphan.

Videos posted by hand outside the pipeline (B5) must also be recorded here so that tiktok_poll / G3 / rules can see them:

    python -m storyforge.publish.publications add --platform tiktok --lang vi --video-id <id> --story <story_id>
    python -m storyforge.publish.publications list [--platform tiktok]
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, get_args

from storyforge.core.config import ROOT, ConfigError, load_publish

Platform = Literal["youtube", "tiktok"]
Status = Literal["uploaded_private", "public", "rejected", "tiktok_processing", "tiktok_published", "failed"]


@dataclass
class Publication:
    id: str
    render_path: str
    story_id: str
    lang: str
    platform: Platform
    platform_video_id: str
    published_at: str  # time of upload; going public does not change this field
    caption: str
    hashtags: list[str]
    made_for_kids: bool
    is_aigc: bool
    contains_synthetic_media: bool
    status: Status
    status_at: str
    note: str = ""
    extra: dict = field(default_factory=dict)


class PublicationStore:
    def __init__(self, path: Path):
        self.path = path if path.is_absolute() else ROOT / path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _all(self) -> list[Publication]:
        if not self.path.exists():
            return []
        out = []
        for ln in self.path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                out.append(Publication(**json.loads(ln)))
        return out

    def _write_all(self, pubs: list[Publication]) -> None:
        self.path.write_text("".join(json.dumps(asdict(p), ensure_ascii=False) + "\n" for p in pubs), encoding="utf-8")

    def record(self, **kw) -> Publication:
        now = datetime.now(UTC).isoformat()
        pub = Publication(id=str(uuid.uuid4()), published_at=now, status_at=now, **kw)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(pub), ensure_ascii=False) + "\n")
        return pub

    def update_status(self, pub_id: str, status: Status, note: str = "", **extra) -> Publication:
        pubs = self._all()
        for p in pubs:
            if p.id == pub_id:
                p.status = status
                p.status_at = datetime.now(UTC).isoformat()
                if note:
                    p.note = note
                p.extra.update(extra)
                self._write_all(pubs)
                return p
        raise KeyError(pub_id)

    def list(self, platform: Platform | None = None, status: Status | None = None) -> list[Publication]:
        return [p for p in self._all() if (platform is None or p.platform == platform) and (status is None or p.status == status)]

    def already_published(self, story_id: str, lang: str, platform: Platform) -> Publication | None:
        return next((p for p in self._all() if p.story_id == story_id and p.lang == lang and p.platform == platform
                     and p.status not in ("failed", "rejected")), None)


# ---------------------------------------------------------------- manual posts outside the pipeline

_MANUAL_DEFAULT_STATUS: dict[str, Status] = {"tiktok": "tiktok_published", "youtube": "public"}


def add_manual(
    store: PublicationStore,
    *,
    platform: Platform,
    lang: str,
    video_id: str,
    story_id: str,
    status: Status | None = None,
    published_at: str | None = None,
    render_path: str = "",
    caption: str = "",
    note: str = "",
) -> Publication:
    """Record a video that was posted by hand. TikTok: `video_id` is the public post id → goes into `extra.post_ids`
    so `tiktok_poll` can snapshot the metrics; there is no publish_id, so G3 checks with video.query (see enforcement).
    YouTube: `video_id` is the video id, used directly by G3/analytics. `made_for_kids`/`is_aigc`/
    `contains_synthetic_media` are declared exactly as on the automatic route (D-007) — whoever posts by hand must still declare them truthfully."""
    if platform not in get_args(Platform):
        raise ConfigError(f"platform must be youtube|tiktok, got {platform!r}")
    status = status or _MANUAL_DEFAULT_STATUS[platform]
    allowed = {"tiktok": ("tiktok_published", "tiktok_processing"), "youtube": ("public", "uploaded_private")}[platform]
    if status not in allowed:
        raise ConfigError(f"status {status!r} does not fit {platform}; choose {allowed}")
    if not video_id.strip() or not story_id.strip():
        raise ConfigError("--video-id and --story must not be empty")
    if (dup := store.already_published(story_id, lang, platform)) is not None:
        raise ConfigError(f"{story_id}/{lang} already exists on {platform}: {dup.platform_video_id} ({dup.status})")
    if published_at:
        try:
            datetime.fromisoformat(published_at)
        except ValueError:
            raise ConfigError(f"--published-at must be ISO 8601, got {published_at!r}") from None
    tt = load_publish().tiktok
    extra: dict = {"manual": True}
    if platform == "tiktok":
        extra["post_ids"] = [video_id]
    pub = store.record(
        render_path=render_path, story_id=story_id, lang=lang, platform=platform,
        platform_video_id=video_id, caption=caption, hashtags=[],
        made_for_kids=True, is_aigc=(platform == "tiktok" and tt.is_aigc), contains_synthetic_media=True,
        status=status, note=note or "posted by hand outside the pipeline", extra=extra,
    )
    if published_at:
        pubs = store._all()
        for q in pubs:
            if q.id == pub.id:
                q.published_at = published_at
                pub = q
        store._write_all(pubs)
    return pub


def _default_store() -> PublicationStore:
    return PublicationStore(load_publish().publications_file)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The publications table (JSONL): add a hand-posted video, list")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="record a video posted by hand outside the pipeline")
    a.add_argument("--platform", required=True, choices=list(get_args(Platform)))
    a.add_argument("--lang", required=True, choices=["vi", "en"])
    a.add_argument("--video-id", required=True, help="TikTok: post id (a long number); YouTube: video id")
    a.add_argument("--story", required=True, help="story_id, matching out/work/<story_id>")
    a.add_argument("--status", default=None, help="default tiktok_published / public")
    a.add_argument("--published-at", default=None, help="ISO 8601; empty = now")
    a.add_argument("--render", default="", help="path of the published .mp4 (to join renders/retention)")
    a.add_argument("--caption", default="")
    a.add_argument("--note", default="")
    ls = sub.add_parser("list")
    ls.add_argument("--platform", default=None, choices=list(get_args(Platform)))
    args = ap.parse_args(argv)
    store = _default_store()
    if args.cmd == "list":
        for p in store.list(platform=args.platform):
            print(f"{p.platform:8} {p.lang} {p.status:18} {p.platform_video_id:22} {p.story_id}  {p.published_at[:19]}  {p.note}")
        return 0
    try:
        pub = add_manual(store, platform=args.platform, lang=args.lang, video_id=args.video_id, story_id=args.story,
                         status=args.status, published_at=args.published_at, render_path=args.render,
                         caption=args.caption, note=args.note)
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(pub), ensure_ascii=False, indent=2))
    print("→ `python -m storyforge.core.db import-jsonl` (or wait for the timer) so tiktok_poll/G3/rules can see it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

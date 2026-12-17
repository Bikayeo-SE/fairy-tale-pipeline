"""TikTok publishing — a SEMI-AUTOMATIC flow (D-006, docs/03-COMPLIANCE.md).

The Content Sharing Guidelines require a confirmation screen with a real person: it shows the nickname of the
account that will be posted to, does NOT pre-select a privacy level (the person picks from the list the API
returns), and the person presses publish. So this module has no "auto-publish" function — `confirm()` always needs an
`ask` function to ask the person.

`PUBLISH_COMPLETE` means PUBLISHED, not that it has passed moderation — TikTok has no
API for the moderation status after publishing. Record it exactly that way.

The `is_aigc: true` flag (part D). Record `platform_video_id` (publish_id, then the post id) as soon as it is available.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx

from storyforge.comply.models import ProviderError
from storyforge.core.config import ConfigError, PublishConfig, TikTokCfg, load_settings
from storyforge.core.retry import api_retry
from storyforge.publish.metadata import Metadata
from storyforge.publish.publications import Publication, PublicationStore

log = logging.getLogger(__name__)

API = "https://open.tiktokapis.com/v2"


@dataclass(frozen=True)
class CreatorInfo:
    nickname: str
    privacy_options: list[str]  # returned by the API, not pre-selected
    comment_disabled: bool
    duet_disabled: bool
    stitch_disabled: bool
    max_duration_s: int


@dataclass(frozen=True)
class ConfirmedPost:
    privacy_level: str
    disable_comment: bool
    disable_duet: bool
    disable_stitch: bool
    title: str


class TikTokClient(Protocol):
    def creator_info(self) -> CreatorInfo: ...
    def init_upload(self, post: ConfirmedPost, video_size: int, chunk_size: int, total_chunks: int, is_aigc: bool) -> tuple[str, str]: ...
    def upload_chunk(self, upload_url: str, data: bytes, start: int, end: int, total: int) -> None: ...
    def fetch_status(self, publish_id: str) -> dict: ...
    def query_videos(self, video_ids: list[str]) -> list[dict]: ...


# ---------------------------------------------------------------- confirmation screen (a real person)


Ask = Callable[[str], str]


def confirm(info: CreatorInfo, meta: Metadata, ask: Ask, out: Callable[[str], None] = print) -> ConfirmedPost | None:
    """Show the nickname, let the person choose the privacy level and press publish. Return None if the person declines."""
    out("=" * 60)
    out(f"Will post to the TikTok account: @{info.nickname}")
    out(f"Title: {meta.title}")
    out(f"Hashtags: {meta.hashtag_line}")
    out("Privacy level (returned by the API, not pre-selected):")
    for i, opt in enumerate(info.privacy_options, 1):
        out(f"  {i}. {opt}")
    choice = ask("Choose a number: ").strip()
    if not choice.isdigit() or not (1 <= int(choice) <= len(info.privacy_options)):
        out("Nothing chosen → cancelled.")
        return None
    privacy = info.privacy_options[int(choice) - 1]

    def yn(q: str, forced: bool) -> bool:
        if forced:
            out(f"{q}: off (the account does not allow it)")
            return True
        return ask(f"{q}? [y/N]: ").strip().lower() == "y"

    disable_comment = yn("Disable comments", info.comment_disabled)
    disable_duet = yn("Disable duet", info.duet_disabled)
    disable_stitch = yn("Disable stitch", info.stitch_disabled)
    out(f"→ @{info.nickname} · {privacy} · AI-generated: yes")
    if ask("Publish now? [y/N]: ").strip().lower() != "y":
        out("Cancelled.")
        return None
    return ConfirmedPost(privacy, disable_comment, disable_duet, disable_stitch, f"{meta.title} {meta.hashtag_line}".strip()[:2200])


# ---------------------------------------------------------------- real client


class HttpTikTok:
    def __init__(self, cfg: TikTokCfg, refresh_token: str):
        s = load_settings()
        s.require("tiktok_client_key", "tiktok_client_secret")
        self.cfg = cfg
        self._token = self._refresh(refresh_token)

    @staticmethod
    def _refresh(refresh_token: str) -> str:
        s = load_settings()
        r = httpx.post(
            f"{API}/oauth/token/",
            data={"client_key": s.tiktok_client_key, "client_secret": s.tiktok_client_secret,
                  "grant_type": "refresh_token", "refresh_token": refresh_token},
            timeout=30,
        )
        if r.status_code != 200 or "access_token" not in r.json():
            raise ProviderError(f"tiktok oauth: HTTP {r.status_code} {r.text[:200]}")
        return r.json()["access_token"]

    def _post(self, path: str, json: dict) -> dict:
        @api_retry(exceptions=(httpx.HTTPError,), attempts=3, max_wait_s=15)
        def _go():
            return httpx.post(f"{API}{path}", json=json, timeout=60,
                              headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json; charset=UTF-8"})

        try:
            r = _go()
        except httpx.HTTPError as e:
            raise ProviderError(f"tiktok {path}: {e}") from e
        data = r.json() if r.content else {}
        err = data.get("error", {})
        if r.status_code >= 400 or (err and err.get("code") not in (None, "ok")):
            raise ProviderError(f"tiktok {path}: HTTP {r.status_code} {err or r.text[:200]}")
        return data.get("data", {})

    def creator_info(self) -> CreatorInfo:
        d = self._post("/post/publish/creator_info/query/", {})
        return CreatorInfo(
            nickname=d.get("creator_nickname", "?"),
            privacy_options=list(d.get("privacy_level_options", [])),
            comment_disabled=bool(d.get("comment_disabled", False)),
            duet_disabled=bool(d.get("duet_disabled", False)),
            stitch_disabled=bool(d.get("stitch_disabled", False)),
            max_duration_s=int(d.get("max_video_post_duration_sec", 0)),
        )

    def init_upload(self, post: ConfirmedPost, video_size: int, chunk_size: int, total_chunks: int, is_aigc: bool) -> tuple[str, str]:
        d = self._post("/post/publish/video/init/", {
            "post_info": {
                "title": post.title, "privacy_level": post.privacy_level,
                "disable_duet": post.disable_duet, "disable_comment": post.disable_comment,
                "disable_stitch": post.disable_stitch, "video_cover_timestamp_ms": 1000,
                "is_aigc": is_aigc,
            },
            "source_info": {"source": "FILE_UPLOAD", "video_size": video_size,
                            "chunk_size": chunk_size, "total_chunk_count": total_chunks},
        })
        return d["publish_id"], d["upload_url"]

    def upload_chunk(self, upload_url: str, data: bytes, start: int, end: int, total: int) -> None:
        @api_retry(exceptions=(httpx.HTTPError,), attempts=3, max_wait_s=15)
        def _go():
            return httpx.put(upload_url, content=data, timeout=300, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(data)),
                "Content-Range": f"bytes {start}-{end}/{total}",
            })

        r = _go()
        if r.status_code not in (200, 201, 206):
            raise ProviderError(f"tiktok upload chunk {start}-{end}: HTTP {r.status_code} {r.text[:200]}")

    def fetch_status(self, publish_id: str) -> dict:
        return self._post("/post/publish/status/fetch/", {"publish_id": publish_id})

    def query_videos(self, video_ids: list[str]) -> list[dict]:
        """Public metrics of the videos we posted (scope video.list): view/like/comment/share."""
        fields = "id,view_count,like_count,comment_count,share_count,create_time"
        d = self._post(f"/video/query/?fields={fields}", {"filters": {"video_ids": video_ids[:20]}})
        return list(d.get("videos", []))


def build_client(cfg: TikTokCfg, lang: str) -> HttpTikTok:
    acc = cfg.accounts.get(lang)
    if acc is None:
        raise ConfigError(f"publish.yaml has no TikTok account for lang={lang!r}")
    s = load_settings()
    s.require(acc.refresh_token_env.lower())
    return HttpTikTok(cfg, getattr(s, acc.refresh_token_env.lower()))


# ---------------------------------------------------------------- publish


def chunk_plan(size: int, chunk: int) -> list[tuple[int, int]]:
    """[(start, end_inclusive)]. The last chunk may be larger than chunk_size (TikTok allows it)."""
    n = max(1, size // chunk)
    out = []
    for i in range(n):
        start = i * chunk
        end = size - 1 if i == n - 1 else start + chunk - 1
        out.append((start, end))
    return out


def publish(
    client: TikTokClient,
    cfg: PublishConfig,
    store: PublicationStore,
    *,
    story_id: str,
    lang: str,
    mp4: Path,
    meta: Metadata,
    ask: Ask,
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> Publication | None:
    tt = cfg.tiktok
    if (dup := store.already_published(story_id, lang, "tiktok")) is not None:
        raise ConfigError(f"{story_id}/{lang} was already published to TikTok: {dup.platform_video_id} ({dup.status})")

    info = client.creator_info()
    post = confirm(info, meta, ask, out)
    if post is None:
        return None

    size = mp4.stat().st_size
    plan = chunk_plan(size, tt.chunk_size_bytes)
    publish_id, upload_url = client.init_upload(post, size, tt.chunk_size_bytes, len(plan), tt.is_aigc)

    # RECORD IMMEDIATELY once the publish_id is known
    pub = store.record(
        render_path=str(mp4), story_id=story_id, lang=lang, platform="tiktok",
        platform_video_id=publish_id, caption=post.title, hashtags=meta.hashtags,
        made_for_kids=True, is_aigc=tt.is_aigc, contains_synthetic_media=True,
        status="tiktok_processing", extra={"nickname": info.nickname, "privacy_level": post.privacy_level},
    )

    with mp4.open("rb") as f:
        for start, end in plan:
            f.seek(start)
            client.upload_chunk(upload_url, f.read(end - start + 1), start, end, size)

    deadline = time.monotonic() + tt.poll_timeout_s
    while True:
        st = client.fetch_status(publish_id)
        status = st.get("status")
        if status == "PUBLISH_COMPLETE":
            ids = st.get("publicaly_available_post_id") or st.get("publicly_available_post_id") or []
            note = "PUBLISH_COMPLETE = published, NOT passed moderation"
            store.update_status(pub.id, "tiktok_published", note, post_ids=ids)
            log.info("TikTok %s/%s → %s (%s)", story_id, lang, ids or publish_id, note)
            return store.list(platform="tiktok")[-1]
        if status == "FAILED":
            reason = st.get("fail_reason", "?")
            store.update_status(pub.id, "failed", f"fail_reason={reason}")
            log.error("TikTok %s FAILED: %s", publish_id, reason)
            return store.list(platform="tiktok")[-1]
        if time.monotonic() > deadline:
            log.warning("TikTok %s is still %s after %.0fs — check again later with --check", publish_id, status, tt.poll_timeout_s)
            return pub
        sleep(tt.poll_interval_s)


# ---------------------------------------------------------------- FakeTikTok


class FakeTikTok:
    def __init__(self, nickname="storyforge_test", privacy=("PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "SELF_ONLY"), statuses=None):
        self.calls: list[tuple] = []
        self._info = CreatorInfo(nickname, list(privacy), False, False, True, 600)
        self._statuses = list(statuses or ["PROCESSING_UPLOAD", "PUBLISH_COMPLETE"])

    def creator_info(self) -> CreatorInfo:
        self.calls.append(("creator_info",))
        return self._info

    def init_upload(self, post, video_size, chunk_size, total_chunks, is_aigc):
        self.calls.append(("init", post, video_size, chunk_size, total_chunks, is_aigc))
        return "pub123", "https://upload.fake/x"

    def upload_chunk(self, upload_url, data, start, end, total):
        self.calls.append(("chunk", start, end, total, len(data)))

    def query_videos(self, video_ids):
        self.calls.append(("query", tuple(video_ids)))
        return [{"id": v, "view_count": 120, "like_count": 5, "comment_count": 1, "share_count": 2} for v in video_ids]

    def fetch_status(self, publish_id):
        status = self._statuses.pop(0) if len(self._statuses) > 1 else self._statuses[0]
        self.calls.append(("status", publish_id, status))
        d = {"status": status}
        if status == "PUBLISH_COMPLETE":
            d["publicaly_available_post_id"] = ["7000000000000000001"]
        return d

"""YouTube publishing — OAuth refresh token, upload as Private, wait, then publish (D-011, D-021).

Three things not to forget (CLAUDE.md):
- Record `platform_video_id` IMMEDIATELY, before the thumbnail/playlist/anything else.
- `status.failureReason` is a technical error, NOT a policy signal. The policy signal
  is in `status.rejectionReason` (and ytRating, regionRestriction).
- 429 / quotaExceeded → stop the upload queue for the day, do not keep retrying.

Mandatory flags: `selfDeclaredMadeForKids=true` (D-007), `containsSyntheticMedia=true` (part D).
The real client wraps google-api-python-client; tests use `FakeYouTube`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from storyforge.comply.models import ProviderError
from storyforge.core.config import ConfigError, PublishConfig, YouTubeCfg, load_settings
from storyforge.core.retry import api_retry
from storyforge.publish.metadata import Metadata
from storyforge.publish.publications import Publication, PublicationStore

log = logging.getLogger(__name__)

POLICY_REJECTIONS = {"inappropriate", "termsOfUse", "copyright", "claim", "trademark", "uploaderAccountSuspended", "uploaderAccountClosed"}


class QuotaExhausted(RuntimeError):
    """429 or quotaExceeded — the caller stops the queue until tomorrow."""


class YouTubeClient(Protocol):
    def insert_video(self, body: dict, media_path: Path) -> str: ...
    def set_thumbnail(self, video_id: str, image_path: Path) -> None: ...
    def playlist_insert(self, playlist_id: str, video_id: str) -> None: ...
    def get_status(self, video_id: str) -> dict: ...
    def set_privacy(self, video_id: str, privacy: str) -> None: ...


# ---------------------------------------------------------------- real client


class GoogleYouTube:
    def __init__(self, refresh_token: str):
        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as e:
            raise ConfigError("google-api-python-client / google-auth is missing — pip install -r requirements.txt") from e
        s = load_settings()
        s.require("yt_client_id", "yt_client_secret")
        creds = Credentials(
            None, refresh_token=refresh_token, token_uri="https://oauth2.googleapis.com/token",
            client_id=s.yt_client_id, client_secret=s.yt_client_secret,
            scopes=["https://www.googleapis.com/auth/youtube.force-ssl"],
        )
        self._yt = build("youtube", "v3", credentials=creds, cache_discovery=False)

    @staticmethod
    def _translate(e: Exception) -> Exception:
        status = getattr(getattr(e, "resp", None), "status", None)
        text = str(e)
        if status == 429 or "quotaExceeded" in text or "uploadLimitExceeded" in text or "rateLimitExceeded" in text:
            return QuotaExhausted(text[:300])
        return ProviderError(text[:500])

    def insert_video(self, body: dict, media_path: Path) -> str:
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(media_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        try:
            req = self._yt.videos().insert(part="snippet,status", body=body, media_body=media)
            resp = None
            while resp is None:
                _, resp = req.next_chunk()
            return resp["id"]
        except Exception as e:
            raise self._translate(e) from e

    def set_thumbnail(self, video_id: str, image_path: Path) -> None:
        try:
            self._yt.thumbnails().set(videoId=video_id, media_body=str(image_path)).execute()
        except Exception as e:
            raise self._translate(e) from e

    def playlist_insert(self, playlist_id: str, video_id: str) -> None:
        body = {"snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}
        try:
            self._yt.playlistItems().insert(part="snippet", body=body).execute()
        except Exception as e:
            raise self._translate(e) from e

    def get_status(self, video_id: str) -> dict:
        @api_retry(attempts=3, max_wait_s=15)
        def _go():
            return self._yt.videos().list(id=video_id, part="status,processingDetails,contentDetails").execute()

        try:
            resp = _go()
        except Exception as e:
            raise self._translate(e) from e
        items = resp.get("items") or []
        if not items:
            raise ProviderError(f"video {video_id} does not exist (was it deleted?)")
        return items[0]

    def set_privacy(self, video_id: str, privacy: str) -> None:
        try:
            self._yt.videos().update(part="status", body={"id": video_id, "status": {"privacyStatus": privacy}}).execute()
        except Exception as e:
            raise self._translate(e) from e


def build_client(cfg: YouTubeCfg, lang: str) -> GoogleYouTube:
    ch = cfg.channels.get(lang)
    if ch is None:
        raise ConfigError(f"publish.yaml has no YouTube channel for lang={lang!r}")
    s = load_settings()
    s.require(ch.refresh_token_env.lower())
    return GoogleYouTube(getattr(s, ch.refresh_token_env.lower()))


# ---------------------------------------------------------------- upload


def video_body(meta: Metadata, cfg: YouTubeCfg, lang: str) -> dict:
    ch = cfg.channels[lang]
    return {
        "snippet": {
            "title": meta.title,
            "description": f"{meta.description}\n\n{meta.hashtag_line}".strip(),
            "tags": meta.hashtags[:30],
            "categoryId": cfg.category_id,
            "defaultLanguage": ch.default_language,
            "defaultAudioLanguage": ch.default_language,
        },
        "status": {
            "privacyStatus": cfg.privacy_initial,
            "selfDeclaredMadeForKids": cfg.made_for_kids,
            "containsSyntheticMedia": cfg.contains_synthetic_media,
            "license": "youtube",
            "embeddable": True,
        },
    }


@dataclass
class UploadResult:
    publication: Publication
    thumbnail_ok: bool
    playlist_ok: bool


def upload(
    client: YouTubeClient,
    cfg: PublishConfig,
    store: PublicationStore,
    *,
    story_id: str,
    lang: str,
    mp4: Path,
    thumbnail: Path | None,
    meta: Metadata,
) -> UploadResult:
    yt = cfg.youtube
    if (dup := store.already_published(story_id, lang, "youtube")) is not None:
        raise ConfigError(f"{story_id}/{lang} was already published to YouTube: {dup.platform_video_id} ({dup.status})")

    body = video_body(meta, yt, lang)
    video_id = client.insert_video(body, mp4)  # QuotaExhausted propagates outward → stop the queue

    # RECORD IMMEDIATELY — before the thumbnail, playlist, everything
    pub = store.record(
        render_path=str(mp4), story_id=story_id, lang=lang, platform="youtube",
        platform_video_id=video_id, caption=meta.title, hashtags=meta.hashtags,
        made_for_kids=yt.made_for_kids, is_aigc=False, contains_synthetic_media=yt.contains_synthetic_media,
        status="uploaded_private",
    )
    log.info("YouTube %s/%s → %s (private)", story_id, lang, video_id)

    thumb_ok = playlist_ok = False
    if thumbnail is not None and thumbnail.exists():
        try:
            client.set_thumbnail(video_id, thumbnail)
            thumb_ok = True
        except (ProviderError, QuotaExhausted) as e:
            log.warning("thumbnail failed (the video is already up): %s", e)
    pl = yt.channels[lang].playlist_id
    if pl:
        try:
            client.playlist_insert(pl, video_id)
            playlist_ok = True
        except (ProviderError, QuotaExhausted) as e:
            log.warning("playlist failed (the video is already up): %s", e)
    return UploadResult(pub, thumb_ok, playlist_ok)


# ---------------------------------------------------------------- wait, then publish


@dataclass
class CheckResult:
    pub_id: str
    video_id: str
    decision: str  # "published" | "wait" | "rejected" | "processing" | "failed_technical"
    detail: str = ""


def evaluate_status(item: dict, uploaded_at: datetime, wait_hours: float, now: datetime) -> tuple[str, str]:
    """Classify the video status per docs/03-COMPLIANCE.md G3. Pure, testable."""
    st = item.get("status", {})
    cd = item.get("contentDetails", {})
    pd = item.get("processingDetails", {})

    rej = st.get("rejectionReason")
    if rej:
        return "rejected", f"rejectionReason={rej}" + (" (policy)" if rej in POLICY_REJECTIONS else "")
    if st.get("uploadStatus") in ("rejected", "deleted"):
        return "rejected", f"uploadStatus={st.get('uploadStatus')}"
    if cd.get("contentRating", {}).get("ytRating") == "ytAgeRestricted":
        return "rejected", "ytAgeRestricted — for a children's channel this is completely broken"
    blocked = cd.get("regionRestriction", {}).get("blocked") or []
    if blocked:
        return "rejected", f"regionRestriction.blocked={blocked}"
    if st.get("uploadStatus") == "failed" or st.get("failureReason"):
        # purely technical (codec, conversion, invalidFile) — not a policy signal
        return "failed_technical", f"failureReason={st.get('failureReason')}"
    if pd.get("processingStatus") not in ("succeeded",) and st.get("uploadStatus") != "processed":
        return "processing", f"processingStatus={pd.get('processingStatus')} uploadStatus={st.get('uploadStatus')}"
    if st.get("privacyStatus") == "public":
        return "published", "already public"
    if now < uploaded_at + timedelta(hours=wait_hours):
        remaining = uploaded_at + timedelta(hours=wait_hours) - now
        return "wait", f"safety window has {remaining.total_seconds() / 60:.0f} minutes left"
    return "ready", "processing done, safety window over, no rejection signal"


def check_and_publish(client: YouTubeClient, cfg: PublishConfig, store: PublicationStore, now: datetime | None = None) -> list[CheckResult]:
    now = now or datetime.now(UTC)
    out: list[CheckResult] = []
    for pub in store.list(platform="youtube", status="uploaded_private"):
        try:
            item = client.get_status(pub.platform_video_id)
        except ProviderError as e:
            out.append(CheckResult(pub.id, pub.platform_video_id, "error", str(e)[:200]))
            continue
        uploaded_at = datetime.fromisoformat(pub.published_at)
        decision, detail = evaluate_status(item, uploaded_at, cfg.youtube.checks_wait_hours, now)
        if decision == "ready":
            client.set_privacy(pub.platform_video_id, "public")
            store.update_status(pub.id, "public", detail)
            decision = "published"
            log.info("YouTube %s → PUBLIC", pub.platform_video_id)
        elif decision == "rejected":
            store.update_status(pub.id, "rejected", detail)
            log.error("YouTube %s REJECTED: %s", pub.platform_video_id, detail)
        elif decision == "published":
            store.update_status(pub.id, "public", detail)
        elif decision == "failed_technical":
            store.update_status(pub.id, "failed", detail)
            log.warning("YouTube %s technical error (not a policy issue): %s", pub.platform_video_id, detail)
        out.append(CheckResult(pub.id, pub.platform_video_id, decision, detail))
    return out


# ---------------------------------------------------------------- FakeYouTube


class FakeYouTube:
    """For tests: remembers every call; `status_for` feeds get_status; `quota_after` simulates a 429."""

    def __init__(self, status_for: dict | None = None, quota_after: int | None = None, fail_thumbnail: bool = False):
        self.calls: list[tuple] = []
        self.status_for = status_for or {}
        self.quota_after = quota_after
        self.fail_thumbnail = fail_thumbnail
        self.n = 0

    def insert_video(self, body: dict, media_path: Path) -> str:
        if self.quota_after is not None and self.n >= self.quota_after:
            raise QuotaExhausted("fake quotaExceeded")
        self.n += 1
        vid = f"vid{self.n}"
        self.calls.append(("insert", vid, body, str(media_path)))
        return vid

    def set_thumbnail(self, video_id: str, image_path: Path) -> None:
        if self.fail_thumbnail:
            raise ProviderError("fake thumbnail failure")
        self.calls.append(("thumbnail", video_id, str(image_path)))

    def playlist_insert(self, playlist_id: str, video_id: str) -> None:
        self.calls.append(("playlist", playlist_id, video_id))

    def get_status(self, video_id: str) -> dict:
        self.calls.append(("status", video_id))
        return self.status_for.get(video_id, {"status": {"uploadStatus": "processed", "privacyStatus": "private"}, "processingDetails": {"processingStatus": "succeeded"}})

    def set_privacy(self, video_id: str, privacy: str) -> None:
        self.calls.append(("privacy", video_id, privacy))

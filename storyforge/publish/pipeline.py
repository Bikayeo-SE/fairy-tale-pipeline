"""Core of publishing one render — shared by scripts/publish_one.py and produce/worker.py.

G2 → YouTube (Private) or TikTok (confirmation screen, needs `ask`). No sys.exit; returns a `PublishOutcome`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from storyforge.comply import gate_script, gate_upload
from storyforge.core.config import (
    ROOT,
    ConfigError,
    PublishConfig,
    load_publish,
    load_tale,
)
from storyforge.ingest.script_parser import load_script
from storyforge.publish import metadata, tiktok, youtube
from storyforge.publish.publications import PublicationStore

log = logging.getLogger(__name__)


@dataclass
class PublishOutcome:
    status: str  # done | blocked | declined | paused | quota
    message: str
    platform_video_id: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "done"


def pause_path(cfg: PublishConfig) -> Path:
    p = cfg.pause_file
    return p if p.is_absolute() else ROOT / p


def is_paused(cfg: PublishConfig) -> str | None:
    p = pause_path(cfg)
    if not p.exists():
        return None
    until = datetime.fromisoformat(json.loads(p.read_text(encoding="utf-8"))["until"])
    return until.isoformat() if datetime.now(UTC) < until else None


def pause_until_tomorrow(cfg: PublishConfig, reason: str) -> datetime:
    # the YouTube quota resets at midnight Pacific time; 08:00 UTC is certainly past it
    now = datetime.now(UTC)
    until = (now + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
    p = pause_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"until": until.isoformat(), "reason": reason, "at": now.isoformat()}), encoding="utf-8")
    log.error("UPLOAD QUEUE PAUSED until %s: %s", until.isoformat(), reason)
    return until


def publish_render(
    work_dir: Path,
    lang: str,
    platform: str,
    *,
    mp4: Path | None = None,
    ask: Callable[[str], str] | None = None,
    cfg: PublishConfig | None = None,
) -> PublishOutcome:
    cfg = cfg or load_publish()
    store = PublicationStore(cfg.publications_file)
    gated = work_dir / "script.gated.json"
    if not gated.exists():
        raise ConfigError(f"{gated} does not exist — this render has not passed G0, so it is not published")
    script = load_script(gated)
    tale = load_tale(script.slug)
    fmt = (cfg.youtube if platform == "youtube" else cfg.tiktok).format
    mp4 = mp4 or ROOT / "out" / "renders" / script.slug / script.chapter / f"{script.story_id}-{lang}-{fmt}.mp4"
    if not mp4.exists():
        raise ConfigError(f"{mp4} does not exist — {platform} needs the {fmt} render; render with --format {fmt}")

    if platform == "youtube" and (until := is_paused(cfg)):
        return PublishOutcome("paused", f"the upload queue is paused until {until}")

    # ---- G2
    g0deps = gate_script.build_deps()
    moderator = next((p for p in g0deps.providers if hasattr(p, "classify_image")), None)
    cand = gate_upload.UploadCandidate(script.story_id, lang, mp4, work_dir, script, fmt)
    g2 = gate_upload.run(cand, gate_upload.UploadGateDeps(moderator, g0deps.log, g0deps.rs))
    if not g2.passed:
        return PublishOutcome("blocked", f"G2 {g2.verdict}: " + "; ".join(f"{r.rule}: {r.detail}" for r in g2.screening.reasons))

    tpl = (cfg.youtube if platform == "youtube" else cfg.tiktok).templates[lang]
    meta = metadata.build(script, tale, lang, tpl, g0deps.rs)

    if platform == "youtube":
        client = youtube.build_client(cfg.youtube, lang)
        thumb = ROOT / "assets" / "scenes" / script.story_id / fmt / "01.png"
        try:
            res = youtube.upload(client, cfg, store, story_id=script.story_id, lang=lang, mp4=mp4,
                                 thumbnail=thumb if thumb.exists() else None, meta=meta)
        except youtube.QuotaExhausted as e:
            pause_until_tomorrow(cfg, str(e))
            return PublishOutcome("quota", str(e))
        return PublishOutcome("done", f"PRIVATE https://youtu.be/{res.publication.platform_video_id}", res.publication.platform_video_id)

    if ask is None:
        raise ConfigError("TikTok needs a human confirmation screen (ask) — D-006; the worker never posts to TikTok by itself")
    client = tiktok.build_client(cfg.tiktok, lang)
    pub = tiktok.publish(client, cfg, store, story_id=script.story_id, lang=lang, mp4=mp4, meta=meta, ask=ask)
    if pub is None:
        return PublishOutcome("declined", "the person declined at the confirmation screen")
    return PublishOutcome("done", f"TikTok {pub.platform_video_id} ({pub.status})", pub.platform_video_id)


def check_all(cfg: PublishConfig | None = None) -> list[youtube.CheckResult]:
    cfg = cfg or load_publish()
    store = PublicationStore(cfg.publications_file)
    out: list[youtube.CheckResult] = []
    for lang in cfg.youtube.channels:
        client = youtube.build_client(cfg.youtube, lang)
        out += youtube.check_and_publish(client, cfg, store)
    return out

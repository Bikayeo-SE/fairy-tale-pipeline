"""produce.worker: drain the queue, run G0 -> render -> G2 -> YouTube; TikTok goes to a confirmation queue.

Runs continuously (systemd service Restart=always) or `--once` for a single job. Each round:
1. is the queue paused (PAUSE, 429, spot_color_streak)? -> sleep.
2. claim a job -> render_story (pipeline) -> for each lang, each platform:
   - youtube: publish_render (G2 + upload Private). On quota -> pause the queue, the job is pushed back to the next morning.
   - tiktok: append to out/queue/tiktok_pending.jsonl; a human runs publish_one --platform tiktok (D-006).
3. human_queue -> job 'human'; config/API errors -> retry with backoff; at the max attempt -> 'failed'.

    python -m storyforge.produce.worker [--once] [--poll 30] [--worker-id name]
"""

from __future__ import annotations

import argparse
import json
import logging
import socket
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from storyforge.comply.models import ProviderError
from storyforge.core import queue
from storyforge.core.config import ROOT, ConfigError, load_settings
from storyforge.core.media import MediaError
from storyforge.produce import assemble, voice
from storyforge.produce.imagegen import SafetyBlocked
from storyforge.produce.images import ImagesNeedHuman
from storyforge.produce.pipeline import RenderOptions, render_story
from storyforge.publish import pipeline as pub

log = logging.getLogger(__name__)

TIKTOK_PENDING = ROOT / "out" / "queue" / "tiktok_pending.jsonl"


def _tiktok_pending(work_dir: Path, lang: str, story_id: str) -> None:
    TIKTOK_PENDING.parent.mkdir(parents=True, exist_ok=True)
    with TIKTOK_PENDING.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"story_id": story_id, "lang": lang, "work_dir": str(work_dir),
                            "queued_at": datetime.now(UTC).isoformat(),
                            "cmd": f"python scripts/publish_one.py {work_dir} --lang {lang} --platform tiktok"},
                           ensure_ascii=False) + "\n")


def process(job: queue.Job, *, render=render_story, publish=pub.publish_render, publish_enabled: bool | None = None) -> str:
    """Run one job. Returns the final status: done | human | queued | failed. `render`/`publish` can be injected for tests.
    `publish_enabled` None -> read PUBLISH_ENABLED from .env; when off, render fully and skip the publish step."""
    p = job.payload
    if publish_enabled is None:
        publish_enabled = load_settings().publish_enabled
    try:
        res = render(RenderOptions(
            script_path=Path(p["script_path"]), langs=list(p.get("langs", ["vi"])),
            formats=list(p["formats"]) if p.get("formats") else None,
            stub_images=bool(p.get("stub_images")), stub_voice=bool(p.get("stub_voice")), skip_gates=False,
        ))
    except (ImagesNeedHuman, SafetyBlocked) as e:
        queue.mark_human(job.id, getattr(e, "path", None), str(e))
        return "human"
    except (ConfigError, MediaError, ProviderError, voice.VoiceError, assemble.AssembleError) as e:
        log.error("job %d render error: %s", job.id, e)
        return queue.fail(job, f"render: {e}")
    if not res.ok:
        queue.mark_human(job.id, res.human_queue_path, f"render {res.status}")
        return "human"

    result = {"outputs": {k: str(v) for k, v in res.outputs.items()}, "publish": {}}
    if not publish_enabled:
        log.warning("job %d: PUBLISH_ENABLED=false: rendered, NOT published (%s)", job.id, ", ".join(result["outputs"]))
        result["publish"] = {"*": "skipped: PUBLISH_ENABLED=false"}
        queue.complete(job.id, result)
        return "done"
    for lang in res.langs:
        for platform in p.get("platforms", ["youtube"]):
            if platform == "tiktok":
                _tiktok_pending(res.work_dir, lang, res.script.story_id)
                result["publish"][f"{platform}/{lang}"] = "tiktok_pending (needs human confirmation)"
                continue
            try:
                out = publish(res.work_dir, lang, platform)
            except (ConfigError, ProviderError, MediaError) as e:
                log.error("job %d publish %s/%s error: %s", job.id, platform, lang, e)
                return queue.fail(job, f"publish {platform}/{lang}: {e}")
            result["publish"][f"{platform}/{lang}"] = f"{out.status}: {out.message}"
            if out.status == "quota":
                # the queue was already paused by the pipeline; this job is pushed back to the next morning and does not count as a retry
                until = pub.is_paused(pub.load_publish())
                return queue.fail(job, f"quota: {out.message}", retry=True,
                                  run_after=datetime.fromisoformat(until) if until else None)
            if out.status == "blocked":
                queue.mark_human(job.id, None, f"G2 blocked {platform}/{lang}: {out.message}")
                return "human"
    queue.complete(job.id, result)
    return "done"


def run_forever(worker_id: str, poll_s: float, once: bool = False) -> int:
    log.info("worker %s started", worker_id)
    while True:
        reason = queue.paused_reason()
        if reason:
            log.info("queue paused: %s; waiting %.0fs", reason, poll_s)
            if once:
                return 0
            time.sleep(poll_s)
            continue
        queue.release_stale()
        job = queue.claim(worker_id)
        if job is None:
            if once:
                log.info("no job")
                return 0
            time.sleep(poll_s)
            continue
        log.info("job %d %s (attempt %d/%d)", job.id, job.payload.get("script_path"), job.attempts, job.max_attempts)
        status = process(job)
        log.info("job %d -> %s", job.id, status)
        if once:
            return 0 if status in ("done", "human") else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--poll", type=float, default=30.0)
    ap.add_argument("--worker-id", default=f"{socket.gethostname()}-{int(time.time())}")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    return run_forever(args.worker_id, args.poll, args.once)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

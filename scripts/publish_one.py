"""Publish one finished render — the CLI shell around storyforge.publish.pipeline.

    python scripts/publish_one.py out/work/<story_id> --lang vi --platform youtube
    python scripts/publish_one.py out/work/<story_id> --lang vi --platform tiktok
    python scripts/publish_one.py --check            # poll private YouTube videos, publish once eligible

Exit codes: 0 done · 2 error/blocked (fail closed) · 3 the person declined at the confirmation screen · 4 queue paused (429).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storyforge.comply.models import ProviderError
from storyforge.core.config import ConfigError, load_settings
from storyforge.core.media import MediaError
from storyforge.publish.pipeline import check_all, publish_render

log = logging.getLogger("publish_one")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("work_dir", type=Path, nargs="?", help="out/work/<story_id>")
    ap.add_argument("--lang", default="vi", choices=["vi", "en"])
    ap.add_argument("--platform", default="youtube", choices=["youtube", "tiktok"])
    ap.add_argument("--mp4", type=Path, default=None, help="default out/renders/<story_id>-<lang>.mp4")
    ap.add_argument("--check", action="store_true", help="poll private YouTube videos, publish once eligible")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    if not load_settings().publish_enabled:
        raise ConfigError("PUBLISH_ENABLED is not switched on in .env — render only, no publishing. Set PUBLISH_ENABLED=true when ready.")
    if args.check:
        for r in check_all():
            log.info("%s: %s — %s", r.video_id, r.decision, r.detail)
        return 0
    if args.work_dir is None:
        raise ConfigError("work_dir is required (or --check)")
    res = publish_render(args.work_dir, args.lang, args.platform, mp4=args.mp4, ask=input)
    log.info("%s: %s", res.status, res.message)
    return {"done": 0, "blocked": 2, "declined": 3, "paused": 4, "quota": 4}[res.status]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ConfigError, MediaError, ProviderError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

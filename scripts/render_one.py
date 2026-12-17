"""Render one tale from a script JSON to .mp4 — the CLI shell around storyforge.produce.pipeline.

    python scripts/render_one.py examples/little-red-riding-hood.json                  # real images + voice, through G0/G1
    python scripts/render_one.py examples/... --lang vi,en                           # two versions, sharing the image set
    python scripts/render_one.py examples/... --format vertical,horizontal            # vertical 9:16 + horizontal 16:9
    python scripts/render_one.py examples/... --stub-images --stub-voice --skip-gates  # no keys needed

Exit codes: 0 done · 2 config/API error (fail closed) · 3 sent to the human review queue.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storyforge.animate.lipsync import LipsyncError
from storyforge.comply.models import ProviderError
from storyforge.core.config import ConfigError
from storyforge.core.media import MediaError
from storyforge.produce import assemble, voice
from storyforge.produce.imagegen import SafetyBlocked
from storyforge.produce.images import ImagesNeedHuman
from storyforge.produce.pipeline import RenderOptions, render_story

EXIT_HUMAN = 3
EXIT_ERROR = 2  # config/API/Rhubarb error — fail closed, like worker.py


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("script", type=Path, help="script JSON file")
    ap.add_argument("--lang", default="vi", help="vi | en | vi,en")
    ap.add_argument("--format", default=None, help="vertical | horizontal | vertical,horizontal (default: style.yaml default_formats)")
    ap.add_argument("--stub-images", action="store_true", help="placeholder images, no API call")
    ap.add_argument("--stub-voice", action="store_true", help="silent WAV, no TTS call")
    ap.add_argument("--music", type=Path, default=None, help="background-music file; empty = stub")
    ap.add_argument("--out", type=Path, default=None, help=".mp4 file (one lang, one format) or a directory; default out/renders/<slug>/<chapter>/")
    ap.add_argument("--work-dir", type=Path, default=None, help="intermediate directory")
    ap.add_argument("--prescale", type=int, default=None, help="override ken_burns.prescale_width for experiments")
    ap.add_argument("--skip-gates", action="store_true", help="SKIP G0 and G1 — for stub renders only. The output must NOT be published.")
    ap.add_argument("--skip-g0", action="store_true", help="SKIP G0 (a script with dialogue that has not been through the rewriter — stage 4), KEEP G1. The output must NOT be published.")
    ap.add_argument("--stage3d", action="store_true", help="build characters with Blender 3D instead of the 2D cut-out rig (a parallel route, needs the gems-cutout style)")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    opts = RenderOptions(
        script_path=args.script, langs=[x.strip() for x in args.lang.split(",") if x.strip()],
        formats=[x.strip() for x in args.format.split(",") if x.strip()] if args.format else None,
        stub_images=args.stub_images, stub_voice=args.stub_voice, skip_gates=args.skip_gates,
        skip_g0=args.skip_g0, music=args.music, out=args.out, work_dir=args.work_dir, prescale=args.prescale,
        stage3d=args.stage3d,
    )
    try:
        res = render_story(opts)
    except (ProviderError, LipsyncError) as e:
        # An API (Gemini/vision/moderation) error or Rhubarb breaking mid-run: stop cleanly, code 2 (worker.py also
        # treats ProviderError as a render error). A config error is still caught in __main__ so a test calling main() sees the ConfigError.
        logging.getLogger("render_one").error("provider/viseme error: %s", e)
        return EXIT_ERROR
    if not res.ok:
        return EXIT_HUMAN
    logging.getLogger("render_one").info("done %.1fs", res.seconds)
    for p in res.outputs.values():
        print(p)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ImagesNeedHuman, SafetyBlocked) as e:
        print(f"NEEDS A PERSON: {e}", file=sys.stderr)
        sys.exit(EXIT_HUMAN)
    except (ConfigError, MediaError, voice.VoiceError, assemble.AssembleError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(EXIT_ERROR)

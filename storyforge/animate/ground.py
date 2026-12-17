"""Background ground (spec 2026-09-22-rig-cutout section 4): vision returns the horizon + floor polygon +
sit/lie surfaces, normalised 0-1 to the canvas (the background is scaled to cover the canvas at the same
aspect ratio as the frame, so this is the same as normalising to the background). Vision tends to be lazy
and return a lazy axis-aligned rectangle covering nearly the whole frame instead of following the actual
walkable area: `validate_ground` catches that case with `LazyFloorError` (see `LAZY_FLOOR_AREA`,
`LAZY_EDGE_TOL`), and `load_or_build` asks vision again EXACTLY ONCE with a stronger note
(`STRICT_FLOOR_NOTE`) before giving up. A vision error (on every attempt) or geometry that is still wrong
after the retry -> `Ground.default()` (the old grid) with `fallback=True` and a warning - this is layout,
NOT moderation, so it does not fail closed; the pipeline writes `ground_fallback` to render_log. The cache
`bg_XX.ground.json` is keyed on BOTH the background's sha1 and `GROUND_PROMPT_VERSION` (background
regenerated at G1, or prompt wording / LazyFloor rule changed -> bump the version -> ask again). The
fallback is never written to the cache, and a stale cache with a mismatched key (sha or prompt version) is
deleted so the next run asks again instead of using it by mistake.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from PIL import Image

from storyforge.comply.llm import LLM
from storyforge.comply.models import ProviderError
from storyforge.produce.gems_assets import Background

log = logging.getLogger(__name__)

SURFACE_KINDS = ("bed", "chair", "rock", "table")
SIT_KINDS = ("chair", "bed", "rock")
LIE_KINDS = ("bed", "rock")
MIN_FLOOR_AREA = 0.10  # the floor must cover >= 10 % of the frame, otherwise vision is returning garbage
SCALE_MIN = 0.15
HORIZON_TOL = 0.02  # the horizon may sit at most 2 % of the frame below the highest floor point (vision draws it on the far floor edge)
HORIZON_GAP = 1e-3  # within that band, clamp the horizon 0.1 % above the floor so scale_at does not divide by ~0

GROUND_PROMPT_VERSION = 2  # changing the wording of ground_prompt or the LazyFloor rule means bumping this number (the cache invalidates itself)
LAZY_FLOOR_AREA = 0.55     # an axis-aligned rectangle covering more than this much of the frame = vision did not really look
# degrees: an edge deviating less than this counts as axis-aligned. The three real lazy cases measured in the
# 2026-09-22 render cache (bg_01/02/08 of little-red-riding-hood-gems-01) all returned ABSOLUTELY axis-aligned
# coordinates - edges off by exactly 0 deg, not "nearly 0" - so a narrow threshold still catches them. The old
# 3.0 was wide enough to wrongly flag a valid floor with mild perspective (an edge deviation of ~2.9 deg was
# measured on another real floor quad that is still valid); 0.5 is narrow enough to let edges that deviate by
# a few degrees because of perspective through, without missing any absolutely axis-aligned lazy case.
LAZY_EDGE_TOL = 0.5


class LazyFloorError(ValueError):
    """Vision returned the floor as a crude rectangle covering the whole lower half of the frame instead of following the real walkable area.
    Inherits ValueError so every place that already catches ValueError (Ground.from_dict, reading a corrupt cache) keeps working."""

_PT = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
GROUND_SCHEMA = {
    "type": "object",
    "properties": {
        "horizon_y": {"type": "number"},
        "floor": {"type": "array", "items": _PT, "minItems": 3},
        "surfaces": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(SURFACE_KINDS)},
                    "top": {"type": "array", "items": _PT, "minItems": 2},
                },
                "required": ["kind", "top"],
            },
        },
    },
    "required": ["horizon_y", "floor", "surfaces"],
}


@dataclass(frozen=True)
class Surface:
    kind: str
    top: list[tuple[float, float]]  # top-edge polyline, x increasing


def _polygon_area(pts: list[tuple[float, float]]) -> float:
    """Polygon area (shoelace); coordinates are normalised, so this is a fraction of the frame."""
    s = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        s += x0 * y1 - x1 * y0
    return abs(s) / 2


def _is_axis_rectangle(pts: list[tuple[float, float]]) -> bool:
    """Every edge is nearly axis-aligned (horizontal or vertical) and there are <= 5 vertices."""
    if len(pts) > 5:
        return False
    tol = math.tan(math.radians(LAZY_EDGE_TOL))
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        if dx < 1e-9 and dy < 1e-9:
            continue
        if not (dy <= tol * dx or dx <= tol * dy):
            return False
    return True


def _interp(poly: list[tuple[float, float]], x: float) -> float:
    """y on the polyline at x (clamped to the two ends)."""
    pts = sorted(poly)
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in pairwise(pts):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


@dataclass(frozen=True)
class Ground:
    horizon_y: float
    floor: list[tuple[float, float]]
    surfaces: list[Surface] = field(default_factory=list)
    fallback: bool = False

    @staticmethod
    def default(fallback: bool = False) -> Ground:
        """The old grid: horizon at 45 %, floor is the bottom 40 % of the frame."""
        return Ground(0.45, [(0.0, 0.60), (1.0, 0.60), (1.0, 1.0), (0.0, 1.0)], [], fallback)

    def clamp_x(self, x: float) -> float:
        """Clamp x to the horizontal extent of the floor (floor_span handles a column coinciding with a vertical edge at the border)."""
        xs = [p[0] for p in self.floor]
        return min(max(x, min(xs)), max(xs))

    def floor_span(self, x: float) -> tuple[float, float]:
        """(ymin, ymax) of the floor polygon on column x; a column outside the polygon -> x is clamped to the floor extent."""
        x = self.clamp_x(x)
        ys: list[float] = []
        n = len(self.floor)
        for i in range(n):
            x0, y0 = self.floor[i]
            x1, y1 = self.floor[(i + 1) % n]
            if x0 == x1:
                if abs(x - x0) < 1e-9:
                    ys += [y0, y1]
                continue
            lo, hi = min(x0, x1), max(x0, x1)
            if lo <= x <= hi:
                ys.append(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
        if len(ys) < 2:
            return (self.horizon_y, 1.0)
        return (min(ys), max(ys))

    def feet_y(self, x: float, depth_frac: float) -> float:
        """Feet y at column x: frac 0 = top edge of the floor, 1 = bottom edge."""
        ymin, ymax = self.floor_span(x)
        return ymin + (ymax - ymin) * depth_frac

    def scale_at(self, x: float, y_feet: float) -> float:
        """1 at the bottom edge of the floor, decreasing linearly towards the horizon; clamped to [SCALE_MIN, 1]."""
        _, ymax = self.floor_span(x)
        denom = max(1e-6, ymax - self.horizon_y)
        return min(1.0, max(SCALE_MIN, (y_feet - self.horizon_y) / denom))

    def surface_y(self, x: float, kinds: tuple[str, ...]) -> float | None:
        """Top edge of the surface in `kinds` nearest to column x (horizontal distance to the polyline's x extent)."""
        best: tuple[float, Surface] | None = None
        for s in self.surfaces:
            if s.kind not in kinds:
                continue
            xs = [p[0] for p in s.top]
            d = 0.0 if min(xs) <= x <= max(xs) else min(abs(x - min(xs)), abs(x - max(xs)))
            if best is None or d < best[0]:
                best = (d, s)
        return None if best is None else _interp(best[1].top, x)

    def to_dict(self) -> dict:
        return {
            "horizon_y": self.horizon_y,
            "floor": [list(p) for p in self.floor],
            "surfaces": [{"kind": s.kind, "top": [list(p) for p in s.top]} for s in self.surfaces],
        }

    @staticmethod
    def from_dict(d: dict) -> Ground:
        return validate_ground(d)


def validate_ground(d: dict) -> Ground:
    """Local check of the JSON (already normalised 0-1). Wrong -> ValueError; the caller decides on a fallback."""
    try:
        hy = float(d["horizon_y"])
        floor = [(float(p[0]), float(p[1])) for p in d["floor"]]
        surfaces = [
            Surface(str(s["kind"]), sorted((float(p[0]), float(p[1])) for p in s["top"])) for s in d.get("surfaces", [])
        ]
    except (KeyError, TypeError, ValueError, IndexError) as e:
        raise ValueError(f"ground JSON is corrupt: {e}") from e
    pts = floor + [p for s in surfaces for p in s.top]
    if not 0 <= hy <= 1 or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in pts):
        raise ValueError("ground: coordinates outside 0-1")
    if len(floor) < 3:
        raise ValueError("ground: floor needs >= 3 points")
    min_floor_y = min(y for _, y in floor)
    if hy > min_floor_y + HORIZON_TOL:
        raise ValueError(f"ground: horizon {hy:.2f} must be above every floor point (lowest {min_floor_y:.2f})")
    # vision often puts the far floor point on the horizon (or 1-2 % off): clamp the horizon slightly above the
    # floor so scale_at (which divides by ymax - horizon) does not divide by ~0 at that column
    hy = max(0.0, min(hy, min_floor_y - HORIZON_GAP))
    if _polygon_area(floor) < MIN_FLOOR_AREA:
        raise ValueError(f"ground: floor covers {_polygon_area(floor):.0%} < {MIN_FLOOR_AREA:.0%} of the frame")
    if _is_axis_rectangle(floor) and _polygon_area(floor) > LAZY_FLOOR_AREA:
        raise LazyFloorError(
            f"ground: floor is an axis-aligned rectangle covering {_polygon_area(floor):.0%} of the frame "
            f"(> {LAZY_FLOOR_AREA:.0%}) - vision wrapped the whole frame instead of following the walkable area"
        )
    for s in surfaces:
        if s.kind not in SURFACE_KINDS or len(s.top) < 2:
            raise ValueError(f"ground: surface {s.kind!r} is invalid")
    return Ground(hy, floor, surfaces)


STRICT_FLOOR_NOTE = (
    "YOUR PREVIOUS ANSWER WAS WRONG: the floor polygon was a rectangle covering the whole lower half of the frame. "
    "Look at the picture again and outline only the ground area where a character can actually set their feet."
)


def ground_prompt(width: int, height: int, strict_note: str = "") -> str:
    """Vision prompt for one background. Keep the words `horizon_y` and `W×H` verbatim - StubVision recognises the prompt by them."""
    return (
        f"The image is an animated-scene background with no characters, {width}×{height} pixels (origin top-left). "
        f"Return JSON in PIXELS: horizon_y = y of the horizon line (or where the ground meets the wall/far background); "
        f"floor = a polygon of 3-8 vertices [x, y] enclosing the area where a character can STAND or WALK (path, room floor, grass), "
        f"in order around the perimeter. The polygon must FOLLOW the real walkable area closely: if the path is a narrow strip "
        f"the polygon must be that narrow strip; do NOT return a rectangle covering the whole lower half of the frame, and do NOT include sky, walls, water "
        f"or tree canopy. {strict_note} "
        f"surfaces = a list of surfaces one can sit or lie on, each item {{kind: bed|chair|rock|table, "
        f"top: a polyline [x, y] along the TOP edge of the surface, 2-4 points}}; "
        f"if there are none, surfaces = []. Return only numbers and the keywords above."
    )


def _normalise(d: dict, w: int, h: int) -> dict:
    """Pixel -> 0-1. If the model already returned 0-1 (every value <= 1), keep it as is."""
    vals = (
        [float(d["horizon_y"])]
        + [float(v) for p in d["floor"] for v in p]
        + [float(v) for s in d.get("surfaces", []) for p in s["top"] for v in p]
    )
    if max(vals) <= 1:
        return d
    return {
        "horizon_y": float(d["horizon_y"]) / h,
        "floor": [[float(x) / w, float(y) / h] for x, y in d["floor"]],
        "surfaces": [
            {"kind": s["kind"], "top": [[float(x) / w, float(y) / h] for x, y in s["top"]]} for s in d.get("surfaces", [])
        ],
    }


def ask_ground(vision: LLM, bg_path: Path, strict_note: str = "") -> Ground:
    """One vision call for one background. Pixels -> normalised; wrong geometry -> ValueError (the caller decides on a fallback)."""
    with Image.open(bg_path) as im:
        w, h = im.size
    data, _ver = vision.generate_json(ground_prompt(w, h, strict_note), GROUND_SCHEMA, 0.0, (bg_path,))
    try:
        return validate_ground(_normalise(data, w, h))
    except LazyFloorError:
        raise
    except (KeyError, TypeError, ValueError, IndexError) as e:
        raise ValueError(f"ground {bg_path.name}: {e}") from e


def _sha1_8(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()[:8]


def load_or_build(bg: Background, vision: LLM, scenes_root: Path, story_id: str, fmt: str) -> Ground:
    """Cache `bg_XX.ground.json` (keyed on `bg_sha1` + `prompt_version`). Lazy floor -> ask again ONCE with a
    stronger note. Vision error / wrong geometry -> default(fallback=True), NOT cached (a stale cache with a
    mismatched key is deleted too, so the next run asks again instead of using it by mistake)."""
    cache = scenes_root / story_id / fmt / f"bg_{bg.idx:02d}.ground.json"
    sha = _sha1_8(bg.path)
    if cache.exists():
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            if d.get("bg_sha1") == sha and d.get("prompt_version") == GROUND_PROMPT_VERSION:
                return validate_ground(d)
        except (ValueError, OSError):
            pass
    try:
        try:
            g = ask_ground(vision, bg.path)
        except LazyFloorError as e:
            log.warning("ground scene %d (%s): %s -> asking again once", bg.idx, fmt, e)
            g = ask_ground(vision, bg.path, STRICT_FLOOR_NOTE)
    except (ProviderError, ValueError) as e:
        log.warning("ground scene %d (%s): %s -> fallback to the fixed grid", bg.idx, fmt, e)
        cache.unlink(missing_ok=True)
        return Ground.default(fallback=True)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps({**g.to_dict(), "bg_sha1": sha, "prompt_version": GROUND_PROMPT_VERSION,
                    "vision": getattr(vision, "model", "?")}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return g


def build_grounds(bgs: list[Background], vision: LLM, scenes_root: Path, story_id: str, fmt: str) -> dict[int, Ground]:
    return {bg.idx: load_or_build(bg, vision, scenes_root, story_id, fmt) for bg in bgs}

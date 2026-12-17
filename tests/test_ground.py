"""animate/ground.py: ground geometry, local validation, cache + fallback."""

import json
import logging
from typing import ClassVar

import pytest
from PIL import Image

from storyforge.animate import ground
from storyforge.comply.llm import FakeLLM
from storyforge.comply.models import ProviderError
from storyforge.core.config import load_animate
from storyforge.produce.gems_assets import Background


def _vision(data: dict) -> FakeLLM:
    """A fake vision that returns a fixed dict (FakeLLM takes handler(prompt, schema, images))."""
    return FakeLLM(lambda p, s, i: data)


def test_default_ground_matches_old_grid():
    g = ground.Ground.default()
    assert g.horizon_y == 0.45 and g.floor_span(0.5) == (pytest.approx(0.60), pytest.approx(1.0)) and g.fallback is False
    fr = load_animate().ground.depth_frac
    assert g.feet_y(0.5, fr["near"]) > g.feet_y(0.5, fr["mid"]) > g.feet_y(0.5, fr["far"]) > g.horizon_y
    assert g.scale_at(0.5, 1.0) == pytest.approx(1.0) and 0.15 <= g.scale_at(0.5, 0.62) < 0.5


def test_sloped_floor_and_surfaces():
    g = ground.Ground(0.4, [(0.0, 0.7), (1.0, 0.55), (1.0, 1.0), (0.0, 1.0)], [ground.Surface("bed", [(0.1, 0.72), (0.5, 0.70)])])
    ymin_l, _ = g.floor_span(0.0)
    ymin_r, _ = g.floor_span(1.0)
    assert ymin_l == pytest.approx(0.7) and ymin_r == pytest.approx(0.55)
    assert g.feet_y(0.5, 0.0) == pytest.approx(0.625)  # frac 0 = the top edge of the floor at x
    assert g.surface_y(0.3, ("bed", "chair")) == pytest.approx(0.71) and g.surface_y(0.3, ("chair",)) is None
    assert g.surface_y(0.9, ("bed",)) == pytest.approx(0.70)  # clamped to the end of the polyline
    # a column that does not cross the floor -> x is clamped to the floor extent
    g2 = ground.Ground(0.4, [(0.2, 0.6), (0.8, 0.6), (0.8, 1.0), (0.2, 1.0)], [])
    assert g2.clamp_x(0.05) == pytest.approx(0.2) and g2.floor_span(0.05) == g2.floor_span(0.2)


def test_validate_rejects_bad_geometry():
    ok = {"horizon_y": 0.4, "floor": [[0, 0.6], [1, 0.6], [1, 1], [0, 1]], "surfaces": []}
    g = ground.validate_ground(ok)
    assert g.floor[0] == (0.0, 0.6)
    for bad in (
        dict(ok, horizon_y=0.7),  # horizon below the floor
        dict(ok, floor=[[0, 0.6], [1, 0.6]]),  # < 3 points
        dict(ok, floor=[[0, 0.98], [1, 0.98], [1, 1], [0, 1]]),  # area < 10 %
        dict(ok, surfaces=[{"kind": "cloud", "top": [[0, 0.5], [1, 0.5]]}]),
        dict(ok, floor=[[0, 0.6], [2, 0.6], [1, 1], [0, 1]]),  # outside 0-1
    ):
        with pytest.raises(ValueError):
            ground.validate_ground(bad)


def test_ask_ground_normalises_pixels(tmp_path):
    p = tmp_path / "bg.png"
    Image.new("RGB", (200, 400), (1, 2, 3)).save(p)
    v = _vision({"horizon_y": 160, "floor": [[0, 240], [200, 240], [200, 400], [0, 400]], "surfaces": [{"kind": "bed", "top": [[20, 300], [100, 296]]}]})
    g = ground.ask_ground(v, p)
    assert g.horizon_y == pytest.approx(0.4) and g.floor[1] == (pytest.approx(1.0), pytest.approx(0.6)) and g.surfaces[0].top[0] == (pytest.approx(0.1), pytest.approx(0.75))
    assert "horizon_y" in v.calls[0] and "200×400" in v.calls[0]


def test_load_or_build_caches_by_bg_sha1_and_falls_back(tmp_path, caplog):
    root = tmp_path / "scenes"
    d = root / "s-01" / "vertical"
    d.mkdir(parents=True)
    p = d / "bg_03.png"
    Image.new("RGB", (100, 200), (1, 2, 3)).save(p)
    bg = Background(3, p, "p", 1, 0)
    v = _vision({"horizon_y": 80, "floor": [[0, 120], [100, 120], [100, 200], [0, 200]], "surfaces": []})
    g = ground.load_or_build(bg, v, root, "s-01", "vertical")
    assert g.fallback is False and (d / "bg_03.ground.json").exists()
    assert json.loads((d / "bg_03.ground.json").read_text(encoding="utf-8"))["bg_sha1"]
    n = len(v.calls)
    ground.load_or_build(bg, v, root, "s-01", "vertical")
    assert len(v.calls) == n  # cache
    Image.new("RGB", (100, 200), (9, 9, 9)).save(p)  # background regenerated -> ask again

    class Boom:
        model = "boom"
        calls: ClassVar[list] = []

        def generate_json(self, *a, **k):
            raise ProviderError("vision is dead")

    with caplog.at_level(logging.WARNING):
        g2 = ground.load_or_build(bg, Boom(), root, "s-01", "vertical")
    assert g2.fallback is True and g2.horizon_y == 0.45 and "fallback" in caplog.text
    assert not (d / "bg_03.ground.json").exists()  # the fallback is not cached


def test_validate_tolerates_floor_point_on_horizon_but_rejects_below():
    """Vision often returns a far floor point ON the horizon (hy == min_floor_y) or off by 1-2 %: accept it, and clamp the horizon
    slightly above the floor so scale_at does not divide by ~0. A horizon clearly below the floor (> 2 %) is still rejected."""
    base = {"floor": [[0, 0.6], [1, 0.6], [1, 1], [0, 1]], "surfaces": []}
    g = ground.validate_ground(dict(base, horizon_y=0.6))  # exactly equal
    assert g.horizon_y == pytest.approx(0.6 - 1e-3) and g.scale_at(0.5, 1.0) == 1.0 and g.scale_at(0.5, 0.6) == ground.SCALE_MIN
    g = ground.validate_ground(dict(base, horizon_y=0.615))  # slightly below, within the 2 % band
    assert g.horizon_y == pytest.approx(0.6 - 1e-3)
    g = ground.validate_ground(dict(base, horizon_y=0.59))  # slightly above: kept as is
    assert g.horizon_y == pytest.approx(0.59)
    with pytest.raises(ValueError, match="horizon"):
        ground.validate_ground(dict(base, horizon_y=0.63))
    # a floor touching the top edge (min_floor_y = 0): the horizon is clamped to be non-negative. A narrow strip (not a rectangle
    # covering the whole frame) so it does not trip the new LazyFloor rule.
    g = ground.validate_ground({"floor": [[0, 0.0], [1, 0.0], [1, 0.5], [0, 0.5]], "surfaces": [], "horizon_y": 0.0})
    assert g.horizon_y == 0.0


def test_large_rectangular_floor_is_rejected():
    """Vision often returns the floor as a crude rectangle covering the whole lower half of the frame (bg_01/02/08 of the real story
    did exactly that). 'depth_frac 60 % of a shape like that' lands in mid-air."""
    lazy = {"horizon_y": 0.40, "floor": [[0.0, 0.42], [1.0, 0.42], [1.0, 1.0], [0.0, 1.0]], "surfaces": []}
    with pytest.raises(ground.LazyFloorError):
        ground.validate_ground(lazy)
    assert issubclass(ground.LazyFloorError, ValueError)


def test_real_trail_floor_still_passes():
    """A polygon that follows a trail (many vertices, slanted edges) is not wrongly blocked by the new rule."""
    path = {
        "horizon_y": 0.41,
        "floor": [[0.75, 0.42], [0.69, 0.47], [0.52, 0.55], [0.33, 0.73], [0.20, 1.0],
                  [0.85, 1.0], [0.78, 0.87], [0.85, 0.73], [0.85, 0.47]],
        "surfaces": [],
    }
    assert ground.validate_ground(path).fallback is False


def test_lazy_floor_is_asked_again_once_then_falls_back(tmp_path, caplog):
    """LazyFloorError -> ask again ONCE with a stronger note; if it is still lazy, fall back, no cache."""
    lazy = {"horizon_y": 0.40, "floor": [[0.0, 0.42], [1.0, 0.42], [1.0, 1.0], [0.0, 1.0]], "surfaces": []}
    prompts: list[str] = []

    def handler(p, s, i):
        prompts.append(p)
        return lazy

    bg_path = tmp_path / "bg_01.png"
    Image.new("RGB", (100, 100), "white").save(bg_path)
    bg = Background(idx=1, path=bg_path, prompt="p", attempts=1, ladder_step=0)
    g = ground.load_or_build(bg, FakeLLM(handler), tmp_path, "s", "vertical")
    assert len(prompts) == 2 and prompts[0] != prompts[1]
    assert g.fallback is True
    assert not (tmp_path / "s" / "vertical" / "bg_01.ground.json").exists()


def test_mild_perspective_floor_not_mistaken_for_lazy():
    """Review round 2: LAZY_EDGE_TOL = 3.0 (the old value) wrongly flagged a perfectly valid mild-perspective quad -
    57 % area, steepest edge (0.98,0.40)->(0.95,1.0) off the vertical axis by atan(0.03/0.60) ~ 2.86 deg. Tightened
    to 0.5 deg (below this ~2.86 deg) so a perspective floor passes while the absolutely axis-aligned lazy case is still caught
    (see test_three_real_lazy_floors_from_gems_01_cache below)."""
    perspective = {"horizon_y": 0.30, "floor": [[0.02, 0.37], [0.98, 0.40], [0.95, 1.0], [0.05, 1.0]], "surfaces": []}
    g = ground.validate_ground(perspective)  # must not raise LazyFloorError
    assert g.fallback is False


def test_three_real_lazy_floors_from_gems_01_cache():
    """Coordinates COPIED VERBATIM (no file reads - the test does not depend on assets) from three real caches measured on a
    real render on 2026-09-22: assets/scenes/little-red-riding-hood-gems-01/vertical/bg_0{1,2,8}.ground.json.
    All three are ABSOLUTELY axis-aligned (every edge off by exactly 0 deg), so `_is_axis_rectangle` catches them at ANY
    LAZY_EDGE_TOL >= 0 - unlike the perspective case in the test above (off by ~2.9 deg, caught only when the threshold is >= ~2.86 deg).
    Re-measuring the real areas (unlike the initial assumption that "all three are lazy"): bg_02 covers 56 %, bg_08 covers 62 % -
    above LAZY_FLOOR_AREA (55 %), so they really are lazy cases and raise LazyFloorError. bg_01 covers only ~31 % of the frame - below
    the area threshold even though it is absolutely axis-aligned like the other two, so it is NOT blocked: it is a genuinely narrow strip of floor
    (near the bottom of the frame), not vision returning garbage that wraps the whole frame."""
    bg_01 = {
        "horizon_y": 0.3226744186046512,
        "floor": [[0.0, 0.690406976744186], [1.0, 0.690406976744186], [1.0, 1.0], [0.0, 1.0]],
        "surfaces": [],
    }
    bg_02 = {
        "horizon_y": 0.43868023255813954,
        "floor": [[0.0, 1.0], [1.0, 1.0], [1.0, 0.43968023255813954], [0.0, 0.43968023255813954]],
        "surfaces": [],
    }
    bg_08 = {
        "horizon_y": 0.37690697674418605,
        "floor": [
            [0.0013020833333333333, 0.9992732558139535],
            [0.0013020833333333333, 0.37790697674418605],
            [0.9986979166666666, 0.37790697674418605],
            [0.9986979166666666, 0.9992732558139535],
        ],
        "surfaces": [],
    }
    assert ground.validate_ground(bg_01).fallback is False  # 31 % < 55 %: a genuinely narrow floor, not lazy
    with pytest.raises(ground.LazyFloorError):
        ground.validate_ground(bg_02)
    with pytest.raises(ground.LazyFloorError):
        ground.validate_ground(bg_08)


def test_cache_invalidates_on_prompt_version_change(tmp_path):
    """The cache key is (bg_sha1, prompt_version): if the prompt changes while the background does not, vision must be asked again."""
    good = {"horizon_y": 0.40, "floor": [[0.1, 0.5], [0.9, 0.55], [0.95, 1.0], [0.05, 1.0]], "surfaces": []}
    bg_path = tmp_path / "bg_01.png"
    Image.new("RGB", (100, 100), "white").save(bg_path)
    bg = Background(idx=1, path=bg_path, prompt="p", attempts=1, ladder_step=0)
    calls = []
    llm = FakeLLM(lambda p, s, i: (calls.append(1), good)[1])
    ground.load_or_build(bg, llm, tmp_path, "s", "vertical")
    ground.load_or_build(bg, llm, tmp_path, "s", "vertical")
    assert len(calls) == 1
    cache = tmp_path / "s" / "vertical" / "bg_01.ground.json"
    d = json.loads(cache.read_text(encoding="utf-8"))
    d["prompt_version"] = ground.GROUND_PROMPT_VERSION - 1
    cache.write_text(json.dumps(d), encoding="utf-8")
    ground.load_or_build(bg, llm, tmp_path, "s", "vertical")
    assert len(calls) == 2

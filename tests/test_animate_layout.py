"""layout: feet placed on the background floor, size by perspective and by body, sit/lie surfaces."""

import pytest

from storyforge.animate import layout
from storyforge.animate.ground import Ground, Surface
from storyforge.core.config import load_animate, load_rig
from storyforge.ingest.script_parser import SceneChar

ACFG = load_animate()
RCFG = load_rig()
HUM, QUAD, BIRD = RCFG.bodies["humanoid"], RCFG.bodies["quadruped"], RCFG.bodies["bird"]
OUT = (1080, 1920)


def test_canvas_size_scales_and_stays_even():
    assert layout.canvas_size(OUT, 1.2) == (1296, 2304)
    assert layout.canvas_size((1001, 999), 1.0) == (1000, 998)


def test_near_is_bigger_and_lower_than_far_on_default_ground():
    g = Ground.default()
    x = layout.column_x("center", "vertical", OUT, ACFG)
    y_near, h_near = layout.ground_fn(SceneChar(id="a", depth="near"), "vertical", OUT, ACFG, g, HUM)(x)
    y_far, h_far = layout.ground_fn(SceneChar(id="a", depth="far"), "vertical", OUT, ACFG, g, HUM)(x)
    assert y_near > y_far and h_near > h_far
    lay = ACFG.layout_for("vertical")
    assert OUT[1] * lay.height["far"] <= h_far < h_near <= OUT[1] * lay.height["near"]


def test_height_follows_perspective_of_real_ground():
    cw, ch = layout.canvas_size(OUT, ACFG.canvas_scale)
    g = Ground(0.30, [(0.0, 0.50), (1.0, 0.50), (1.0, 1.0), (0.0, 1.0)], [])
    f = layout.ground_fn(SceneChar(id="a", depth="near"), "vertical", OUT, ACFG, g, HUM)
    y_left, h_left = f(0.2 * cw)
    y_far, h_far = layout.ground_fn(SceneChar(id="a", depth="far"), "vertical", OUT, ACFG, g, HUM)(0.2 * cw)
    assert y_left == pytest.approx(ch * (0.5 + 0.5 * 0.85)) and y_far < y_left and h_far < h_left
    # sloped floor: walking right goes up and gets smaller
    g2 = Ground(0.30, [(0.0, 0.80), (1.0, 0.50), (1.0, 1.0), (0.0, 1.0)], [])
    f2 = layout.ground_fn(SceneChar(id="a", depth="mid"), "vertical", OUT, ACFG, g2, HUM)
    (y0, h0), (y1, h1) = f2(0.1 * cw), f2(0.9 * cw)
    assert y1 < y0 and h1 < h0


def test_height_scales_by_body_height_mult():
    """The height table in animate.yaml is for humans; the wolf/bird are smaller via the body's `height_mult` (rig.yaml) -
    without it, a wolf at depth near would be as tall as a human and twice as long as the frame."""
    g = Ground.default()
    cw, _ = layout.canvas_size(OUT, ACFG.canvas_scale)
    ch = SceneChar(id="a", depth="near")
    for x in (0.2 * cw, 0.8 * cw):
        (y_h, h_h), (y_q, h_q), (y_b, h_b) = (layout.ground_fn(ch, "vertical", OUT, ACFG, g, b)(x) for b in (HUM, QUAD, BIRD))
        assert y_h == y_q == y_b  # same foot placement
        assert h_q == pytest.approx(0.55 * h_h) and h_b == pytest.approx(0.25 * h_h)
    assert QUAD.height_mult == 0.55 and BIRD.height_mult == 0.25 and HUM.height_mult == 1.0
    # the [far, near] clamp also follows the body: a far human at the far edge is still >= height.far x 1.0, a far wolf >= height.far x 0.55
    lay = ACFG.layout_for("vertical")
    _, h_far_q = layout.ground_fn(SceneChar(id="a", depth="far"), "vertical", OUT, ACFG, g, QUAD)(0.5 * cw)
    assert h_far_q >= OUT[1] * lay.height["far"] * 0.55 - 1e-6 and h_far_q < OUT[1] * lay.height["far"]


def test_sitting_lands_on_surface():
    g = Ground(0.4, [(0.0, 0.6), (1.0, 0.6), (1.0, 1.0), (0.0, 1.0)], [Surface("bed", [(0.1, 0.72), (0.6, 0.70)])])
    _, ch = layout.canvas_size(OUT, ACFG.canvas_scale)
    x = layout.column_x("left", "vertical", OUT, ACFG)
    sit_y, _ = layout.ground_fn(SceneChar(id="a", pose="sitting", pos="left"), "vertical", OUT, ACFG, g, HUM)(x)
    assert sit_y == pytest.approx(ch * (0.72 + (0.70 - 0.72) * (0.30 - 0.1) / 0.5), rel=1e-3)
    stand_y, _ = layout.ground_fn(SceneChar(id="a", pose="standing", pos="left"), "vertical", OUT, ACFG, g, HUM)(x)
    assert stand_y != sit_y


def test_removed_helpers_are_gone():
    """place/Placement/sprite_size are leftovers of the static sprites (before the rig) - motion/puppet_render do not use them."""
    assert not hasattr(layout, "place") and not hasattr(layout, "Placement") and not hasattr(layout, "sprite_size")

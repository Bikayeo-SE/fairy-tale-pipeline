"""gems-cutout asset checks on synthetic images - no model, deterministic."""

import numpy as np
import pytest
from PIL import Image, ImageDraw

from storyforge.animate import asset_check, keying
from storyforge.core.config import KeyingCfg, load_style

CFG = load_style().gems("gems-cutout").asset_check
KEY = KeyingCfg(erode_px=0, feather_px=0)
MAGENTA = (255, 0, 255)


def textured(size=(256, 256), seed=1, amp=30):
    rng = np.random.default_rng(seed)
    base = np.full((size[1], size[0], 3), (200, 150, 80), dtype=np.int16)
    noise = rng.integers(-amp, amp + 1, size=(size[1], size[0], 1))
    return Image.fromarray(np.clip(base + noise, 0, 255).astype(np.uint8), "RGB")


def test_local_std_flat_is_zero_and_texture_is_high():
    flat = Image.new("RGB", (256, 256), (200, 150, 80))
    assert asset_check.local_std(flat, 32) == 0
    assert asset_check.local_std(textured(), 32) > CFG.bg_min_local_std


def test_local_std_image_smaller_than_block_falls_back_to_whole_image_std():
    img = textured(size=(16, 16))
    expected = float(np.asarray(img.convert("L"), dtype=np.float32).std())
    assert expected > 0
    assert abs(asset_check.local_std(img, 32) - expected) < 1e-6


def test_pose_quantize_merge_thresholds_come_from_style_yaml():
    assert CFG.pose_quantize_colors == 16
    assert CFG.pose_merge_distance == 40.0


def test_check_background_flat_fails_textured_passes(tmp_path):
    p = tmp_path / "bg.png"
    Image.new("RGB", (256, 256), (200, 150, 80)).save(p)
    assert asset_check.check_background(p, CFG) == [f"flat background: local_std 0.00 < {CFG.bg_min_local_std}"]
    textured().save(p)
    assert asset_check.check_background(p, CFG) == []


def test_boundary_touch_fraction_long_side_high_short_end_low():
    """A vertical strip `a` (10x3 px); `b` pressed against the LONG side (right) -> most of a's ring falls in b; `b` touching
    only one short END (the bottom) -> a small part of the ring falls in b."""
    a = np.zeros((20, 20), dtype=bool)
    a[5:15, 2:5] = True
    b_long_side = np.zeros((20, 20), dtype=bool)
    b_long_side[5:15, 5:8] = True
    b_short_end = np.zeros((20, 20), dtype=bool)
    b_short_end[15:17, 2:5] = True

    frac_side = asset_check.boundary_touch_fraction(a, b_long_side)
    frac_end = asset_check.boundary_touch_fraction(a, b_short_end)

    assert frac_side == pytest.approx(10 / 26)
    assert frac_end == pytest.approx(3 / 26)
    assert frac_side > 3 * frac_end


def test_boundary_touch_fraction_empty_mask_a_is_zero():
    a = np.zeros((10, 10), dtype=bool)
    b = np.ones((10, 10), dtype=bool)
    assert asset_check.boundary_touch_fraction(a, b) == 0.0


def pose_pair(tmp_path, box=(60, 40, 196, 236), color=(120, 80, 40)):
    raw = Image.new("RGB", (256, 256), MAGENTA)
    ImageDraw.Draw(raw).rectangle(box, fill=color, outline=(30, 20, 10), width=3)
    rp, kp = tmp_path / "standing.raw.png", tmp_path / "standing.png"
    raw.save(rp)
    keying.key_color(raw, KEY).save(kp)
    return rp, kp


def _stub_rig(tmp_path, body="humanoid"):
    from storyforge.produce.gems_assets import rig_prompt
    from storyforge.produce.imagegen import GenRequest, png_bytes_to_file
    from storyforge.produce.stubs import STUB_KEYPOINTS, FakeGemsGen

    st = load_style()
    g = st.gems("gems-cutout")
    pal = g.palette("warm-ochre")
    raw = png_bytes_to_file(FakeGemsGen(pal, g.key_color).generate(GenRequest("m", rig_prompt("x", body, g, pal), (), "1:1", "1K")), tmp_path / "rig.raw.png")
    with Image.open(raw) as im:
        keying.key_color(im, g.keying).save(tmp_path / "rig.png")
    return raw, tmp_path / "rig.png", dict(STUB_KEYPOINTS[body]), g.asset_check


@pytest.mark.parametrize("body", ["humanoid", "humanoid_robe", "quadruped", "bird"])
def test_check_rig_stub_passes(tmp_path, body):
    from storyforge.core.config import load_rig

    raw, rgba, kps, a = _stub_rig(tmp_path, body)
    reasons = asset_check.check_rig(raw, rgba, kps, load_rig().bodies[body], a)
    assert reasons == []
    assert not any("fused to torso" in r for r in reasons)  # touch_pairs (D-040 addendum)


def test_check_rig_keypoint_off_alpha_fails(tmp_path):
    from storyforge.core.config import load_rig

    raw, rgba, kps, a = _stub_rig(tmp_path)
    body = load_rig().bodies["humanoid"]
    bad = dict(kps, wrist_l=(0.98, 0.98))  # outside the drawn stroke
    reasons = asset_check.check_rig(raw, rgba, bad, body, a)
    assert any("wrist_l" in r and "outside alpha" in r for r in reasons)


def test_check_rig_arm_pasted_flat_against_torso_fails_with_limb_fused_to_torso(tmp_path):
    """The near forearm is pulled flush against the side of the torso (no longer spread out as in STUB_KEYPOINTS) and the joining area is filled in:
    after `rig.partition`, the forearm_near/torso masks share one long boundary (touch_pairs, D-040 addendum).
    This is NOT a "limb gap" (the fixed background strip; the arm/torso pair was removed from gap_pairs because it measures this invariant wrongly)."""
    from storyforge.core.config import load_rig

    raw, rgba, kps, a = _stub_rig(tmp_path)
    body = load_rig().bodies["humanoid"]
    glued_kps = dict(kps, elbow_l=(0.54, 0.30), wrist_l=(0.54, 0.50))
    with Image.open(rgba) as im:
        im = im.convert("RGBA")
        w, h = im.size
        im.paste((90, 60, 40, 255), (int(0.42 * w), int(0.22 * h), int(0.60 * w), int(0.55 * h)))
        im.save(tmp_path / "glued.png")
    reasons = asset_check.check_rig(raw, tmp_path / "glued.png", glued_kps, body, a)
    assert any("fused to torso" in r and "forearm_near" in r and "torso" in r for r in reasons)
    assert not any("limb gap" in r and "forearm_near" in r for r in reasons)


def test_check_rig_too_small_touching_edge_and_too_many_colors(tmp_path):
    """The old check_pose checks (alpha coverage, edge, colour count) are still in check_rig; the stub keypoints only supply the required keys."""
    from storyforge.core.config import load_rig
    from storyforge.produce.stubs import STUB_KEYPOINTS

    body, kps = load_rig().bodies["humanoid"], dict(STUB_KEYPOINTS["humanoid"])
    rp, kp = pose_pair(tmp_path, box=(120, 120, 140, 140))
    assert any("alpha coverage" in r for r in asset_check.check_rig(rp, kp, kps, body, CFG))
    rp, kp = pose_pair(tmp_path, box=(0, 40, 196, 236))
    assert any("frame edge" in r for r in asset_check.check_rig(rp, kp, kps, body, CFG))
    import colorsys

    raw = Image.new("RGB", (256, 256), MAGENTA)
    d = ImageDraw.Draw(raw)
    for i in range(14):  # 14 colour bands ~26 deg of hue apart (RGB distance > 40) + magenta = 15 > 12 + 1
        r, g, b = (int(v * 255) for v in colorsys.hsv_to_rgb(i / 14, 1.0, 0.9))
        d.rectangle([60 + i * 9, 40, 68 + i * 9, 236], fill=(r, g, b))
    rp2, kp2 = tmp_path / "many.raw.png", tmp_path / "many.png"
    raw.save(rp2)
    keying.key_color(raw, KEY).save(kp2)
    assert any("colours" in r for r in asset_check.check_rig(rp2, kp2, kps, body, CFG))


def mouth_grid(missing=()):
    img = Image.new("RGB", (300, 200), MAGENTA)
    d = ImageDraw.Draw(img)
    for i in range(6):
        if i in missing:
            continue
        cx, cy = 50 + (i % 3) * 100, 50 + (i // 3) * 100
        d.ellipse([cx - 25, cy - 10, cx + 25, cy + 10], fill=(60, 20, 20))
    return img


def test_split_grid_order_and_mouth_check():
    cells = asset_check.split_grid(mouth_grid(), 2, 3)
    assert len(cells) == 6 and all(c.size == (100, 100) for c in cells)
    keyed = [keying.key_color(c, KEY) for c in cells]
    assert asset_check.check_mouth_cells(keyed, CFG) == []
    keyed = [keying.key_color(c, KEY) for c in asset_check.split_grid(mouth_grid(missing=(4,)), 2, 3)]
    assert asset_check.check_mouth_cells(keyed, CFG) == [
        "mouth cell E has no strokes (alpha 0.0% < 2%)"
    ]


def test_check_mouth_cells_wrong_count_raises():
    cells = asset_check.split_grid(mouth_grid(), 2, 3)[:5]
    keyed = [keying.key_color(c, KEY) for c in cells]
    with pytest.raises(ValueError, match="5"):
        asset_check.check_mouth_cells(keyed, CFG)


def test_check_rig_missing_keypoint_is_a_reason_not_keyerror(tmp_path):
    from storyforge.core.config import load_rig

    raw, rgba, kps, a = _stub_rig(tmp_path)
    body = load_rig().bodies["humanoid"]
    kps.pop("wrist_l")
    kps.pop("knee_r")
    reasons = asset_check.check_rig(raw, rgba, kps, body, a)
    assert any("missing keypoint" in r and "knee_r" in r and "wrist_l" in r for r in reasons)


def test_limb_gap_is_measured_at_shins_not_thighs(tmp_path):
    """D-040: a skirt/coat covering the space between the two THIGHS still passes; only fusing at the SHINS is a picture defect."""
    from storyforge.core.config import load_rig

    raw, rgba, kps, a = _stub_rig(tmp_path)
    body = load_rig().bodies["humanoid"]

    def painted(name, box):
        with Image.open(rgba) as im:
            im = im.convert("RGBA")
            w, h = im.size
            im.paste((90, 60, 40, 255), tuple(int(v * (w if i % 2 == 0 else h)) for i, v in enumerate(box)))
            im.save(tmp_path / name)
        return asset_check.check_rig(raw, tmp_path / name, kps, body, a)

    # a skirt fully covering the space between the thighs (y 0.56-0.72) - the shins below are still clearly separate
    assert not any("limb gap" in r for r in painted("robe.png", (0.42, 0.56, 0.58, 0.72)))
    # the two shins fused together (y 0.76-0.92)
    reasons = painted("glued-shins.png", (0.42, 0.76, 0.58, 0.92))
    assert any("limb gap" in r and "shin_near/shin_far" in r for r in reasons)

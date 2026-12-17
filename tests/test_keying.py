"""Keying on a synthetic image: a colour block on a magenta background."""

from PIL import Image, ImageDraw

from storyforge.animate import keying
from storyforge.core.config import KeyingCfg

MAGENTA = (255, 0, 255)


def blob_on_magenta(size=(200, 300), box=(50, 60, 150, 260), color=(120, 80, 40)):
    img = Image.new("RGB", size, MAGENTA)
    ImageDraw.Draw(img).rectangle(box, fill=color, outline=(30, 20, 10), width=3)
    return img


def test_key_color_makes_magenta_transparent_and_keeps_blob():
    rgba = keying.key_color(blob_on_magenta(), KeyingCfg(erode_px=0, feather_px=0))
    assert rgba.mode == "RGBA" and rgba.size == (200, 300)
    a = rgba.getchannel("A")
    assert a.getpixel((5, 5)) == 0                # magenta background -> transparent
    assert a.getpixel((100, 160)) == 255          # block body -> opaque
    assert rgba.getpixel((100, 160))[:3] == (120, 80, 40)


def test_key_color_tolerates_near_magenta_but_not_indigo_character():
    img = Image.new("RGB", (40, 40), (240, 20, 235))   # slightly off magenta (JPEG compression)
    ImageDraw.Draw(img).rectangle([10, 10, 30, 30], fill=(80, 40, 160))  # indigo (hue 260 deg) = the character, outside the +-25 deg band
    a = keying.key_color(img, KeyingCfg(erode_px=0, feather_px=0)).getchannel("A")
    assert a.getpixel((2, 2)) == 0
    assert a.getpixel((20, 20)) == 255


def test_erode_and_feather_shrink_then_soften_edge():
    hard = keying.key_color(blob_on_magenta(), KeyingCfg(erode_px=0, feather_px=0)).getchannel("A")
    soft = keying.key_color(blob_on_magenta(), KeyingCfg(erode_px=1, feather_px=1)).getchannel("A")
    # the left edge of the block is at x=50: eroding 1 px fades column x=50; feather gives intermediate values
    assert hard.getpixel((50, 160)) == 255
    assert 0 < soft.getpixel((51, 160)) < 255
    assert soft.getpixel((100, 160)) == 255


def test_alpha_stats_coverage_bbox_and_edge():
    rgba = keying.key_color(blob_on_magenta(), KeyingCfg(erode_px=0, feather_px=0))
    st = keying.alpha_stats(rgba, edge_margin_px=4)
    assert abs(st.coverage - (101 * 201) / (200 * 300)) < 0.01
    assert st.bbox == (50, 60, 151, 261)
    assert st.touches_edge is False
    edge = keying.key_color(blob_on_magenta(box=(0, 60, 150, 260)), KeyingCfg(erode_px=0, feather_px=0))
    assert keying.alpha_stats(edge, edge_margin_px=4).touches_edge is True
    empty = keying.key_color(Image.new("RGB", (20, 20), MAGENTA), KeyingCfg())
    st0 = keying.alpha_stats(empty, 2)
    assert st0.coverage == 0 and st0.bbox is None and st0.touches_edge is False


def test_hflip_anchor():
    assert keying.hflip_anchor(0.3) == 0.7

"""Camera presets -> ffmpeg expressions. Syntax is checked by comparing shapes and, once, by real ffmpeg in e2e.
Character motion no longer lives here (motion.py / puppet_render.py)."""

import pytest

from storyforge.animate import presets
from storyforge.core import vocab
from storyforge.core.config import load_animate

C = load_animate().camera
OUT, CAN = (1080, 1920), (1296, 2304)


def _balanced(expr: str) -> bool:
    return expr.count("(") == expr.count(")") and "'" not in expr


@pytest.mark.parametrize("camera", vocab.CAMERAS)
def test_camera_quad_keys_and_balance(camera):
    q = presets.camera_quad(camera, 150, OUT, CAN, C)
    assert set(q) == {"x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"}
    assert all(_balanced(v) for v in q.values())
    assert ("on" in q["x0"]) == (camera != "hold")
    off = presets.camera_pan_offset_t(camera, 6.0, OUT, CAN, C)
    assert _balanced(off)
    if camera.startswith("pan"):
        assert "t/6.000" in off
    else:
        assert off == "0"


def test_hold_is_centered_window():
    q = presets.camera_quad("hold", 150, OUT, CAN, C)
    assert q["x0"] == "108.000" and q["y0"] == "192.000" and q["x1"] == "1188.000" and q["y3"] == "2112.000"


def test_defaults():
    assert [presets.default_camera(k) for k in range(3)] == ["push_in", "pull_out", "push_in"]
    with pytest.raises(ValueError, match="camera"):
        presets.camera_quad("orbit", 150, OUT, CAN, C)
    for gone in ("char_xy", "char_rotate", "default_motion", "windows_expr"):
        assert not hasattr(presets, gone)

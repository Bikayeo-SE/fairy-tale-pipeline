"""Stage geometry: a 3D camera derived from `horizon_y`, projecting forwards/backwards between image px and metres on the floor.

Convention: the floor is the plane z = 0; the camera is at (0, 0, height_m) looking along +y, pitched down by
`pitch_rad` (positive = pitched down). The image origin is top-left, y grows downwards.

Why there is no camera-pose problem to solve: the horizon in the image is where the view ray is PARALLEL to
the floor, so `horizon_y` fixes the pitch angle once the focal length is known. The camera height comes from
config. The floor quad from `ground.py` then only needs projecting back onto the plane to get the walkable area.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from storyforge.animate.ground import Ground
from storyforge.core.config import StageConfig

# A ray nearly parallel to the floor meets it at infinity. Clamp here instead of overflowing:
# 200 m is already farther than any fairy-tale setting, and it keeps the walkable polygon finite.
MAX_DISTANCE_M = 200.0
_EPS = 1e-9


@dataclass(frozen=True)
class StageCamera:
    focal_px: float
    cx: float  # optical centre, px
    cy: float
    pitch_rad: float  # positive = pitched down
    height_m: float
    output: tuple[int, int]


def solve_camera(ground: Ground, output: tuple[int, int], cfg: StageConfig) -> StageCamera:
    """Camera determined by focal length (config), height (config) and horizon (ground)."""
    w, h = output
    focal_px = cfg.focal_mm / cfg.sensor_mm * w
    cx, cy = w / 2.0, h / 2.0
    y_horizon = ground.horizon_y * h
    # A horizon BELOW the image centre means the camera is tilted up; ABOVE means pitched down.
    pitch = math.atan2(cy - y_horizon, focal_px)
    return StageCamera(focal_px, cx, cy, pitch, cfg.camera_height_m, (w, h))


# Search bounds for the camera height (metres). Below 0.3 m the camera is on the floor; above 20 m it looks
# from a rooftop - both signal an absurd floor region measured by vision, not a scene worth building.
CAMERA_HEIGHT_MIN_M, CAMERA_HEIGHT_MAX_M = 0.3, 20.0


def camera_height_for_foot(cam: StageCamera, depth_m: float, y_target_px: float) -> tuple[float, bool]:
    """`(camera height, whether it was clamped to a bound)` such that the floor point at depth `depth_m` (mid-frame)
    projects exactly onto image row `y_target_px` - D-066.

    WHY. The 3D camera only matches the painting's HORIZON (`solve_camera` derives pitch from `horizon_y`),
    while the character stands at a fixed depth (`depth_m`), so the feet can land on the FAR EDGE of the floor
    region the artist painted - which in the picture is 15 m from the viewer - at the size of an object at
    3 m: it looks like it is floating. Seen for real on the first Gemini background (tier C, scene 1): feet at
    y 0.515, floor edge 0.53, the girl as big as the house.

    Pitch depends only on focal length and horizon, not on height; character size depends only on depth
    (D-048: "camera_height_m only shifts the character up/down in the frame"). So choosing the HEIGHT puts the
    feet inside the floor region WITHOUT changing the character's size and WITHOUT shifting the horizon. The
    projection of a floor point increases monotonically with height (a higher camera -> a fixed floor point
    appears lower in the frame) -> bisect.
    """
    def y_at(h: float) -> float:
        return project(StageCamera(cam.focal_px, cam.cx, cam.cy, cam.pitch_rad, h, cam.output), 0.0, depth_m)[1]

    lo, hi = CAMERA_HEIGHT_MIN_M, CAMERA_HEIGHT_MAX_M
    if y_target_px <= y_at(lo):
        return lo, True
    if y_target_px >= y_at(hi):
        return hi, True
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if y_at(mid) < y_target_px:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0, False


def _ray(cam: StageCamera, x_px: float, y_px: float) -> tuple[float, float, float]:
    """View ray through a pixel, in world coordinates (not normalised).

    Local camera frame: right = world +x (unchanged since the rotation axis is the x axis), image-down and
    look direction rotate about the x axis by `pitch_rad`. At pitch = 0: look direction = (0, 1, 0), image-down =
    (0, 0, -1) - matching the convention "as image y grows downwards the ray tilts down (negative z)" for a
    level camera. Rotating those two axes about x by the pitch angle (positive = pitched down) and then
    combining by (dx, dy, 1) gives the formula below; checked algebraically that this is exactly the inverse of `project_point`.
    """
    dx = (x_px - cam.cx) / cam.focal_px
    dy = (y_px - cam.cy) / cam.focal_px
    c, s = math.cos(cam.pitch_rad), math.sin(cam.pitch_rad)
    return (dx, c - dy * s, -dy * c - s)


def unproject(cam: StageCamera, x_px: float, y_px: float) -> tuple[float, float] | None:
    """Image px -> (X, Y) metres on the floor. None if the ray does not go down (at or above the horizon)."""
    rx, ry, rz = _ray(cam, x_px, y_px)
    if rz >= -_EPS:
        return None
    t = cam.height_m / -rz
    return (rx * t, ry * t)


def project_point(cam: StageCamera, X: float, Y: float, Z: float) -> tuple[float, float]:
    """(X, Y, Z) metres -> image px. Z is the height above the floor."""
    # Move into the camera frame: shift down by the camera height, then rotate back by the pitch angle.
    wy, wz = Y, Z - cam.height_m
    c, s = math.cos(cam.pitch_rad), math.sin(cam.pitch_rad)
    fwd = wy * c - wz * s        # component along the look axis
    down = -(wy * s + wz * c)    # component pointing down in the image
    if abs(fwd) < _EPS:
        fwd = math.copysign(_EPS, fwd or 1.0)
    return (cam.cx + X / fwd * cam.focal_px, cam.cy + down / fwd * cam.focal_px)


def project(cam: StageCamera, X: float, Y: float) -> tuple[float, float]:
    """Floor point (Z = 0) -> image px."""
    return project_point(cam, X, Y, 0.0)


def walkable_polygon(cam: StageCamera, ground: Ground) -> list[tuple[float, float]]:
    """Floor quad (0-1 on the image) -> polygon in metres on the floor plane.

    A vertex at or above the horizon cannot be projected back: clamp it to `MAX_DISTANCE_M` along that
    vertex's own horizontal direction rather than dropping it - dropping a vertex would change the polygon's
    edge count and every user would have to handle two shapes.
    """
    w, h = cam.output
    out: list[tuple[float, float]] = []
    for nx, ny in ground.floor:
        pt = unproject(cam, nx * w, ny * h)
        if pt is None:
            dx = (nx * w - cam.cx) / cam.focal_px
            out.append((dx * MAX_DISTANCE_M, MAX_DISTANCE_M))
        else:
            X, Y = pt
            if Y > MAX_DISTANCE_M:
                X, Y = X * MAX_DISTANCE_M / Y, MAX_DISTANCE_M
            out.append((X, Y))
    return out


def camera_pose(cam: StageCamera) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """(location, rotation_euler XYZ in radians) to place the camera in Blender.

    A Blender camera looks along its own -z by default; rotating about x by pi/2 makes that look direction
    coincide with world +y (level, pitch = 0) - this is Blender's standard convention for a level camera.
    Pitching down by `pitch_rad` more reduces that angle by exactly that amount (checked algebraically: it matches the
    look direction (0, cos p, -sin p) used in `_ray`/`project_point`).
    """
    return ((0.0, 0.0, cam.height_m), (math.pi / 2 - cam.pitch_rad, 0.0, 0.0))

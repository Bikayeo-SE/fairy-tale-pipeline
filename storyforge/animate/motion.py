"""Build the motion frames for one character in one scene (spec 2026-09-22-rig-cutout section 3.3).

The layers ADD angles in this order: (1) base pose + a tween when `actions` change the pose; (2) movement - the
path x(t) from walk_*/fly_*, with a cosine acceleration/deceleration ramp of `move_ramp_s` at BOTH ends of EACH
segment (`segment_time` computes the segment duration, `ramp_profile` gives the distance covered as a fraction
of time - no jump straight to peak speed in one frame); the cycle phase advances with DISTANCE (walking) or
time (flying), so when a ramp slows down the stride shortens with it, and the amplitude fade in/out also follows
`move_ramp_s`; (3) breathing - torso scale_y and the head, phase-shifted by crc32(char); (4) talk/listen - hand
gestures chosen by crc32(char, line_idx), a head nod at the start of a line, a lean toward the frame centre, the
head turning when someone else speaks; (4b) idle - a standing character still looks alive: weight shifting,
gentle arm swing, head turns, three long cycles phase-shifted by crc32(char), off while walking (env), reduced
while talking (talk_damp); (5) the old shake/hop/lean effects. A bird gradually blends into the flying pose
(fly_w, tween_s) when it flies. The character root is placed from `ground_at(x)` EVERY FRAME (walking a diagonal
path goes up and shrinks), then the SUPPORT FOOT IS LOCKED: run FK (`rig.fk_matrices`, a pure function on
`PuppetGeom.parents/pivots/tips`) to find the lowest limb tip (`body.foot_bones`) and shift the root by exactly
the deviation RELATIVE TO the base pose - `feet_dy_rig` is a constant measured in the drawn pose, so a thigh
rotating with the stride cycle (or a chest expanding while breathing) would lift/lower the foot unless
compensated; the body bob while walking comes out of this by itself, so the `root_bob_frac` constant is gone.
The script's `x` is the CENTRE of the drawn stroke (PuppetGeom converts it to the pivot); the rest centre and
the target columns are clamped to the canvas (EDGE_MARGIN_PX) so the stroke does not spill past the edge. All
times are local seconds within the scene video. Deterministic: crc32, no hash().
Angles are canonical (the rig faces right) - `rig.fk`/`rig.fk_matrices` invert the sign when the puppet is flipped.
"""

from __future__ import annotations

import logging
import math
import zlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import pairwise

from storyforge.animate import rig as rig_mod
from storyforge.core import vocab
from storyforge.core.config import (
    AnimateConfig,
    BodyCfg,
    PoseCfg,
    RigConfig,
    StyleConfig,
)

log = logging.getLogger(__name__)

NOD_S = 0.3
LISTEN_EASE_S = 0.3
MAX_MOVE_FRAC = 0.6  # walk_in may not take more than 60 % of the scene: if the entrance is too slow, speed it up
END_MARGIN_S = 0.6  # "end" = vlen − tween_s − END_MARGIN_S


@dataclass(frozen=True)
class TalkWindow:
    start: float
    end: float
    line_idx: int


@dataclass(frozen=True)
class ActionAt:
    at: float
    do: str


@dataclass
class CharSpec:
    char: str
    body: str
    pose: str
    motion: str | None
    actions: list[ActionAt]
    pos: str
    x_rest: float  # canvas px, character centre at rest
    columns: dict[str, float]  # pos -> canvas px (target of walk_to_*)
    facing_left: bool
    talk: list[TalkWindow]
    others_talk: list[tuple[float, float]]
    visemes: list[tuple[float, float, str]]
    vlen: float


@dataclass
class Frame:
    t: float
    angles: dict[str, float]
    x: float  # canvas px of the root pivot
    y: float
    scale: float  # canvas px / rig px
    torso_sy: float
    viseme: str | None
    contact_y: float = 0.0  # canvas y px of the GROUND at the stroke-CENTRE column of this frame (!= `Frame.x` = pivot;
    # ground_at looks it up by stroke centre, WITHOUT adding the dy of the hop/shake effects) - puppet_render puts the shadow here;
    # when the character jumps the shadow stays on the ground and does not bounce with it


@dataclass
class _Segment:
    t0: float
    t1: float
    x0: float
    x1: float
    ramp: float = 0.0  # seconds, the cosine ramp at EACH end of the segment


@dataclass(frozen=True)
class PuppetGeom:
    """Puppet geometry (rig px) that plan_char needs: stroke height, stroke bottom - root pivot, how far the stroke extends left/right of the pivot,
    and the bone tree (parents/pivots/tips) so FK can lock the support foot without carrying a whole `Puppet` with PIL images.
    The script/column `x` is the stroke CENTRE (ext_left + ext_right)/2, not the pivot - the wolf's pivot is at the shoulder, so its body is offset by 2/3."""

    height_rig: float
    feet_dy_rig: float
    ext_left_rig: float  # pivot_x - left edge of the alpha bbox (in the flipped puppet orientation)
    ext_right_rig: float  # right edge of the alpha bbox - pivot_x
    root: str
    flipped: bool
    parents: dict[str, str | None]
    pivots: dict[str, tuple[float, float]]
    tips: dict[str, tuple[float, float]]
    no_scale_bones: frozenset[str] = frozenset()  # see Puppet.no_scale_bones (A1) - torso_sy does not propagate here

    @staticmethod
    def from_puppet(p: rig_mod.Puppet) -> PuppetGeom:
        return PuppetGeom(
            p.height_rig, p.feet_dy_rig, p.ext_left_rig, p.ext_right_rig, p.root, p.flipped,
            {n: part.parent for n, part in p.parts.items()}, {n: part.pivot for n, part in p.parts.items()}, dict(p.tips),
            p.no_scale_bones,
        )


EDGE_MARGIN_PX = 16  # the stroke (in the standard pose) at rest / at the target column stays at least this far from the camera window edge - leaning poses and tail wags intrude a few more px


def cosine(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return 0.5 - 0.5 * math.cos(math.pi * u)


def eval_keys(keys: list[tuple[float, float]], phase: float) -> float:
    """Periodic keyframes [phase, degrees] over 0-1, cosine-interpolated between two adjacent keys."""
    p = phase % 1.0
    for (p0, v0), (p1, v1) in pairwise(keys):
        if p0 <= p <= p1:
            return v0 if p1 == p0 else v0 + (v1 - v0) * cosine((p - p0) / (p1 - p0))
    return keys[-1][1]


def ramp_profile(u: float, r: float) -> float:
    """Fraction of the distance covered (0-1) at time fraction u in [0, 1] of a segment with a cosine ramp of
    length r (as a fraction of time) at both ends. r = 0 -> linear. Normalised speed: rising over [0, r], equal to 1
    over [r, 1-r], falling over [1-r, 1]; its integral is 1 - r, so divide by 1 - r."""
    u = min(1.0, max(0.0, u))
    if r <= 0:
        return u
    r = min(r, 0.5)

    def area(x: float) -> float:  # integral of the normalised speed from 0 to x, x <= r
        return 0.5 * x - 0.5 * (r / math.pi) * math.sin(math.pi * x / r)

    if u <= r:
        a = area(u)
    elif u <= 1 - r:
        a = area(r) + (u - r)
    else:
        a = (1 - r) - area(1 - u)
    return a / (1 - r)


def segment_time(d: float, v: float, ramp_s: float) -> tuple[float, float]:
    """(segment duration, ramp duration) to cover distance `d` at peak speed `v` with a cosine ramp at both ends.
    Distance = v x (T - ramp_s), so T = d/v + ramp_s; a ramp may not be longer than half the segment, and a short
    segment never reaches peak speed."""
    if d <= 0 or v <= 0:
        return 0.0, 0.0
    flat = d / v
    return (flat + ramp_s, ramp_s) if flat >= ramp_s else (2 * flat, flat)


def gesture_index(char: str, line_idx: int, n: int) -> int:
    return zlib.crc32(f"{char}:{line_idx}".encode()) % n


def _breath_phase(char: str) -> float:
    return (zlib.crc32(char.encode()) % 1000) / 1000.0


def resolve_at(at: float | str, line_starts: dict[int, float], vlen: float, tween_s: float) -> float:
    if isinstance(at, str):
        if at == "end":
            t = vlen - tween_s - END_MARGIN_S
        else:
            n = int(at.split(":", 1)[1])
            if n not in line_starts:
                raise ValueError(f"actions.at {at!r}: the scene only has lines {sorted(line_starts)}")
            t = line_starts[n]
    else:
        t = float(at)
    if t < 0 or t > vlen:
        raise ValueError(f"actions.at {at!r} exceeds the scene length {vlen:.2f}s")
    return t


# ---------------------------------------------------------------- path


def _off_x(side: str, cfg: RigConfig, height: float, canvas_w: float, view_w: float, half_w: float, pan_margin: float = 0.0) -> float:
    """Stroke centre when OUT OF VIEW: the whole stroke (+- half_w) lies beyond the camera window edge by a further
    off_canvas_frac x height. The reference is the camera window (view_w wide, centred on the canvas), NOT the
    canvas: the canvas is wider than the frame only so the camera can pan/zoom, and measuring from the canvas
    would make the character walk across half of the canvas margin before appearing - measured 2026-09-23 in
    horizontal: 612/1240 px of the walk was invisible.

    `pan_margin` (canvas px, 0 when the camera is `hold`): the camera window also PANS around the `view_w`
    position (at zoom_min) - the reference here must be the WIDEST window of the whole scene, not the static one.
    The final branch review built a failing case: `pan_left` + `walk_out_left`, at t = vlen the window edge has
    panned all the way left while the old reference still treated it as standing still -> the stroke showed by
    ~26-84 px depending on format. `pan_margin` = the canvas pan amplitude (`presets.pan_amplitude_px`) x the
    character layer's parallax factor / 2 (the algebra is in `render_scene`/docs/DECISIONS.md section D-042
    review 2) - the `near` layer shifts faster than the window so it needs a larger margin than the `far` layer.
    Applies ONLY to this function (the walk_in/walk_out points), NOT to `_fit_x` (clamping the resting position) -
    that bug predates this branch and is out of scope here."""
    off = cfg.off_canvas_frac * height + half_w + pan_margin
    return (canvas_w - view_w) / 2 - off if side == "left" else (canvas_w + view_w) / 2 + off


def initial_motion(motion: str | None, body: str, pose: str, pos: str) -> str | None:
    """The scene's initial motion resolved to walk_*/fly_*; `pose: walking` with no motion = walks in from the edge opposite `pos`."""
    if motion:
        return vocab.resolve_motion(motion, body)
    if pose == "walking":
        return "walk_in_right" if pos == "left" else "walk_in_left"
    return None


def facing_left_for(ch, motion_resolved: str | None, x_rest: float, columns: dict[str, float]) -> bool:
    """Facing: an explicit `facing` wins; otherwise follow the direction of the scene's initial motion (entering from the right edge /
    leaving by the left edge -> faces left; walk_to_<p> -> towards the target column); no movement -> faces the frame centre.
    Later movement actions do NOT change the facing: flipping the puppet mid-scene would pop."""
    if ch.facing:
        return ch.facing == "left"
    if motion_resolved and "_" in motion_resolved:
        kind = motion_resolved.split("_", 1)[1]
        if kind in ("in_right", "out_left"):
            return True
        if kind in ("in_left", "out_right"):
            return False
        if kind.startswith("to_"):
            return columns[kind[3:]] < x_rest
    return ch.pos == "right"


def _path(
    spec: CharSpec, body: BodyCfg, cfg: RigConfig, height: float, canvas_w: float, view_w: float, half_w: float,
    pan_margin: float = 0.0,
) -> tuple[list[_Segment], float]:
    """The linear walking segments (constant velocity) and the initial x. See the `_off_x` docstring for `pan_margin`."""
    cyc = body.cycles[body.locomotion]
    v = cyc.stride_frac * height / cyc.cycle_s
    segs: list[_Segment] = []
    x_start = spec.x_rest
    moves: list[tuple[float, str]] = []  # (start t, motion)
    motion = initial_motion(spec.motion, spec.body, spec.pose, spec.pos)
    if motion in vocab.WALK_MOTIONS or motion in vocab.FLY_MOTIONS:
        kind = motion.split("_", 1)[1]  # in_left, out_right, to_center
        if kind.startswith("in_"):
            side = kind[3:]
            x_start = _off_x(side, cfg, height, canvas_w, view_w, half_w, pan_margin)
            d = abs(spec.x_rest - x_start)
            dur, ramp = segment_time(d, v, cfg.move_ramp_s)
            if dur > MAX_MOVE_FRAC * spec.vlen:  # entrance too slow -> speed up, the ramp shrinks with it
                dur = MAX_MOVE_FRAC * spec.vlen
                ramp = min(ramp, dur / 2)
            segs.append(_Segment(0.0, dur, x_start, spec.x_rest, ramp))
        elif kind.startswith("out_"):
            moves.append((-1.0, motion))
        else:
            moves.append((0.0, motion))
    for a in spec.actions:
        if a.do in vocab.MOTIONS:
            m = vocab.resolve_motion(a.do, spec.body)
            if m in vocab.WALK_MOTIONS or m in vocab.FLY_MOTIONS:
                moves.append((a.at, m))
    x_cur = spec.x_rest
    t_cur = segs[-1].t1 if segs else 0.0
    for t_at, m in sorted(moves, key=lambda p: (p[0] < 0, p[0])):
        kind = m.split("_", 1)[1]
        if kind.startswith("out_"):
            target = _off_x(kind[4:], cfg, height, canvas_w, view_w, half_w, pan_margin)
        elif kind.startswith("in_"):
            continue  # walk_in inside actions is meaningless (already entered from the start)
        else:
            target = spec.columns[kind[3:]]
        d = abs(target - x_cur)
        dur, ramp = segment_time(d, v, cfg.move_ramp_s)
        if t_at < 0:  # walk_out without a time mark: ends exactly at the end of the scene
            t0 = max(t_cur, spec.vlen - dur)
        else:
            t0 = max(t_cur, t_at)
        t1 = min(spec.vlen, t0 + dur)
        if t1 - t0 < 0.05 and d > 1:
            raise ValueError(f"{spec.char}: {m} at {t0:.2f}s has no time left in the {spec.vlen:.2f}s scene")
        segs.append(_Segment(t0, t1, x_cur, target, min(ramp, (t1 - t0) / 2)))
        x_cur, t_cur = target, t1
    return segs, x_start


def _x_at(segs: list[_Segment], x_start: float, t: float) -> tuple[float, bool]:
    x = x_start
    for s in segs:
        if t < s.t0:
            return x, False
        if t <= s.t1:
            dur = s.t1 - s.t0
            u = 0.0 if dur <= 0 else (t - s.t0) / dur
            return s.x0 + (s.x1 - s.x0) * ramp_profile(u, 0.0 if dur <= 0 else s.ramp / dur), True
        x = s.x1
    return x, False


# ---------------------------------------------------------------- base pose


def _pose_track(spec: CharSpec) -> list[tuple[float, str]]:
    track = [(0.0, spec.pose)] + [(a.at, a.do) for a in spec.actions if a.do in vocab.POSES]
    return sorted(track, key=lambda p: p[0])


def _base_pose(track: list[tuple[float, str]], body: BodyCfg, t: float, tween_s: float) -> tuple[dict[str, float], float]:
    """(angles, root_dy) at t: a cosine tween from the previous pose to the current pose."""
    cur_i = max(i for i, (ts, _) in enumerate(track) if ts <= t)
    t_sw, name = track[cur_i]
    cur = body.poses[name]
    if cur_i == 0:
        return dict(cur.angles), cur.root_dy
    prev = body.poses[track[cur_i - 1][1]]
    u = cosine((t - t_sw) / tween_s)
    bones = set(prev.angles) | set(cur.angles)
    angles = {b: prev.angles.get(b, 0.0) + (cur.angles.get(b, 0.0) - prev.angles.get(b, 0.0)) * u for b in bones}
    return angles, prev.root_dy + (cur.root_dy - prev.root_dy) * u


def _blend_pose(angles: dict[str, float], root_dy: float, pose: PoseCfg, w: float) -> tuple[dict[str, float], float]:
    """Linearly blend the current (angles, root_dy) with pose `pose` by weight w in [0, 1] - the bird taking off/landing."""
    bones = set(angles) | set(pose.angles)
    out = {b: angles.get(b, 0.0) + (pose.angles.get(b, 0.0) - angles.get(b, 0.0)) * w for b in bones}
    return out, root_dy + (pose.root_dy - root_dy) * w


# ---------------------------------------------------------------- frame planning


def _fit_x(x: float, half_w: float, canvas_w: float, view_w: float) -> float:
    """Clamp the stroke centre so the whole stroke (+- half_w) lies inside the camera window at rest (view_w wide, centred on the canvas) with a margin;
    a window narrower than the stroke -> centre it."""
    lo = (canvas_w - view_w) / 2 + EDGE_MARGIN_PX + half_w
    hi = (canvas_w + view_w) / 2 - EDGE_MARGIN_PX - half_w
    return canvas_w / 2 if lo > hi else min(max(x, lo), hi)


def _lowest_tip_y(geom: PuppetGeom, angles: dict[str, float], torso_sy: float, feet: list[str]) -> float:
    """y (rig px) of the lowest limb tip after FK. `max` because y points DOWN in the image."""
    m = rig_mod.fk_matrices(geom.parents, geom.pivots, angles, geom.flipped, geom.root, torso_sy, geom.no_scale_bones)
    return max(rig_mod.apply(m[b], *geom.tips[b])[1] for b in feet)


def plan_char(
    spec: CharSpec, body: BodyCfg, cfg: RigConfig, geom: PuppetGeom,
    ground_at: Callable[[float], tuple[float, float]], canvas_w: float, view_w: float | None = None,
    pan_margin_px: float = 0.0,
) -> list[Frame]:
    """`view_w` = the width of the camera window at zoom_min (frame / zoom_min), centred on the canvas; None = the whole canvas. The rest centre and the
    target columns are clamped to it so a standing character is not cut off by the frame edge (the canvas is wider than the frame only for camera pan/zoom).
    `pan_margin_px` (0 = the camera does not pan): pan amplitude x the character layer's parallax factor / 2 - pushes the
    walk_in/walk_out points out beyond the WIDEST window this scene's camera still sweeps to (see `_off_x`); the pipeline
    (`puppet_render.render_scene`) computes it as `presets.pan_amplitude_px(...) * acfg.parallax[ch.depth] / 2`.
    Applies ONLY to the walk_in/walk_out points (`_path`/`_off_x`), NOT to the rest centre/target columns (`_fit_x`)."""
    height_rig, feet_dy_rig = geom.height_rig, geom.feet_dy_rig
    view_w = canvas_w if view_w is None else min(view_w, canvas_w)
    # the script x = the stroke centre; pivot = centre - offset (scaled per frame). The rest centre and the target columns are clamped by half the stroke
    # width at the scale of the resting spot (a near wolf is ~1.5 x its height long: the "right" column at 70 % of the canvas would spill past the edge unclamped).
    # half_w is computed at h0 = the height at the UNCLAMPED x: on a sloped floor the clamped spot is a few % taller/shorter, and the 16 px margin absorbs the difference
    _, h0 = ground_at(spec.x_rest)
    half_w = (geom.ext_left_rig + geom.ext_right_rig) / 2 * h0 / height_rig
    centre_dx_rig = (geom.ext_right_rig - geom.ext_left_rig) / 2
    x_rest = _fit_x(spec.x_rest, half_w, canvas_w, view_w)
    columns = {p: _fit_x(x, half_w, canvas_w, view_w) for p, x in spec.columns.items()}
    if x_rest != spec.x_rest:
        log.info("%s: rest centre %.0f -> %.0f px (clamped to the camera window %.0f px, margin %d)", spec.char, spec.x_rest, x_rest, view_w, EDGE_MARGIN_PX)
    for p, x in spec.columns.items():
        if columns[p] != x:
            log.info("%s: column %s %.0f -> %.0f px (clamped to the camera window %.0f px, margin %d)", spec.char, p, x, columns[p], view_w, EDGE_MARGIN_PX)
    if x_rest != spec.x_rest or columns != spec.columns:
        spec = replace(spec, x_rest=x_rest, columns=columns)
    _, h_rest = ground_at(spec.x_rest)
    segs, x_start = _path(spec, body, cfg, h_rest, canvas_w, view_w, half_w, pan_margin_px)
    cyc = body.cycles[body.locomotion]
    stride_px = cyc.stride_frac * h_rest
    is_bird = spec.body == "bird"
    track = _pose_track(spec)
    lay = body.layers
    motion = vocab.resolve_motion(spec.motion, spec.body) if spec.motion else None
    n = math.ceil(spec.vlen * cfg.fps)
    dt = 1.0 / cfg.fps
    frames: list[Frame] = []
    phase = 0.0
    env = 0.0
    fly_w = 0.0  # bird: weight of the flying pose, ramping up/down over tween_s (no jump on take-off/landing)
    x_prev = x_start
    bphase = _breath_phase(spec.char)
    for i in range(n):
        t = i * dt
        x, moving = _x_at(segs, x_start, t)
        # (2) cycle: phase follows distance (walking) or time (flying); the amplitude fades in/out
        if is_bird and moving:
            phase += dt / cyc.cycle_s
        else:
            phase += abs(x - x_prev) / stride_px
        x_prev = x
        target = 1.0 if moving else 0.0
        step = dt / cfg.move_ramp_s
        env = min(target, env + step) if env < target else max(target, env - step)
        # (1) base pose (+ tween); a flying bird blends gradually into the flying pose
        angles, root_dy = _base_pose(track, body, t, cfg.tween_s)
        if is_bird:
            fstep = dt / cfg.tween_s
            fly_w = min(target, fly_w + fstep) if fly_w < target else max(target, fly_w - fstep)
            if fly_w > 0:
                angles, root_dy = _blend_pose(angles, root_dy, body.poses["flying"], fly_w)
        base_angles = dict(angles)  # reference for the foot lock: only cancels what the cycle/idle/talk just lifted
        if env > 0:
            for bone, keys in cyc.keys.items():
                angles[bone] = angles.get(bone, 0.0) + eval_keys(keys, phase) * env
        # (3) breathing
        br = lay.breath
        s = math.sin(2 * math.pi * (t / br.period_s + bphase))
        torso_sy = 1.0 + br.scale_y * s
        angles[body.head_bone] = angles.get(body.head_bone, 0.0) + br.head_deg * s
        # (4) talk / listen
        talking = False
        # talk_env: a cosine ramp rising INSIDE each talk window from both edges (exactly 0 at the
        # edge, reaching 1 in the middle of the window), used to reduce idle SMOOTHLY instead of with an instant
        # step - see the note at (4b) below. A window shorter than
        # 2 x LISTEN_EASE_S has its ramp shrunk to half the window (the same shrinking as the ramp of _path/_Segment),
        # otherwise the rising/falling ramps would overlap and it would exceed 1.
        talk_env = 0.0
        for w in spec.talk:
            ease = min(LISTEN_EASE_S, (w.end - w.start) / 2) if w.end > w.start else 0.0
            if ease > 0:
                talk_env = max(talk_env, cosine((t - w.start) / ease) * cosine((w.end - t) / ease))
            if w.start <= t < w.end:
                talking = True
                g = lay.talk.gestures[gesture_index(spec.char, w.line_idx, len(lay.talk.gestures))]
                e = cosine((t - w.start) / g.rise_s) * cosine((w.end - t) / g.rise_s)
                for bone, deg in g.angles.items():
                    angles[bone] = angles.get(bone, 0.0) + deg * e
                angles[body.lean_bone] = angles.get(body.lean_bone, 0.0) + lay.talk.torso_lean_deg * e
                if t - w.start < NOD_S:
                    angles[body.head_bone] -= lay.talk.head_nod_deg * math.sin(math.pi * (t - w.start) / NOD_S)
        if not talking:
            for s0, e0 in spec.others_talk:
                if s0 <= t < e0:
                    angles[body.head_bone] += lay.listen.head_deg * cosine((t - s0) / LISTEN_EASE_S) * cosine((e0 - t) / LISTEN_EASE_S)
        # (4b) idle - a standing character still looks alive. Off while walking (the step cycle takes care of it), reduced while talking - but
        # reduced by talk_env (a cosine ramp at the edge of the talk window), NOT an instant step: the step was measured
        # as the torso jerking 1.25 deg and the root y jerking 0.76 px right at the edge, ~10x the largest jump during
        # silence - against the cosine-ramp convention that move_ramp_s/rise_s/LISTEN_EASE_S/tween_s already use in
        # this very file. talk_env == 1.0 in the middle of the window (w_idle exactly equal to talk_damp), == 0.0 far
        # outside the window (w_idle as when not talking).
        # Three cycles phase-shifted by crc32(char) + a separate constant per channel: two characters in the same frame must
        # not bob in sync, and the three channels of one character must not peak together (offsets 0 /
        # 0.37 / 0.71 - if they were equal the three channels would start in the same phase at t=0, see the guard test in test_motion.py).
        idl = lay.idle
        w_idle = (1.0 - env) * (1.0 - (1.0 - idl.talk_damp) * talk_env)
        if w_idle > 1e-3:
            tau = 2 * math.pi
            angles[body.lean_bone] = angles.get(body.lean_bone, 0.0) + idl.sway_deg * math.sin(tau * (t / idl.sway_period_s + bphase)) * w_idle
            for j, bone in enumerate(idl.arm_bones):
                sgn = 1.0 if j % 2 == 0 else -1.0  # the two arms swing in OPPOSITE directions - never together on the same side
                angles[bone] = angles.get(bone, 0.0) + sgn * idl.arm_deg * math.sin(tau * (t / idl.arm_period_s + bphase + 0.37)) * w_idle
            angles[body.head_bone] = angles.get(body.head_bone, 0.0) + idl.head_turn_deg * math.sin(tau * (t / idl.head_turn_period_s + bphase + 0.71)) * w_idle
        # (5) the old effects
        dx = dy = 0.0
        if motion == "shake":
            for w in spec.talk:
                if w.start <= t < w.start + lay.shake.dur_s:
                    dx += lay.shake.amp_frac * h_rest * math.sin(2 * math.pi * lay.shake.rate_hz * t)
        elif motion == "hop":
            dy -= lay.hop.amp_frac * h_rest * abs(math.sin(math.pi * t / lay.hop.period_s))
        elif motion == "lean":
            # Adds onto the SAME lean_bone that idle (4b) already wrote - LAYERED ADDITION ON PURPOSE, not a bug:
            # idle must still run when motion="lean" (a leaning stance still needs to look "alive"), so the measured
            # torso lies outside the pure range [-lean.deg, +lean.deg] (e.g. -4.4...+5.4 deg with lean.deg=4.0).
            angles[body.lean_bone] = angles.get(body.lean_bone, 0.0) + lay.lean.deg * math.sin(2 * math.pi * t / lay.lean.period_s)
        # root: feet on the ground at x, scaled by perspective, root_dy by pose
        feet_y, h = ground_at(x)
        scale = h / height_rig
        y = feet_y - feet_dy_rig * scale + root_dy * h + dy
        # support-foot lock: compensate exactly what the CYCLE/IDLE/TALK just lifted the limb tip by RELATIVE TO the base pose.
        # A difference rather than an absolute: sitting/lying already place the character through root_dy, and an absolute lock would pull
        # the seated character down so the foot touches the floor. The body bob while walking comes out of this by itself, so
        # cycles.*.root_bob_frac has been removed.
        # The SAME torso_sy is used on both sides: since A1 (2026-09-24), `rig.fk_matrices` stops torso_sy (breathing)
        # from propagating down `geom.no_scale_bones` (the bone chain containing `body.foot_bones` - in the real rig
        # thigh.from == hip == torso.from, so without a separate path scale_about(root) would lengthen/shorten the whole
        # leg with the breathing rhythm and push the foot off contact_y by +-5.7 -> +4.3 px as measured). torso_sy is still
        # passed in here (not forced to 1.0) because the root can rotate (body lean) independently of breathing - only
        # the SCALE is blocked at the FK layer, and the difference here still plays its old role: compensating what the
        # CYCLE/IDLE/TALK (the difference between angles/base_angles) just lifted the limb tip by. For a standing/unchanged
        # pose, angles == base_angles so the difference cancels to exactly 0 - now literally true (no breathing residue
        # slips through any more, because torso_sy is blocked at the source, not merely "tolerated" as before A1).
        y -= (_lowest_tip_y(geom, angles, torso_sy, body.foot_bones) - _lowest_tip_y(geom, base_angles, torso_sy, body.foot_bones)) * scale
        viseme = next((v for s1, e1, v in spec.visemes if s1 <= t < e1), None)
        frames.append(Frame(round(t, 6), angles, x + dx - centre_dx_rig * scale, y, scale, torso_sy, viseme, feet_y))
    return frames


# ---------------------------------------------------------------- from timeline to CharSpec


def scene_specs(
    k, scene, plan, span, timeline, clips, mouth_cues, script, acfg: AnimateConfig, style: StyleConfig, rcfg: RigConfig
) -> tuple[list[CharSpec], float]:
    """Build a CharSpec for every character in scene k (same timing convention as compose: video_start = span.start_s - xfade/2).
    `rcfg` is passed in by the pipeline (a single source of truth with plan_char/PuppetCache - rig.yaml is not re-read here).
    A bad actions.at (no such line:N, beyond vlen) -> ValueError; the pipeline calls this for every scene BEFORE drawing any frame."""
    from storyforge.animate import layout

    fmt, output = style.render.format, tuple(style.render.output)
    xfade = style.ken_burns.xfade_s if len(timeline.scenes) > 1 else 0.0
    video_start = span.start_s - (xfade / 2 if k > 0 else 0.0)
    vlen = plan.video_len_s
    cw, _ = layout.canvas_size(output, acfg.canvas_scale)
    columns = {p: layout.column_x(p, fmt, output, acfg) for p in vocab.POSITIONS}
    # start-of-line marks (everyone who speaks) for actions.at "line:N"; talk windows per sentence, with line_idx
    line_starts: dict[int, float] = {}
    talk_by_char: dict[str, list[TalkWindow]] = {}
    for cue, clip in zip(timeline.cues, clips):
        if cue.scene_idx != scene.idx:
            continue
        line_starts.setdefault(clip.line_idx, cue.start_s - video_start)
        if cue.speaker != vocab.NARRATOR:
            talk_by_char.setdefault(cue.speaker, []).append(TalkWindow(cue.start_s - video_start, cue.end_s - video_start, clip.line_idx))
    specs: list[CharSpec] = []
    for ch in scene.chars:
        body = script.characters[ch.id].body
        talk = talk_by_char.get(ch.id, [])
        others = [(w.start, w.end) for c, ws in talk_by_char.items() if c != ch.id for w in ws]
        visemes = [(round(m.start_s - video_start, 3), round(m.end_s - video_start, 3), m.viseme) for m in mouth_cues if m.scene_idx == scene.idx and m.char == ch.id]
        actions = [ActionAt(resolve_at(a.at, line_starts, vlen, rcfg.tween_s), a.do) for a in ch.actions]
        x_rest = cw * ch.x if ch.x is not None else columns[ch.pos]
        facing_left = facing_left_for(ch, initial_motion(ch.motion, body, ch.pose, ch.pos), x_rest, columns)
        specs.append(CharSpec(ch.id, body, ch.pose, ch.motion, actions, ch.pos, x_rest, columns, facing_left, talk, others, visemes, vlen))
    return specs, video_start

"""plan: the scene_plan.json schema - lossless round trip, stable rounding of floats.

And `clip_track`: pick the sequence of motion clips from the timeline (walk/stand base + gestures while speaking)."""

import json
import re
from itertools import pairwise
from typing import ClassVar

import pytest

from storyforge.animate.ground import Ground
from storyforge.animate.lipsync import MouthCue
from storyforge.animate.motion import TalkWindow
from storyforge.core.config import load_stage
from storyforge.produce.timeline import Cue, SceneSpan, SentenceClip, Timeline
from storyforge.stage import geometry
from storyforge.stage import plan as P

SCFG = load_stage()
CAM = geometry.solve_camera(Ground.default(), (1080, 1920), SCFG)


def _plan():
    return P.ScenePlan3D(
        plan_version=P.PLAN_VERSION, story_id="s-01", lang="vi", fmt="vertical",
        scene_idx=3, fps=25, duration_s=12.4, output=(1080, 1920),
        camera_move="hold", focal_mm=40.0,
        engine=SCFG.engine, samples=SCFG.samples, outline_m=SCFG.outline_m, sensor_mm=SCFG.sensor_mm,
        device=SCFG.device, release_width=1080,
        camera=[P.CameraKey(0.0, (0.0, 0.0, 1.55), (1.2, 0.0, 0.0))],
        backdrop=[{"image": "bg_03.png", "y": -6.0, "size_m": [7.4, 13.2]}],
        cast=[P.CharPlan(
            char="little-red", archetype="child_girl", mesh="child_girl.glb", height_m=1.2,
            materials={"skin": "#E8C49A"}, accessories=[("wicker-basket", "hand_r")],
            clip_actions={"walk": "Walk", "idle": "Idle"},
            bones={"foot_r": "RightFoot", "hand_r": "RightHand"},
            path=[P.PathKey(0.0, (-4.2, 4.6), 90.0), P.PathKey(3.4, (-0.6, 4.6), 90.0)],
            clips=[P.ClipRef("walk", 0.0, 3.4, 0.3, 1.0)],
            mouth=[P.MouthKey(4.08, 4.23, "B")],
        )],
        provenance={"plan_version": P.PLAN_VERSION},
    )


def test_round_trip_is_lossless(tmp_path):
    p = tmp_path / "scene_plan.json"
    _plan().to_json(p)
    back = P.ScenePlan3D.from_json(p)
    assert back == _plan()


def test_json_is_utf8_without_escaping(tmp_path):
    p = tmp_path / "scene_plan.json"
    pl = _plan()
    pl.cast[0].char = "cô-bé"  # Vietnamese text, "little girl"
    pl.to_json(p)
    assert "cô-bé" in p.read_text(encoding="utf-8")


def test_accessory_becomes_a_two_element_array_in_json(tmp_path):
    """A Python tuple becomes a list in JSON; the round trip must turn it back into a tuple, never mixing the two types."""
    p = tmp_path / "scene_plan.json"
    _plan().to_json(p)
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["cast"][0]["accessories"][0] == ["wicker-basket", "hand_r"]
    assert P.ScenePlan3D.from_json(p).cast[0].accessories[0] == ("wicker-basket", "hand_r")


def test_wrong_plan_version_raises(tmp_path):
    p = tmp_path / "scene_plan.json"
    _plan().to_json(p)
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["plan_version"] = 99
    p.write_text(json.dumps(raw), encoding="utf-8")
    try:
        P.ScenePlan3D.from_json(p)
    except ValueError as e:
        assert "plan_version" in str(e)
    else:
        raise AssertionError("must raise ValueError for an unknown plan_version")


# ---------------------------------------------------------------- clip_track

GEST = ("talk_a", "talk_b", "talk_c")


def test_no_speech_and_no_walk_means_idle_only():
    track = P.clip_track("little-red", "standing", [], 0.0, 8.0, 0.3, GEST)
    assert [c.name for c in track] == ["idle"]
    assert track[0].start_s == 0.0 and track[0].end_s == 8.0


def test_walk_then_stand_means_walk_first_idle_after():
    track = P.clip_track("little-red", "standing", [], 3.4, 8.0, 0.3, GEST)
    assert [c.name for c in track] == ["walk", "idle"]
    assert track[0].end_s == 3.4 and track[1].start_s == 3.4


def test_a_long_speaking_window_gets_a_gesture():
    talk = [TalkWindow(2.0, 5.0, 0)]
    track = P.clip_track("little-red", "standing", talk, 0.0, 8.0, 0.3, GEST)
    gest = [c for c in track if c.name in GEST]
    assert len(gest) == 1
    assert gest[0].start_s == 2.0 and gest[0].end_s == 5.0


def test_a_short_speaking_window_gets_no_gesture():
    talk = [TalkWindow(2.0, 3.0, 0)]
    track = P.clip_track("little-red", "standing", talk, 0.0, 8.0, 0.3, GEST)
    assert not [c for c in track if c.name in GEST]


def test_two_consecutive_sentences_use_two_different_gestures():
    """gesture_index("little-red", 0, 3) == gesture_index("little-red", 1, 3) == 0 - measured by hand, a pure hash
    (crc32 % n) does not guarantee two consecutive lines get different indices. Use exactly the pair line_idx
    0 and 1 that share this index (the test's original intent, not dodged with another pair) to prove that
    clip_track shifts to the next index ITSELF when it detects a duplicate of the previous gesture - if
    clip_track does not do that (just looks up gesture_index directly as before), this test goes red."""
    talk = [TalkWindow(1.0, 4.0, 0), TalkWindow(4.5, 7.5, 1)]
    track = P.clip_track("little-red", "standing", talk, 0.0, 9.0, 0.3, GEST)
    gest = [c.name for c in track if c.name in GEST]
    assert len(gest) == 2 and gest[0] != gest[1]


def test_sitting_means_the_base_is_sitting_not_idle():
    track = P.clip_track("grandma", "sitting", [], 0.0, 6.0, 0.3, GEST)
    assert [c.name for c in track] == ["sitting"]


def test_clips_do_not_overlap_and_cover_the_scene():
    talk = [TalkWindow(2.0, 5.0, 0)]
    track = sorted(P.clip_track("little-red", "standing", talk, 1.5, 8.0, 0.3, GEST), key=lambda c: c.start_s)
    assert track[0].start_s == 0.0 and track[-1].end_s == 8.0
    for a, b in pairwise(track):
        assert a.end_s == b.start_s, "clips must join up with no gap and no overlap"


def test_a_gesture_spanning_the_walk_stand_boundary_is_not_split_in_two():
    """A gesture that starts while still walking and runs on into standing still must be ONE continuous clip,
    not cut into two same-named clips on either side of the walk/idle boundary - cutting it in two makes the animation jump
    back to the first frame midway through the gesture (the sample code in the brief had this bug: it cut gestures per
    base span separately and only then inserted them, so a gesture spanning the boundary became two adjacent same-named ClipRefs)."""
    talk = [TalkWindow(1.0, 4.0, 0)]
    track = P.clip_track("little-red", "standing", talk, 2.0, 8.0, 0.3, GEST)
    gest = [c for c in track if c.name in GEST]
    assert len(gest) == 1
    assert gest[0].start_s == 1.0 and gest[0].end_s == 4.0


def test_window_spilling_outside_the_scene_is_filtered_by_length_after_clamping():
    """A speaking window that is long RAW (before clamping) but after clamping to [0, vlen] is very short - a real
    timeline can produce this case at the scene edge (video_start shifted by xfade). It must be filtered by the length AFTER
    clamping, not the raw length: if 0.1 s remains after clamping and a gesture is still inserted, that is exactly the jerk
    MIN_GESTURE_S was created to avoid."""
    talk = [TalkWindow(7.9, 10.0, 0)]
    track = P.clip_track("little-red", "standing", talk, 0.0, 8.0, 0.3, GEST)
    assert not [c for c in track if c.name in GEST]


def test_empty_gestures_insert_nothing_and_do_not_crash():
    """A config lacking gestures (`gestures=()`) must not crash the whole build with a ZeroDivisionError
    in gesture_index - it must be treated as having no gesture to insert, the base track covering the scene fully exactly
    as when every speaking window is too short."""
    talk = [TalkWindow(2.0, 5.0, 0)]
    track = P.clip_track("little-red", "standing", talk, 0.0, 8.0, 0.3, ())
    assert [c.name for c in track] == ["idle"]
    assert track[0].start_s == 0.0 and track[0].end_s == 8.0


def test_unknown_pose_falls_back_to_idle():
    """A pose not in POSE_CLIP (e.g. "dancing") falls back to the "idle" base - the behaviour was already right
    before, there was just no test covering this case separately."""
    track = P.clip_track("grandma", "dancing", [], 0.0, 6.0, 0.3, GEST)
    assert [c.name for c in track] == ["idle"]


# ---------------------------------------------------------------- char_path


def test_standing_still_means_one_point_and_no_walk():
    path, walk_end = P.char_path(None, "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3)
    assert walk_end == 0.0
    assert len(path) == 1
    assert path[0].xy == (SCFG.columns["center"], SCFG.depth_m["mid"])


def test_standing_still_without_facing_turns_to_the_camera():
    """Standing still used to always give facing_deg=90.0 - the SAME value as "walking to the right", so every
    still dialogue scene came out in SIDE PROFILE. With no `facing` declared it must turn to the
    camera (0.0), not to some arbitrary walking direction."""
    for motion in (None, "idle", "bob", "lean", "shake", "hop"):
        path, _ = P.char_path(motion, "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3)
        assert path[0].facing_deg == 0.0, motion


def test_standing_still_with_facing_follows_facing():
    left, _ = P.char_path(None, "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3, facing="left")
    right, _ = P.char_path(None, "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3, facing="right")
    assert left[0].facing_deg == 270.0
    assert right[0].facing_deg == 90.0


@pytest.mark.parametrize("motion", ["walk_to_center", "walk_to_left", "walk_to_right", "fly_in_left", "fly_out_right"])
def test_unimplemented_motion_raises_a_clear_error(motion):
    """`walk_to_*`/`fly_*` are REAL motions in vocab.MOTIONS but char_path (Phase 1) has not built a
    path for them - they used to fall into the standing branch identical to None, rendering a character that did not
    move at all with no alarm (the last task before the GPU handover, item F)."""
    with pytest.raises(ValueError, match=re.escape(repr(motion))):
        P.char_path(motion, "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3)


@pytest.mark.parametrize("depth", ["near", "mid", "far"])
def test_enter_left_starts_outside_the_frame_on_the_left(depth):
    path, walk_end = P.char_path("enter_left", "center", depth, 8.0, CAM, SCFG, 1.1, 0.3)
    assert walk_end > 0.0
    x0, y0 = path[0].xy
    # project the start point onto the image: it must lie outside the left edge
    px, _ = geometry.project(CAM, x0, y0)
    assert px < 0.0
    assert path[-1].xy == (SCFG.columns["center"], SCFG.depth_m[depth])


@pytest.mark.parametrize("depth", ["near", "mid", "far"])
def test_enter_right_starts_outside_the_frame_on_the_right(depth):
    path, _ = P.char_path("enter_right", "center", depth, 8.0, CAM, SCFG, 1.1, 0.3)
    px, _ = geometry.project(CAM, *path[0].xy)
    assert px > 1080.0


def test_facing_follows_the_walking_direction():
    from_left, _ = P.char_path("enter_left", "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3)
    from_right, _ = P.char_path("enter_right", "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3)
    assert from_left[0].facing_deg == 90.0    # left to right
    assert from_right[0].facing_deg == 270.0   # right to left


@pytest.mark.parametrize("depth", ["near", "mid", "far"])
def test_exit_left_ends_outside_the_frame(depth):
    path, walk_end = P.char_path("exit_left", "center", depth, 8.0, CAM, SCFG, 1.1, 0.3)
    px, _ = geometry.project(CAM, *path[-1].xy)
    assert px < 0.0
    assert walk_end > 0.0


def test_after_walking_the_face_turns_back_to_the_camera():
    """Fixed bug: `facing_deg` used to stay at 90/270 deg (side-on to the camera) from the end of the walk to the end of
    the scene - the mouth plane (mouth.py) was side-on to the camera so past 90 deg the backfacing branch of
    `ink_material` made it transparent, i.e. any character that had walked in the scene rendered MUTE for the
    rest. The mark RIGHT when the walk ends (`walk_end`) must still face the walking direction (linear interpolation
    backwards from that mark must give the direction walked); the LAST mark of the scene must have turned back to the camera (0 deg)."""
    path, walk_end = P.char_path("enter_left", "center", "mid", 8.0, CAM, SCFG, 1.1, 0.3)
    assert walk_end > 0.0
    just_arrived = next(k for k in path if k.t == pytest.approx(walk_end))
    assert just_arrived.facing_deg == 90.0  # left to right - still facing the walking direction
    assert path[-1].t == pytest.approx(8.0)
    assert path[-1].facing_deg == 0.0  # already turned back to the camera before the scene ends


def test_not_enough_time_to_walk_raises_a_clear_error():
    with pytest.raises(ValueError, match="does not fit"):
        P.char_path("enter_left", "center", "mid", 0.4, CAM, SCFG, 1.1, 0.3)


def test_walking_time_matches_the_speed():
    path, walk_end = P.char_path("enter_left", "center", "mid", 20.0, CAM, SCFG, 1.1, 0.3)
    d = abs(path[-1].xy[0] - path[0].xy[0])
    # there are ramps up/down so it takes longer than distance-divided-by-speed, but not by more than one ramp
    assert d / 1.1 <= walk_end <= d / 1.1 + 0.3


# ---------------------------------------------------------------- walk_cycles


def test_step_cycle_count_is_distance_over_stride():
    ref = P.walk_cycles(distance_m=3.6, stride_m=0.45)
    assert ref == pytest.approx(8.0)


def test_invalid_stride_does_not_force_a_cycle_count():
    """stride_m None (mesh not yet measured) or <= 0 -> returns None, Blender keeps the old behaviour."""
    assert P.walk_cycles(3.6, None) is None
    assert P.walk_cycles(3.6, 0.0) is None


def test_standing_still_has_no_cycle_count():
    assert P.walk_cycles(0.0, 0.45) is None


# ---------------------------------------------------------------- path_x_at


def test_path_x_at_interpolates_linearly_between_two_keys():
    path = [P.PathKey(0.0, (-4.2, 4.6), 90.0), P.PathKey(4.0, (3.8, 4.6), 90.0)]
    assert P.path_x_at(path, 2.0) == pytest.approx(-0.2)  # exactly mid-way


def test_path_x_at_hits_the_first_and_last_keys():
    path = [P.PathKey(0.0, (-4.2, 4.6), 90.0), P.PathKey(4.0, (3.8, 4.6), 90.0)]
    assert P.path_x_at(path, 0.0) == pytest.approx(-4.2)
    assert P.path_x_at(path, 4.0) == pytest.approx(3.8)


def test_path_x_at_outside_the_range_clamps_to_the_ends():
    path = [P.PathKey(0.0, (-4.2, 4.6), 90.0), P.PathKey(4.0, (3.8, 4.6), 90.0)]
    assert P.path_x_at(path, -1.0) == pytest.approx(-4.2)
    assert P.path_x_at(path, 9.0) == pytest.approx(3.8)


def test_path_x_at_three_keys_uses_the_segment_containing_t():
    """A path with a hold segment after the walk ends (path[-1] repeats the X of path[-2], as char_path emits
    when dur < vlen) - a t falling in the hold segment must return exactly that X, not wrongly interpolate into the walking segment."""
    path = [
        P.PathKey(0.0, (-4.2, 4.6), 90.0), P.PathKey(10.0, (3.8, 4.6), 90.0),
        P.PathKey(15.0, (3.8, 4.6), 90.0),
    ]
    assert P.path_x_at(path, 12.0) == pytest.approx(3.8)
    assert P.path_x_at(path, 5.0) == pytest.approx(-0.2)


def test_path_x_at_a_single_key():
    assert P.path_x_at([P.PathKey(0.0, (1.5, 4.6), 90.0)], 3.0) == pytest.approx(1.5)


# ---------------------------------------------------------------- walk split in two by a gesture (Fix 1)


def test_walk_split_by_a_gesture_each_segment_takes_its_own_distance():
    """Fixed bug: a valid `clip_track` cuts "walk" into TWO segments when a speaking window long enough inserts a
    gesture in the middle of the walk (the gesture overlays the middle, the "walk" base splits on both sides) - an example reproducing EXACTLY the
    bug report: TalkWindow(3.0, 5.2) in the middle of a journey that ends at second 10, in a 15 s scene.

    Before the fix: both "walk" segments were assigned cyc = distance of the WHOLE JOURNEY / stride_m - summing to
    nearly double the right cycle count, the feet stepping at twice the root's travel speed.

    After the fix (using `path_x_at` to get the RIGHT distance of each segment over [start_s, end_s]):
    NO segment is assigned the cycle count of the WHOLE JOURNEY any more.

    Note: the sum of the two segments does NOT equal the cycle count of the whole journey (unlike the initial guess in the bug
    report) - `path` translates CONTINUOUSLY throughout [0, walk_end_s] wherever `clip_track` inserts a gesture (path
    knows nothing about the gesture track), so the distance travelled while the gesture overlays the base (here
    [3.0, 5.2]) is not added by any "walk" segment - the test below confirms this with conservation of
    distance: (segment 1) + (gesture span) + (segment 2) = the whole journey.
    """
    stride_m = 0.45
    walk_end_s, vlen = 10.0, 15.0
    # A straight path matching walk_end_s=10.0 and then holding to the end of the scene (dur < vlen, as char_path
    # emits) - the distance of the WHOLE JOURNEY is 11.0 m.
    path = [
        P.PathKey(0.0, (-4.2, 4.6), 90.0), P.PathKey(walk_end_s, (6.8, 4.6), 90.0),
        P.PathKey(vlen, (6.8, 4.6), 90.0),
    ]
    track = P.clip_track("little-red", "standing", [TalkWindow(3.0, 5.2, 0)], walk_end_s, vlen, 0.3, GEST)
    walks = [r for r in track if r.name == "walk"]
    assert len(walks) == 2  # exactly the "walk split in two" phenomenon described in the bug report

    whole_d = abs(P.path_x_at(path, walk_end_s) - P.path_x_at(path, 0.0))
    whole_cyc = P.walk_cycles(whole_d, stride_m)

    frag_d = [abs(P.path_x_at(path, r.end_s) - P.path_x_at(path, r.start_s)) for r in walks]
    frag_cycles = [P.walk_cycles(d, stride_m) for d in frag_d]

    gesture = next(r for r in track if r.name not in ("walk", "idle"))
    gesture_d = abs(P.path_x_at(path, gesture.end_s) - P.path_x_at(path, gesture.start_s))
    assert sum(frag_d) + gesture_d == pytest.approx(whole_d)  # conservation of distance

    assert all(c != pytest.approx(whole_cyc) for c in frag_cycles)  # exactly the bug that was fixed
    assert sum(frag_cycles) < whole_cyc  # short by exactly the part the gesture occupies between the two segments


# ---------------------------------------------------------------- build_scene_plan


class _Char:
    def __init__(self, cid, pos="center", depth="mid", pose="standing", motion=None, facing=None, x=None):
        self.id, self.pos, self.depth, self.pose, self.motion = cid, pos, depth, pose, motion
        self.actions, self.x, self.facing = [], x, facing


class _Scene:
    def __init__(self, idx, chars):
        self.idx, self.chars, self.camera = idx, chars, None


class _CharDef:
    archetype = "child_girl"
    palette: ClassVar[dict] = {}
    accessories: ClassVar[list] = []


class _Script:
    story_id = "s-01"
    # gems-cutout / warm-ochre are real keys in config/style.yaml (checked by hand before using them
    # here) - the brief lacked these two attributes although build_scene_plan needs them to get the palette.
    style_key = "gems-cutout"
    palette_key = "warm-ochre"
    characters: ClassVar[dict] = {"little-red": _CharDef()}


def _timeline():
    return Timeline(
        cues=[Cue(1, 0, "chào bà", 1.0, 4.0, "little-red")],
        scenes=[SceneSpan(1, 0.0, 8.0)], total_s=8.0,
    )


def _clips(tmp_path):
    return [SentenceClip(1, 0, "chào bà", 3.0, tmp_path / "a.wav", "little-red", 0)]


def test_builds_a_full_plan(tmp_path):
    from storyforge.core.config import load_animate, load_style
    style = load_style()
    sp = P.build_scene_plan(
        0, _Scene(1, [_Char("little-red", motion="enter_left")]), SceneSpan(1, 0.0, 8.0), 8.0, _timeline(),
        _clips(tmp_path), [MouthCue(1, "little-red", 1.2, 1.35, "B")], _Script(), Ground.default(),
        SCFG, style, load_animate(), "vi", {"blender": "test"},
    )
    assert sp.plan_version == P.PLAN_VERSION
    assert sp.scene_idx == 1 and sp.lang == "vi"
    assert sp.camera_move == "hold" and len(sp.camera) == 1
    assert len(sp.cast) == 1
    c = sp.cast[0]
    assert c.char == "little-red" and c.archetype == "child_girl"
    assert c.materials and c.path and c.clips
    assert [m.viseme for m in c.mouth] == ["B"]
    # bones must reach CharPlan (Task 11) - measure_stage.py reads straight from here, without guessing names
    assert c.bones["foot_r"] and c.bones["hand_r"]


def test_every_time_is_measured_from_the_scene_start(tmp_path):
    """A cue at 1.2 s absolute in a scene starting at 0.0 -> 1.2 s in the plan. Change the scene start and it changes with it."""
    from storyforge.core.config import load_animate, load_style
    sp = P.build_scene_plan(
        0, _Scene(1, [_Char("little-red")]), SceneSpan(1, 2.0, 10.0), 8.0, _timeline(), _clips(tmp_path),
        [MouthCue(1, "little-red", 3.2, 3.35, "B")], _Script(), Ground.default(), SCFG, load_style(),
        load_animate(), "vi", {},
    )
    assert sp.cast[0].mouth[0].start_s == pytest.approx(1.2)
    assert sp.duration_s == pytest.approx(8.0)


def test_video_len_s_padding_and_shifted_start_for_a_middle_scene(tmp_path):
    """Fix 1 (task 10): the plan's `duration_s` must match the `video_len_s` PASSED IN (already padded for the crossfade from
    `assemble.plan_scenes`), not the bare `span.duration_s` - without this step the Blender frame sequence is
    shorter than the assembled video, the last frame repeats (`eof_action=repeat`) right in the transition window
    and the character freezes there (see task 10 "Fix 1"). A scene with k>0 (here k=1, the second scene
    and also the last) also moves the video start back by half of `xfade_s` relative to the audio mark - EXACTLY the convention of
    `motion.scene_specs` in the 2D path - so an absolute cue must be mapped into the scene by that SHIFTED mark, not
    the bare `span.start_s`, otherwise mouth shapes/gestures go out of phase with the voice even though the total length is right."""
    from storyforge.core.config import load_animate, load_style
    style = load_style()
    xfade = style.ken_burns.xfade_s
    timeline = Timeline(cues=[], scenes=[SceneSpan(1, 0.0, 5.0), SceneSpan(2, 5.0, 10.0)], total_s=10.0)
    video_len_s = 5.0 + xfade / 2  # last scene: padded by half of xfade_s (compensating the crossfade with the previous scene)
    sp = P.build_scene_plan(
        1, _Scene(2, [_Char("little-red")]), timeline.scenes[1], video_len_s, timeline, [],
        [MouthCue(2, "little-red", 5.55, 5.7, "B")], _Script(), Ground.default(), SCFG, style,
        load_animate(), "vi", {},
    )
    assert sp.duration_s == pytest.approx(video_len_s)
    video_start = 5.0 - xfade / 2
    assert sp.cast[0].mouth[0].start_s == pytest.approx(5.55 - video_start)


def test_no_characters_still_yields_a_valid_plan(tmp_path):
    from storyforge.core.config import load_animate, load_style
    sp = P.build_scene_plan(
        0, _Scene(1, []), SceneSpan(1, 0.0, 5.0), 5.0, _timeline(), _clips(tmp_path), [], _Script(),
        Ground.default(), SCFG, load_style(), load_animate(), "vi", {},
    )
    assert sp.cast == [] and sp.duration_s == pytest.approx(5.0)


def test_not_enough_time_error_carries_the_character_and_scene(tmp_path):
    """char_path only names the motion in the error (e.g. "'enter_left': ... does not fit"), not which
    character or scene. build_scene_plan must wrap the error with `char.id` and `scene.idx` - otherwise
    a story with many characters/scenes would not know where to fix when it hits this error."""
    from storyforge.core.config import load_animate, load_style
    with pytest.raises(ValueError) as exc_info:
        P.build_scene_plan(
            0, _Scene(1, [_Char("little-red", motion="enter_left")]), SceneSpan(1, 0.0, 0.4), 0.4,
            _timeline(), [], [], _Script(), Ground.default(), SCFG, load_style(), load_animate(),
            "vi", {},
        )
    msg = str(exc_info.value)
    # Check that the wrapper really adds the scene's INPUT number, not k (=0). The prefix "scene 1," is the sign
    # that it is scene.idx, not k or some odd number. If the wrapper used k instead of scene.idx
    # it would be "scene 0," - the code would then hit scene 1 but the error would talk about scene 0, a mismatch.
    assert "scene 1, character 'little-red':" in msg
    assert "scene 0" not in msg


def test_plan_carries_the_figure_when_using_the_placeholder_archetype(tmp_path):
    """`characters.little-red.archetype = "placeholder"` must go through the whole resolve_cast -> CharPlan stretch without
    declaring any mesh file - exactly the purpose of Tasks 1-3 (run --stage3d without a CC0 mesh)."""
    from storyforge.core.config import load_animate, load_style

    class _CD:
        archetype = "placeholder"
        palette: ClassVar[dict] = {}
        accessories: ClassVar[list] = []

    class _S:
        story_id = "s-01"
        style_key = "gems-cutout"
        palette_key = "warm-ochre"
        characters: ClassVar[dict] = {"little-red": _CD()}

    sp = P.build_scene_plan(
        0, _Scene(1, [_Char("little-red")]), SceneSpan(1, 0.0, 8.0), 8.0, _timeline(), _clips(tmp_path),
        [], _S(), Ground.default(), SCFG, load_style(), load_animate(), "vi", {},
    )
    c = sp.cast[0]
    assert c.figure is not None and c.actions is not None
    assert "walk" in c.actions


def test_walk_clip_in_the_plan_carries_the_cycle_count(tmp_path):
    from storyforge.core.config import load_animate, load_style

    class _CD:
        archetype = "placeholder"
        palette: ClassVar[dict] = {}
        accessories: ClassVar[list] = []

    class _S:
        story_id = "s-01"
        style_key = "gems-cutout"
        palette_key = "warm-ochre"
        characters: ClassVar[dict] = {"little-red": _CD()}

    sp = P.build_scene_plan(
        0, _Scene(1, [_Char("little-red", motion="enter_left")]), SceneSpan(1, 0.0, 12.0), 12.0, _timeline(),
        _clips(tmp_path), [], _S(), Ground.default(), SCFG, load_style(), load_animate(), "vi", {},
    )
    c = sp.cast[0]
    walk = next(r for r in c.clips if r.name == "walk")
    # Fix 1 (task 4): the cycle count must be computed on the distance of THIS "walk" segment alone
    # ([walk.start_s, walk.end_s], interpolated through `path_x_at`) - not the distance of the WHOLE journey
    # (`c.path[-1].xy[0] - c.path[0].xy[0]`, wrong when a gesture inserted mid-walk means "walk" no
    # longer spans the whole `path`, exactly the case here: talk from 1.0-4.0 s while walk only runs to ~1.0 s).
    d = abs(P.path_x_at(c.path, walk.end_s) - P.path_x_at(c.path, walk.start_s))
    assert walk.cycles == pytest.approx(d / c.stride_m, rel=1e-6)
    # a clip that is not walk is not forced to a cycle count
    assert all(r.cycles is None for r in c.clips if r.name != "walk")


def test_unimplemented_x_override_raises(tmp_path):
    """`ch.x` (overriding the column with a normalised coordinate) used to be SILENTLY ignored by build_scene_plan - a script
    that deliberately offsets a character from its column would render in the default column with nobody knowing."""
    from storyforge.core.config import load_animate, load_style
    with pytest.raises(ValueError, match="x=0.8"):
        P.build_scene_plan(
            0, _Scene(1, [_Char("little-red", x=0.8)]), SceneSpan(1, 0.0, 8.0), 8.0, _timeline(),
            _clips(tmp_path), [], _Script(), Ground.default(), SCFG, load_style(), load_animate(),
            "vi", {},
        )


# Half-width of the placeholder character's body including outstretched arms and props, metres - measured on a 1.20 m tall mannequin
# (`figure.PARTS`: shoulder to arm tip ~0.19 m each side, a wicker basket sticking out further). Used as a safety margin when checking
# whether the character lies ENTIRELY within the release frame, instead of checking only the root point.
_HALF_BODY_M = 0.20


def _half_release_frame_m(Y: float) -> float:
    """Half-width of the RELEASE frame (cropped from the canvas) at depth `Y`, metres."""
    import math

    half_angle = math.atan(SCFG.sensor_mm / (2 * SCFG.focal_mm))
    half_canvas = Y * math.tan(half_angle)
    return half_canvas * 1080 / 1296  # release_width / canvas_width, see build_scene_plan


@pytest.mark.parametrize("pos", ["left", "center", "right"])
@pytest.mark.parametrize("depth", ["near", "mid", "far"])
def test_every_column_lies_fully_inside_the_frame_at_every_depth(pos, depth):
    """A character at ANY (pos, depth) must lie entirely inside the release frame.

    Bug of 2026-09-25, seen on the Step 0-bis render pass: `config/stage.yaml` declared the columns in a fixed number of METRES
    (+-1.30) while the frame widens with depth - the half-width of the release frame is only +-1.200 m at `near`
    (3.20 m) versus +-1.725 m at `mid`. `soi` standing at `pos: right, depth: near` was therefore cut off by
    0.30 m: on the frame only a thin strip of the character remained at the right edge, and that was exactly the only character
    in the whole set assigned a gesture clip - even if the gesture ran, nobody would see it.
    """
    Y = SCFG.depth_m[depth]
    x = P.column_x(SCFG, pos, Y)
    assert abs(x) + _HALF_BODY_M <= _half_release_frame_m(Y), (
        f"column {pos!r} at depth {depth!r}: x={x:.3f} m, release frame +-"
        f"{_half_release_frame_m(Y):.3f} m - the character is cropped"
    )


def test_column_keeps_its_on_screen_position_across_depths():
    """`pos` must mean A POSITION IN THE FRAME, not a number of metres.

    Before the fix, `pos: left` at `far` sat near the middle of the frame (1.30 / 2.550 = 0.51) while at `near` it fell
    outside (1.30 / 1.200 = 1.08) - the same config key gave three different layouts. The ratio to the
    half-frame must be equal at every depth.
    """
    ratio = {
        d: abs(P.column_x(SCFG, "right", SCFG.depth_m[d])) / _half_release_frame_m(SCFG.depth_m[d])
        for d in ("near", "mid", "far")
    }
    assert max(ratio.values()) - min(ratio.values()) < 1e-9, f"ratio differs between depths: {ratio}"
    assert 0.0 < ratio["mid"] < 1.0


@pytest.mark.parametrize("d", [0.2, 0.5, 1.0, 1.419, 2.6, 5.0])
def test_aligned_distance_always_ends_at_the_mid_stance_key(d):
    """The aligned distance must end exactly at the `WALK_END_PHASE` phase, and NEVER get shorter.

    Getting shorter is dangerous: the start point sits outside the frame by exactly `OFF_STAGE_M` (0.6 m) while one adjustment
    step can reach nearly a full stride (~0.99 m), so shortening could pull the character into the frame on the very
    first frame - a visible bug, traded for an alignment whose only purpose is to make the stopping point prettier.
    """
    stride = figure_walk_stride()
    d_scene = P._snap_walk_distance(d, stride)
    assert d_scene >= d - 1e-12, f"the alignment made the walking distance SHORTER: {d} -> {d_scene}"
    phase = (d_scene / stride) % 1.0
    assert abs(phase - P.WALK_END_PHASE) < 1e-9, f"ends at phase {phase:.4f}, need {P.WALK_END_PHASE}"
    assert d_scene - d < stride + 1e-12, "the alignment widened by more than one stride - excessive"


def figure_walk_stride() -> float:
    from storyforge.stage import figure

    return figure.walk_stride_m(1.2)


def test_enter_ends_at_mid_stance_while_exit_does_not():
    """`enter_*` is phase-aligned; `exit_*` is not - its final pose is OUTSIDE the frame, nobody sees it.

    Bug of 2026-09-26: the entering walk ended at an arbitrary phase (little-red: 1.4349 cycles) so the final pose sat mid-
    stride; the blend to `idle` (both feet together) DRAGGED the foot still touching the ground - the root was measured as fully
    stopped at t = 1.64 s but `foot_r` kept drifting on the floor until t = 2.04 s, travelling 0.21 m.
    """
    stride = figure_walk_stride()
    entering, _ = P.char_path("enter_left", "left", "mid", 18.7, CAM, SCFG,
                              P.WALK_SPEED_MPS, P.WALK_RAMP_S, None, stride_m=stride)
    d_in = abs(entering[-1].xy[0] - entering[0].xy[0])
    assert abs((d_in / stride) % 1.0 - P.WALK_END_PHASE) < 1e-9

    leaving, _ = P.char_path("exit_right", "left", "mid", 18.7, CAM, SCFG,
                             P.WALK_SPEED_MPS, P.WALK_RAMP_S, None, stride_m=stride)
    unaligned, _ = P.char_path("exit_right", "left", "mid", 18.7, CAM, SCFG,
                               P.WALK_SPEED_MPS, P.WALK_RAMP_S, None)
    assert leaving[0].xy == unaligned[0].xy and leaving[-1].xy == unaligned[-1].xy


def test_insufficient_duration_keeps_the_old_walking_distance():
    """A scene too short for the widened distance -> keep the old distance, do NOT raise `ValueError`.

    Better a slightly sliding transition than blocking the whole scene over an alignment whose only purpose is to make the stopping point prettier.
    """
    stride = figure_walk_stride()
    # `vlen` is DERIVED FROM THE GEOMETRY, not typed by hand: it must suffice for the original distance but not for the widened one. A
    # fixed number here silently rots when `columns`/`depth_m` in config/stage.yaml change -
    # a narrower FOV shortens the walk into the scene, until at some point the old `vlen` suffices for the widened distance TOO and the
    # test loses what it was created to measure (hit for real when depth_m was reduced from 4.60 to 3.20 on 2026-09-27).
    Y = SCFG.depth_m["mid"]
    d_orig = abs(P.column_x(SCFG, "left", Y) - P._edge_x(CAM, Y, P.ENTER["enter_left"]))
    d_widened = P._snap_walk_distance(d_orig, stride)
    t_orig = P.segment_time(d_orig, P.WALK_SPEED_MPS, P.WALK_RAMP_S)[0]
    t_widened = P.segment_time(d_widened, P.WALK_SPEED_MPS, P.WALK_RAMP_S)[0]
    assert t_orig < t_widened, "the widened distance must be longer than the original, otherwise this test is meaningless"
    vlen = (t_orig + t_widened) / 2.0

    aligned, _ = P.char_path("enter_left", "left", "mid", vlen, CAM, SCFG,
                             P.WALK_SPEED_MPS, P.WALK_RAMP_S, None, stride_m=stride)
    plain, _ = P.char_path("enter_left", "left", "mid", vlen, CAM, SCFG,
                           P.WALK_SPEED_MPS, P.WALK_RAMP_S, None)
    assert aligned[0].xy == plain[0].xy


def test_gesture_threshold_derives_from_blend_not_a_constant():
    """The threshold must follow `blend_s`: a gesture needs to blend IN, HOLD, then blend OUT.

    A longer blend needs a longer window to leave room to hold the pose - a fixed constant cannot express that.
    """
    assert P.min_gesture_s(0.1) == pytest.approx(0.7)
    assert P.min_gesture_s(0.3) == pytest.approx(1.1)
    assert P.min_gesture_s(0.3) > P.min_gesture_s(0.1)
    # the HOLD part is always exactly MIN_GESTURE_HOLD_S, whatever the blend
    for b in (0.05, 0.1, 0.3):
        assert P.min_gesture_s(b) - 2 * b == pytest.approx(P.MIN_GESTURE_HOLD_S)


def test_measured_real_children_dialogue_sentences_all_get_a_gesture():
    """The threshold must lie BELOW the real sentence lengths, otherwise nobody in the whole set changes arm pose.

    Measured on `examples/stage3d-placeholder.json` (grouping mouth cues into sentences by silences > 0.3 s):
    8 sentences, 0.75-1.92 s long, median 1.20 s. The old 1.5 s threshold sat ABOVE the median so it dropped 5/8 sentences and
    dropped two of the three characters entirely - exactly the complaint "arms in one pose" that gave rise to the 3D
    rewrite. `blend_s` = 0.1 is the value the real plan uses.
    """
    real_sentence_lengths = [0.75, 0.99, 1.06, 1.20, 1.20, 1.56, 1.65, 1.92]
    threshold = P.min_gesture_s(0.1)
    dropped = [d for d in real_sentence_lengths if d < threshold]
    assert not dropped, f"threshold {threshold:.2f}s still drops the sentences {dropped}"


def test_a_too_short_window_is_still_dropped():
    """Lowering the threshold must NOT open the door to jerky gestures: a window shorter than the hold part must still be dropped."""
    short = P.MIN_GESTURE_HOLD_S / 2
    talk = [TalkWindow(2.0, 2.0 + short, 0)]
    track = P.clip_track("little-red", "standing", talk, 0.0, 8.0, 0.1, GEST)
    assert not [c for c in track if c.name in GEST]


# ---------------------------------------------------------------- the character stays inside the frame (D-057)


def test_no_declared_half_width_keeps_the_column():
    """The mannequin (half_width None) keeps the column calibrated in D-048."""
    Y = SCFG.depth_m["mid"]
    assert P.x_within_frame(-0.9, CAM, Y, None) == -0.9


def test_a_wide_character_is_pulled_into_the_frame():
    """The original bug: little-red (Kenney, half-width 0.637 m) in the `left` column had nearly half her face cut by the frame edge."""
    Y = SCFG.depth_m["mid"]
    edge = abs(P._edge_x(CAM, Y, -1) + P.OFF_STAGE_M)
    x = P.x_within_frame(P.column_x(SCFG, "left", Y), CAM, Y, 0.637)
    assert abs(x) + 0.637 <= edge - P.FRAME_MARGIN_M + 1e-9
    assert x < 0  # still on the left, only shifted inwards


def test_a_character_with_enough_room_is_not_shifted():
    Y = SCFG.depth_m["mid"]
    assert P.x_within_frame(0.0, CAM, Y, 0.637) == 0.0


def test_a_frame_narrower_than_the_character_puts_it_in_the_middle():
    Y = SCFG.depth_m["mid"]
    assert P.x_within_frame(-0.9, CAM, Y, 99.0) == 0.0


def test_char_path_applies_the_clamp_to_the_rest_position():
    Y = SCFG.depth_m["mid"]
    path, _ = P.char_path(None, "left", "mid", 8.0, CAM, SCFG, 1.1, 0.3, half_width_m=0.637)
    assert path[0].xy[0] == P.x_within_frame(P.column_x(SCFG, "left", Y), CAM, Y, 0.637)


def test_pulled_by_the_visible_area_not_by_the_canvas_edge():
    """Canvas = frame x 1.2 and push_in zooms up to 1.15: clamping to the canvas edge still leaves the character cropped."""
    Y = SCFG.depth_m["mid"]
    canvas = P.x_within_frame(-0.9, CAM, Y, 0.531)
    visible = P.x_within_frame(-0.9, CAM, Y, 0.531, 1 / (1.2 * 1.15))
    assert abs(visible) < abs(canvas)
    visible_edge = abs(P._edge_x(CAM, Y, -1) + P.OFF_STAGE_M) / (1.2 * 1.15)
    assert abs(visible) + 0.531 <= visible_edge - P.FRAME_MARGIN_M + 1e-9


# ---------------------------------------------------------------- feet within the floor region (D-066)


def _camera_for(ground):
    from storyforge.stage.geometry import solve_camera

    return solve_camera(ground, (1296, 2304), SCFG)


def test_stub_backdrop_keeps_the_camera_height():
    """The stub backdrop (Ground.default) - every tier A/B measurement is built on it - must not change."""
    from storyforge.animate.ground import Ground

    g = Ground.default()
    cam = _camera_for(g)
    assert P.camera_height_for_ground(cam, g, SCFG.depth_m["mid"], 2304, 1) == cam.height_m


def test_a_high_horizon_backdrop_raises_the_camera_just_enough_to_leave_the_far_edge():
    """The REAL tier C scene 1 case: horizon 0.199, floor 0.425-1.0 -> at 1.55 m the feet sit at 13% of the floor region (floating)."""
    from storyforge.animate.ground import Ground
    from storyforge.stage.geometry import project

    g = Ground(0.199, [(0.0, 1.0), (1.0, 1.0), (1.0, 0.425), (0.0, 0.425)], [])
    cam = _camera_for(g)
    h = P.camera_height_for_ground(cam, g, SCFG.depth_m["mid"], 2304, 1)
    assert P.NICE_CAMERA_HEIGHT[0] <= h <= P.NICE_CAMERA_HEIGHT[1] and h > cam.height_m
    y = project(cam.__class__(cam.focal_px, cam.cx, cam.cy, cam.pitch_rad, h, cam.output), 0.0, SCFG.depth_m["mid"])[1] / 2304
    frac = (y - 0.425) / (1.0 - 0.425)
    assert frac == pytest.approx(P.FEET_WITHIN_GROUND[0], abs=0.01)


def test_a_camera_that_would_need_to_be_too_high_is_clamped_to_eye_level():
    from storyforge.animate.ground import Ground

    g = Ground(0.05, [(0.0, 1.0), (1.0, 1.0), (1.0, 0.06), (0.0, 0.06)], [])  # the floor spreads over nearly the whole frame
    cam = _camera_for(g)
    h = P.camera_height_for_ground(cam, g, SCFG.depth_m["mid"], 2304, 1)
    assert h <= P.NICE_CAMERA_HEIGHT[1]

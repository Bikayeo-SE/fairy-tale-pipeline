"""measure: check measurements against the §6.4 acceptance thresholds - plain Python, no Blender needed."""

from storyforge.stage import measure


def _ok():
    return {"little-red": {"foot_slide_px": 1.1, "stride_ratio": 0.42, "wrist_std_ratio": 0.06, "walk_track_ratio": 0.2}}


def test_all_pass_means_no_violations():
    assert measure.check_thresholds(_ok()) == []


def test_foot_slide_over_threshold_is_caught():
    d = _ok()
    d["little-red"]["foot_slide_px"] = 2.1
    viol = measure.check_thresholds(d)
    assert len(viol) == 1 and "foot_slide_px" in viol[0] and "little-red" in viol[0]


def test_too_short_stride_is_caught():
    d = _ok()
    d["little-red"]["stride_ratio"] = 0.20
    assert any("stride_ratio" in v for v in measure.check_thresholds(d))


def test_motionless_arms_are_caught():
    d = _ok()
    d["little-red"]["wrist_std_ratio"] = 0.01
    assert any("wrist_std_ratio" in v for v in measure.check_thresholds(d))


def test_missing_measurement_is_caught_not_silently_passed():
    """A missing key means a broken measuring instrument, not 'pass'. The lesson of the silent skip."""
    viol = measure.check_thresholds({"little-red": {"foot_slide_px": 1.0}})
    assert any("missing" in v for v in viol)


def test_no_character_at_all_is_also_a_violation():
    assert measure.check_thresholds({}) == ["no character was measured - the measuring instrument is broken or the scene is empty"]


def test_boundary_exactly_at_threshold_passes():
    """stride_ratio/wrist_std_ratio use >=, foot_slide_px uses < - test the exact boundary, not leaning to one side."""
    d = _ok()
    d["little-red"]["stride_ratio"] = 0.35
    d["little-red"]["wrist_std_ratio"] = 0.04
    assert measure.check_thresholds(d) == []


def test_foot_slide_equal_to_threshold_is_a_violation():
    d = _ok()
    d["little-red"]["foot_slide_px"] = 2.0
    assert any("foot_slide_px" in v for v in measure.check_thresholds(d))


def test_several_characters_pool_violations_sorted_by_name():
    d = {
        "little-red": {"foot_slide_px": 1.0, "stride_ratio": 0.1, "wrist_std_ratio": 0.06, "walk_track_ratio": 0.2},
        "grandma": {"foot_slide_px": 1.0, "stride_ratio": 0.42, "wrist_std_ratio": 0.06, "walk_track_ratio": 0.2},
    }
    viol = measure.check_thresholds(d)
    assert len(viol) == 1
    assert viol[0].startswith("little-red:")


def test_nan_is_caught_not_silently_passed():
    """NaN compares False with every threshold - it must be detected as a violation, not let through."""
    import json
    d = _ok()
    # json.loads("NaN") returns float('nan') automatically
    d["little-red"]["foot_slide_px"] = float('nan')
    viol = measure.check_thresholds(d)
    assert any("foot_slide_px" in v and "not a finite number" in v for v in viol)


def test_inf_is_caught_not_silently_passed():
    """Inf also compares False with a finite threshold - it must be detected as a violation."""
    d = _ok()
    d["little-red"]["stride_ratio"] = float('inf')
    viol = measure.check_thresholds(d)
    assert any("stride_ratio" in v and "not a finite number" in v for v in viol)


def test_negative_infinity_is_caught():
    """Negative infinity is not finite either."""
    d = _ok()
    d["little-red"]["wrist_std_ratio"] = float('-inf')
    viol = measure.check_thresholds(d)
    assert any("wrist_std_ratio" in v and "not a finite number" in v for v in viol)


def test_non_numeric_value_is_caught():
    """A value that cannot be converted to float is a violation: the measuring instrument is broken."""
    d = _ok()
    d["little-red"]["foot_slide_px"] = "not a number"
    viol = measure.check_thresholds(d)
    assert any("foot_slide_px" in v and "not a number" in v for v in viol)


def test_wrist_threshold_separates_gesture_from_no_gesture():
    """The `wrist_std_ratio` threshold must split the measured calibration table EXACTLY, not drift arbitrarily.

    Measured 2026-09-27 on all three scenes of `examples/stage3d-placeholder.json` after the measurement was fixed (local
    frame + both wrists) - see `measure.WRIST_CALIB`. The old 0.04 threshold was set when the measurement still subtracted the wrist-root
    vector in the WORLD frame, so it inflated everything: a character STANDING STILL with no gesture
    still read 0.0717 because of the torso turn. That number was never calibrated on anything real.

    This test locks BOTH sides: a no-gesture case must FAIL, a with-gesture case must PASS. Lowering the threshold to suit
    one side turns the other red.
    """
    no_gesture = ("scene1_little-red_idle", "scene2_little-red_gestures_removed")
    for name, value in measure.WRIST_CALIB.items():
        d = _ok()
        d["little-red"]["wrist_std_ratio"] = value
        viol = [v for v in measure.check_thresholds(d) if "wrist_std_ratio" in v]
        if name in no_gesture:
            assert viol, f"{name} = {value} has NO gesture yet still passes the threshold"
        else:
            assert not viol, f"{name} = {value} HAS a gesture yet fails the threshold"


def test_wrist_threshold_sits_between_the_two_boundary_cases():
    """The threshold must have a safety margin on BOTH sides, not hug either case."""
    threshold = next(t for k, _, t, _ in measure.THRESHOLDS if k == "wrist_std_ratio")
    highest_no_gesture = measure.WRIST_CALIB["scene2_little-red_gestures_removed"]
    lowest_with_gesture = min(
        v for k, v in measure.WRIST_CALIB.items()
        if k not in ("scene1_little-red_idle", "scene2_little-red_gestures_removed")
    )
    assert threshold > highest_no_gesture * 1.5
    assert threshold < lowest_with_gesture / 1.5


def test_path_threshold_separates_real_walking_from_stomping_in_place():
    """D-059: `walk_track_ratio` must split the calibration table EXACTLY - real walking PASSES, stomping in place FAILS.

    The failing case is the REAL state that was rendered in D-057 (Kenney pendulum legs locked: the root stuck around x = -0.25
    for 50 frames then jumped 0.27 m) - all three older metrics passed in that case.
    """
    for name, value in measure.WALK_TRACK_CALIB.items():
        d = _ok()
        d["little-red"]["walk_track_ratio"] = value
        viol = [v for v in measure.check_thresholds(d) if "walk_track_ratio" in v]
        if "stomp_in_place" in name:
            assert viol, f"{name} = {value} stomps in place yet still passes"
        else:
            assert not viol, f"{name} = {value} really walks yet fails"


def test_path_threshold_sits_between_the_two_boundary_cases():
    threshold = next(t for k, _, t, _ in measure.THRESHOLDS if k == "walk_track_ratio")
    good = max(v for k, v in measure.WALK_TRACK_CALIB.items() if "stomp_in_place" not in k)
    bad = min(v for k, v in measure.WALK_TRACK_CALIB.items() if "stomp_in_place" in k)
    assert good * 2 < threshold < bad / 2

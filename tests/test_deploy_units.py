"""The systemd units in deploy/ match the code and the schedule table (B10) — runnable on a machine without systemd."""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_units


def test_repo_units_are_consistent():
    assert check_units.check() == []


def test_calendar_labels():
    assert check_units.calendar_label("*-*-* 06:00:00") == "06:00"
    assert check_units.calendar_label("*-*-* *:30:00") == "every hour at :30"
    assert check_units.calendar_label("*-*-* 00/2:15:00") == "every 2 hours"
    assert check_units.calendar_label("Mon *-*-* 06:00") is None


def test_named_args_skip_option_values():
    assert check_units._named_args(["--poll", "60"]) == ["--poll"]
    assert check_units._named_args(["fetch", "--lang", "vi"]) == ["fetch", "--lang"]
    assert check_units._named_args(["--check"]) == ["--check"]


def _copy(tmp_path: Path) -> tuple[Path, Path, Path]:
    unit_dir = tmp_path / "systemd"
    shutil.copytree(ROOT / "deploy" / "systemd", unit_dir)
    spec = tmp_path / "SPEC.md"
    spec.write_text((ROOT / "docs" / "01-SPEC.md").read_text(encoding="utf-8"), encoding="utf-8")
    return unit_dir, spec, unit_dir / "README.md"


def test_detects_time_drift_between_timer_spec_and_readme(tmp_path):
    unit_dir, spec, readme = _copy(tmp_path)
    t = unit_dir / "storyforge-advise-report.timer"
    t.write_text(t.read_text(encoding="utf-8").replace("06:00:00", "06:30:00"), encoding="utf-8")
    problems = check_units.check(unit_dir, spec, readme)
    assert any("advise-report.timer: OnCalendar 06:30 ≠ README" in p for p in problems)
    assert any("SPEC section 6: `advise.report` time 06:00 ≠" in p for p in problems)


def test_detects_missing_module_and_orphan_timer(tmp_path):
    unit_dir, spec, readme = _copy(tmp_path)
    s = unit_dir / "storyforge-advise-rules.service"
    s.write_text(s.read_text(encoding="utf-8").replace("storyforge.advise.rules", "storyforge.advise.nope"), encoding="utf-8")
    (unit_dir / "storyforge-comply-watcher.service").unlink()
    problems = check_units.check(unit_dir, spec, readme)
    assert any("module storyforge.advise.nope does not exist" in p for p in problems)
    assert any("comply-watcher.timer: there is no storyforge-comply-watcher.service" in p for p in problems)


def test_detects_unknown_cli_argument_and_missing_env(tmp_path):
    unit_dir, spec, readme = _copy(tmp_path)
    s = unit_dir / "storyforge-observe-yt-reporting.service"
    txt = s.read_text(encoding="utf-8").replace("yt_reporting fetch", "yt_reporting pull").replace(" TZ=Asia/Ho_Chi_Minh", "")
    s.write_text(txt, encoding="utf-8")
    problems = check_units.check(unit_dir, spec, readme)
    assert any("argument 'pull' not found" in p for p in problems)
    assert any("Environment is missing TZ=Asia/Ho_Chi_Minh" in p for p in problems)

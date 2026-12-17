"""Check the systemd units in deploy/systemd/ without needing a Linux machine.

    python scripts/check_units.py            # exit code 1 if there are errors, prints each one

Cross-checks:
- every .timer has a .service of the same name; a oneshot service has a timer; a simple service has Restart + [Install]
- ExecStart `python -m <module>` → the module imports and has `main`; `python scripts/<file>` → the file exists
- OnCalendar matches the schedule table in docs/01-SPEC.md section 6 and deploy/systemd/README.md
- the required keys: User, WorkingDirectory, EnvironmentFile, TZ=Asia/Ho_Chi_Minh, PYTHONUTF8=1,
  Persistent=true, WantedBy=timers.target
- the README lists every timer in the `systemctl enable` command
A substitute for `systemd-analyze verify` (Linux only); a trial on a real VPS is still outstanding.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # running directly from scripts/ can still import storyforge
UNIT_DIR = ROOT / "deploy" / "systemd"
SPEC = ROOT / "docs" / "01-SPEC.md"
README = UNIT_DIR / "README.md"

_CAL_DAILY = re.compile(r"^\*-\*-\* (\d{2}):(\d{2}):00$")
_CAL_HOURLY = re.compile(r"^\*-\*-\* \*:(\d{2}):00$")
_CAL_EVERY_N_H = re.compile(r"^\*-\*-\* 00/(\d+):(\d{2}):00$")


def parse_unit(path: Path) -> dict[str, dict[str, str]]:
    """Minimal systemd INI: {section: {key: value}}; a repeated key keeps the last value."""
    out: dict[str, dict[str, str]] = {}
    section = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        if ln.startswith("[") and ln.endswith("]"):
            section = ln[1:-1]
            out.setdefault(section, {})
        elif "=" in ln and section:
            k, v = ln.split("=", 1)
            out[section][k.strip()] = v.strip()
    return out


def exec_target(exec_start: str) -> tuple[str, str, list[str]]:
    """('module', 'storyforge.x.y', args) | ('script', 'scripts/x.py', args) | ('?', exec, [])."""
    parts = exec_start.split()
    if len(parts) >= 3 and parts[0].endswith("python") and parts[1] == "-m":
        return "module", parts[2], parts[3:]
    if len(parts) >= 2 and parts[0].endswith("python") and parts[1].endswith(".py"):
        return "script", parts[1], parts[2:]
    return "?", exec_start, []


def _named_args(args: list[str]) -> list[str]:
    """Tokens to check against the target's argparse: sub-commands (a first token without a leading -) and the --flags;
    values following a flag are dropped (`--poll 60` → only `--poll` is checked)."""
    out, prev_flag = [], False
    for i, a in enumerate(args):
        if a.startswith("-"):
            out.append(a)
            prev_flag = True
        elif i == 0 or not prev_flag:
            out.append(a)
            prev_flag = False
        else:
            prev_flag = False
    return out


def calendar_label(on_calendar: str) -> str | None:
    """'*-*-* 06:00:00' → '06:00'; '*-*-* *:30:00' → 'every hour at :30'; '*-*-* 00/2:15:00' → 'every 2 hours'."""
    if m := _CAL_DAILY.match(on_calendar):
        return f"{m.group(1)}:{m.group(2)}"
    if m := _CAL_HOURLY.match(on_calendar):
        return f"every hour at :{m.group(1)}"
    if m := _CAL_EVERY_N_H.match(on_calendar):
        return f"every {int(m.group(1))} hours"
    return None


def spec_schedule(spec_text: str) -> dict[str, str]:
    """docs/01-SPEC.md section 6: {'observe.yt_reporting': '02:00', 'produce.worker': 'continuous'}."""
    sched: dict[str, str] = {}
    for m in re.finditer(r"^\|\s*([^|]+?)\s*\|\s*`([\w.]+)`\s*\|", spec_text, re.MULTILINE):
        when, job = m.group(1), m.group(2)
        if re.match(r"^\d{2}:\d{2}$", when) or when == "continuous":
            sched[job] = when
    return sched


def readme_schedule(readme_text: str) -> dict[str, str]:
    """README: {'observe-yt-reporting': '02:00', 'observe-enforcement': 'every 2 hours', ...}."""
    return {m.group(1): m.group(2).strip()
            for m in re.finditer(r"^\|\s*([a-z-]+)\s*\|\s*([^|]+?)\s*\|", readme_text, re.MULTILINE)
            if m.group(1) != "Timer"}


def check(unit_dir: Path = UNIT_DIR, spec: Path = SPEC, readme: Path = README, root: Path = ROOT) -> list[str]:
    problems: list[str] = []
    services = {p.stem: parse_unit(p) for p in sorted(unit_dir.glob("*.service"))}
    timers = {p.stem: parse_unit(p) for p in sorted(unit_dir.glob("*.timer"))}
    if not services:
        return [f"{unit_dir}: no .service files"]
    spec_sched = spec_schedule(spec.read_text(encoding="utf-8")) if spec.exists() else {}
    readme_text = readme.read_text(encoding="utf-8") if readme.exists() else ""
    readme_sched = readme_schedule(readme_text)
    unit_by_module: dict[str, str] = {}

    for name, svc in services.items():
        s = svc.get("Service", {})
        u = svc.get("Unit", {})
        for key in ("User", "WorkingDirectory", "EnvironmentFile", "ExecStart", "Type"):
            if key not in s:
                problems.append(f"{name}.service: missing [Service] {key}")
        env = s.get("Environment", "")
        for need in ("TZ=Asia/Ho_Chi_Minh", "PYTHONUTF8=1"):
            if need not in env:
                problems.append(f"{name}.service: Environment is missing {need}")
        if "network-online.target" not in u.get("After", ""):
            problems.append(f"{name}.service: After is missing network-online.target")
        kind, target, args = exec_target(s.get("ExecStart", ""))
        if kind == "module":
            unit_by_module[target.removeprefix("storyforge.")] = name
            spec_ = importlib.util.find_spec(target)
            if spec_ is None:
                problems.append(f"{name}.service: module {target} does not exist")
            else:
                mod = importlib.import_module(target)
                if not callable(getattr(mod, "main", None)):
                    problems.append(f"{name}.service: {target} has no main()")
                src = Path(mod.__file__).read_text(encoding="utf-8")
                for a in _named_args(args):
                    if f'"{a}"' not in src:
                        problems.append(f"{name}.service: argument {a!r} not found in {target}")
        elif kind == "script":
            path = root / target
            if not path.exists():
                problems.append(f"{name}.service: script {target} does not exist")
            else:
                src = path.read_text(encoding="utf-8")
                for a in _named_args(args):
                    if f'"{a}"' not in src:
                        problems.append(f"{name}.service: argument {a!r} not found in {target}")
        else:
            problems.append(f"{name}.service: ExecStart is not python -m/script: {target!r}")
        if s.get("Type") == "oneshot" and name not in timers:
            problems.append(f"{name}.service: oneshot but there is no {name}.timer")
        if s.get("Type") == "simple":
            if "Restart" not in s:
                problems.append(f"{name}.service: simple but missing Restart")
            if svc.get("Install", {}).get("WantedBy") != "multi-user.target":
                problems.append(f"{name}.service: missing [Install] WantedBy=multi-user.target")

    for name, tm in timers.items():
        if name not in services:
            problems.append(f"{name}.timer: there is no {name}.service")
        t = tm.get("Timer", {})
        if t.get("Persistent") != "true":
            problems.append(f"{name}.timer: Persistent must be true (catches up a missed run after the machine was off)")
        if tm.get("Install", {}).get("WantedBy") != "timers.target":
            problems.append(f"{name}.timer: missing [Install] WantedBy=timers.target")
        label = calendar_label(t.get("OnCalendar", ""))
        if label is None:
            problems.append(f"{name}.timer: OnCalendar {t.get('OnCalendar')!r} cannot be parsed")
            continue
        short = name.removeprefix("storyforge-")
        if short in readme_sched and readme_sched[short] != label:
            problems.append(f"{name}.timer: OnCalendar {label} ≠ README {readme_sched[short]!r}")
        elif short not in readme_sched:
            problems.append(f"{name}.timer: not in the README table")
        if f"{name}.timer" not in readme_text:
            problems.append(f"README: the enable command is missing {name}.timer")

    # the schedule table in SPEC ↔ the real timers
    for job, when in spec_sched.items():
        unit = unit_by_module.get(job)
        if unit is None:
            problems.append(f"SPEC section 6: job `{job}` has no unit")
            continue
        if when == "continuous":
            if job != "produce.worker" and unit not in timers:
                problems.append(f"SPEC section 6: `{job}` is 'continuous' but there is neither a timer nor a simple service")
            continue
        tm = timers.get(unit)
        label = calendar_label(tm["Timer"].get("OnCalendar", "")) if tm else None
        if label != when:
            problems.append(f"SPEC section 6: `{job}` time {when} ≠ {unit}.timer {label}")
    if "\\n" in readme_text:
        problems.append("README: a literal '\\n' string in a shell command")
    return problems


def main() -> int:
    problems = check()
    for p in problems:
        print(p)
    print(f"{len(problems)} errors" if problems else "OK: the systemd units match the code and the schedule table")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

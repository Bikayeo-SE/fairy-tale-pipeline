# --- external tools: a skip must be LOUD ------------------------------------------------
# Lesson from 2026-09: ffmpeg missing from PATH made the whole e2e suite skip SILENTLY, so for many
# rounds nobody knew that 9 important tests were not running at all. From now on every skip caused by a missing
# external tool is collected and printed at the end of the session.

SKIPPED_SUITES: dict[str, int] = {}


def require_tool(name: str, path: str | None) -> str:
    """Return the tool path, or skip the test case and record it to be printed at the end of the session."""
    import pytest

    if not path:
        SKIPPED_SUITES[name] = SKIPPED_SUITES.get(name, 0) + 1
        pytest.skip(f"{name} is missing — this case did NOT run")
    return path


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not SKIPPED_SUITES:
        return
    terminalreporter.write_sep("=", "EXTERNAL TOOLS MISSING — THE FOLLOWING CASES DID NOT RUN", red=True)
    for name, n in sorted(SKIPPED_SUITES.items()):
        terminalreporter.write_line(f"  {name}: {n} cases skipped")

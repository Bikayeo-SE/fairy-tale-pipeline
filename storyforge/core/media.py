"""Call ffmpeg / ffprobe through subprocess. No other wrapper library in between."""

from __future__ import annotations

import functools
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

from storyforge.core.config import ConfigError, load_settings

log = logging.getLogger(__name__)


class MediaError(RuntimeError):
    pass


def _bin(name: str) -> str:
    s = load_settings()
    exe = s.ffmpeg_bin if name == "ffmpeg" else s.ffprobe_bin
    if shutil.which(exe) is None:
        raise ConfigError(
            f"Could not find {exe!r} on PATH. Install ffmpeg or set "
            f"{name.upper()}_BIN in .env"
        )
    return exe


def _parse_ffmpeg_major(first_line: str) -> int:
    """Major version number from the first line of `ffmpeg -version` ("ffmpeg version 9.0.1-…", "… n7.1 …").
    A git build ("N-118000-g…") has no version number → MediaError."""
    m = re.match(r"ffmpeg version\s+n?(\d+)(?:[.\-]|$)", first_line.strip())
    if m is None:
        raise MediaError(f"Could not read the ffmpeg version from: {first_line.strip()!r}")
    return int(m.group(1))


@functools.lru_cache(maxsize=1)
def ffmpeg_major() -> int:
    """ffmpeg major version on PATH (cached for the whole process)."""
    proc = subprocess.run([_bin("ffmpeg"), "-version"], capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != 0:
        raise MediaError(f"ffmpeg -version failed (exit code {proc.returncode}):\n{proc.stderr[-1000:]}")
    return _parse_ffmpeg_major(proc.stdout.splitlines()[0] if proc.stdout else "")


def filter_script_args(path: Path) -> list[str]:
    """Flag that loads filter_complex from a file, depending on the ffmpeg version: `-/filter_complex <file>` (the syntax
    "load an option value from a file", available since ffmpeg 7) when major ≥ 7, otherwise `-filter_complex_script`
    (deprecated since 7, removed entirely in ffmpeg 9)."""
    if ffmpeg_major() >= 7:
        return ["-/filter_complex", str(path)]
    return ["-filter_complex_script", str(path)]


def run_ffmpeg(args: list[str], log_path: Path | None = None, *, loglevel: str = "error") -> str:
    """Run ffmpeg with -y -hide_banner. stderr is written to log_path if given and is returned
    (filters such as loudnorm print their measurements to stderr at info level)."""
    cmd = [_bin("ffmpeg"), "-y", "-hide_banner", "-loglevel", loglevel, *args]
    log.debug("ffmpeg %s", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            "$ " + " ".join(cmd) + "\n\n" + proc.stderr, encoding="utf-8"
        )
    if proc.returncode != 0:
        raise MediaError(f"ffmpeg failed (exit code {proc.returncode}):\n{proc.stderr[-4000:]}")
    return proc.stderr


def probe_duration(path: Path) -> float:
    """Duration (seconds) read with ffprobe. This is the pipeline's only source of timing."""
    cmd = [
        _bin("ffprobe"),
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != 0:
        raise MediaError(f"ffprobe failed on {path}:\n{proc.stderr}")
    try:
        return float(json.loads(proc.stdout)["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        raise MediaError(f"ffprobe returned no duration for {path}: {proc.stdout}") from e


def probe_video(path: Path) -> dict:
    """Return {width, height, duration, fps} of the first video stream."""
    cmd = [
        _bin("ffprobe"),
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:format=duration",
        "-of", "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != 0:
        raise MediaError(f"ffprobe failed on {path}:\n{proc.stderr}")
    data = json.loads(proc.stdout)
    st = data["streams"][0]
    num, den = st["r_frame_rate"].split("/")
    return {
        "width": st["width"],
        "height": st["height"],
        "duration": float(data["format"]["duration"]),
        "fps": int(num) / int(den),
    }

"""Standard backoff for every outbound API call.

Exponential backoff + jitter, at most 5 attempts. Use as a decorator:

    @api_retry()
    def call(): ...

Not for local ffmpeg/ffprobe — failures there are deterministic, retrying is pointless.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)

log = logging.getLogger(__name__)


def api_retry(
    exceptions: tuple[type[BaseException], ...] = (Exception,),
    attempts: int = 5,
    max_wait_s: float = 30.0,
    predicate: Callable[[BaseException], bool] | None = None,
    min_wait_s: float = 0.0,
):
    """`predicate(exc) -> bool` replaces the exception type when the error code has to be inspected (429 waits, 400 gives up).
    `min_wait_s`: a floor for per-minute quotas — wait_random_exponential can pick 0.02 s on the first attempt,
    useless against Vertex's 429 (measured 2026-09-21: 6 attempts used up within 30 s while the quota window is 60 s)."""
    return retry(
        retry=retry_if_exception(predicate) if predicate else retry_if_exception_type(exceptions),
        stop=stop_after_attempt(attempts),
        wait=wait_random_exponential(multiplier=1, min=min_wait_s, max=max_wait_s),
        before_sleep=before_sleep_log(log, logging.WARNING),
        reraise=True,
    )

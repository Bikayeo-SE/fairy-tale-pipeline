-- 003 — rate limiter shared across workers (TTS Chirp 3: requests_per_minute)
-- One row per key; next_at is epoch seconds on the DB clock (clock_timestamp), the row is locked
-- FOR UPDATE so workers queue up to take the next "slot". No DB → per-process limiter.
CREATE TABLE IF NOT EXISTS rate_limits (
    key        TEXT PRIMARY KEY,
    next_at    DOUBLE PRECISION NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

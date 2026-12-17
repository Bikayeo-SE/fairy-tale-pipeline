-- 001 — schema per docs/01-SPEC.md section 4. The key that links everything: publications.id
-- Apply with: python -m storyforge.core.db migrate

-- ---------------------------------------------------------------- production core
CREATE TABLE IF NOT EXISTS stories (
    id              TEXT PRIMARY KEY,               -- story_id in the script
    slug            TEXT NOT NULL,                  -- tale slug
    title_vi        TEXT NOT NULL,
    title_en        TEXT NOT NULL,
    source_note     TEXT,
    style_key       TEXT NOT NULL,
    spot_color      TEXT NOT NULL,
    series_key      TEXT,
    target_age_tier TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'draft',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scenes (
    id            BIGSERIAL PRIMARY KEY,
    story_id      TEXT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    idx           INT  NOT NULL,
    text_vi       TEXT NOT NULL,
    text_en       TEXT NOT NULL,
    image_prompt  TEXT NOT NULL,
    char_refs     TEXT[] NOT NULL DEFAULT '{}',
    image_path    TEXT,
    UNIQUE (story_id, idx)
);

CREATE TABLE IF NOT EXISTS characters (
    id         BIGSERIAL PRIMARY KEY,
    story_id   TEXT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    ref_paths  TEXT[] NOT NULL DEFAULT '{}',
    UNIQUE (story_id, name)
);

CREATE TABLE IF NOT EXISTS renders (
    id          BIGSERIAL PRIMARY KEY,
    story_id    TEXT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    lang        TEXT NOT NULL,
    duration_s  DOUBLE PRECISION,
    path        TEXT NOT NULL,
    style_key   TEXT NOT NULL,
    render_log  JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (path)
);

-- ---------------------------------------------------------------- distribution
CREATE TABLE IF NOT EXISTS publications (
    id                       UUID PRIMARY KEY,
    render_path              TEXT NOT NULL,
    story_id                 TEXT NOT NULL,
    lang                     TEXT NOT NULL,
    platform                 TEXT NOT NULL CHECK (platform IN ('youtube', 'tiktok')),
    platform_video_id        TEXT NOT NULL,
    published_at             TIMESTAMPTZ NOT NULL,
    caption                  TEXT,
    hashtags                 TEXT[] NOT NULL DEFAULT '{}',
    made_for_kids            BOOLEAN NOT NULL,
    is_aigc                  BOOLEAN NOT NULL,
    contains_synthetic_media BOOLEAN NOT NULL,
    status                   TEXT NOT NULL,
    status_at                TIMESTAMPTZ NOT NULL,
    note                     TEXT,
    extra                    JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (platform, platform_video_id)
);
CREATE INDEX IF NOT EXISTS publications_story_idx ON publications (story_id, lang, platform);

-- ---------------------------------------------------------------- observation
CREATE TABLE IF NOT EXISTS metrics_daily (
    publication_id UUID NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    date           DATE NOT NULL,
    views          BIGINT,
    watch_minutes  DOUBLE PRECISION,
    avg_view_pct   DOUBLE PRECISION,
    impressions    BIGINT,
    ctr            DOUBLE PRECISION,
    likes          BIGINT,
    comments       BIGINT,
    shares         BIGINT,
    subs_gained    BIGINT,
    source_report  TEXT,
    ingested_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (publication_id, date)
);

CREATE TABLE IF NOT EXISTS retention (
    publication_id UUID NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    ratio_bucket   DOUBLE PRECISION NOT NULL,      -- 0.00 … 1.00
    watch_ratio    DOUBLE PRECISION NOT NULL,
    captured_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (publication_id, ratio_bucket)
);

CREATE TABLE IF NOT EXISTS tiktok_snap (
    publication_id UUID NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    captured_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    view_count     BIGINT,
    like_count     BIGINT,
    comment_count  BIGINT,
    share_count    BIGINT,
    PRIMARY KEY (publication_id, captured_at)
);

-- ---------------------------------------------------------------- trends and advisor
CREATE TABLE IF NOT EXISTS trend_raw (
    id          BIGSERIAL PRIMARY KEY,
    source      TEXT NOT NULL,
    region      TEXT,
    category    TEXT,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload     JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS trend_scores (
    topic         TEXT NOT NULL,
    date          DATE NOT NULL,
    growth        DOUBLE PRECISION,
    fit           DOUBLE PRECISION,
    saturation    DOUBLE PRECISION,
    channel_match DOUBLE PRECISION,
    score         DOUBLE PRECISION,
    PRIMARY KEY (topic, date)
);

CREATE TABLE IF NOT EXISTS findings (
    id             BIGSERIAL PRIMARY KEY,
    date           DATE NOT NULL,
    rule_key       TEXT NOT NULL,
    publication_id UUID REFERENCES publications(id) ON DELETE CASCADE,
    severity       TEXT NOT NULL CHECK (severity IN ('info', 'low', 'medium', 'high', 'critical')),
    action_text    TEXT NOT NULL,
    detail         JSONB NOT NULL DEFAULT '{}'::jsonb,
    resolved_at    TIMESTAMPTZ
);
-- one rule + one video has at most one open finding
CREATE UNIQUE INDEX IF NOT EXISTS findings_open_idx
    ON findings (rule_key, COALESCE(publication_id, '00000000-0000-0000-0000-000000000000'::uuid))
    WHERE resolved_at IS NULL;

-- ---------------------------------------------------------------- compliance
CREATE TABLE IF NOT EXISTS policy_sources (
    id             TEXT PRIMARY KEY,               -- name in policy_sources.yaml
    name           TEXT NOT NULL,
    url            TEXT NOT NULL,
    kind           TEXT NOT NULL,
    last_hash      TEXT,
    last_seen_at   TIMESTAMPTZ,
    needs_headless BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS policy_alerts (
    id           UUID PRIMARY KEY,
    source_id    TEXT NOT NULL,
    detected_at  TIMESTAMPTZ NOT NULL,
    diff_summary TEXT NOT NULL,
    url          TEXT,
    reviewed_by  TEXT,
    reviewed_at  TIMESTAMPTZ,
    decision     TEXT
);

CREATE TABLE IF NOT EXISTS rulesets (
    version        TEXT PRIMARY KEY,
    effective_from DATE,
    rules          JSONB NOT NULL,
    note           TEXT,
    approved_at    TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS screenings (
    id              UUID PRIMARY KEY,
    story_id        TEXT NOT NULL,
    lang            TEXT NOT NULL,
    gate            TEXT NOT NULL,
    ruleset_version TEXT NOT NULL,
    model_version   JSONB NOT NULL,
    verdict         TEXT NOT NULL,
    scores          JSONB,
    blocked_by      TEXT[] NOT NULL DEFAULT '{}',
    attempt         INT NOT NULL,
    text_snapshot   JSONB,
    created_at      TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS screenings_story_idx ON screenings (story_id, gate, created_at);

CREATE TABLE IF NOT EXISTS rewrites (
    id           UUID PRIMARY KEY,
    screening_id UUID NOT NULL,
    scene_id     INT NOT NULL,
    level        TEXT NOT NULL,
    text_before  TEXT,
    text_after   TEXT,
    rule_id      TEXT,
    attempt      INT NOT NULL,
    accepted     BOOLEAN,
    created_at   TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS enforcement (
    publication_id   UUID NOT NULL REFERENCES publications(id) ON DELETE CASCADE,
    checked_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    upload_status    TEXT,
    rejection_reason TEXT,
    yt_rating        TEXT,
    blocked_regions  TEXT[] NOT NULL DEFAULT '{}',
    tiktok_status    TEXT,
    privacy_status   TEXT,
    raw              JSONB,
    PRIMARY KEY (publication_id, checked_at)
);

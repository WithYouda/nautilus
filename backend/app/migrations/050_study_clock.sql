-- Explicit manual timing, independent of learning facts and conversation content.
CREATE TABLE study_clock (
    owner_id TEXT PRIMARY KEY REFERENCES local_identity(id),
    revision INTEGER NOT NULL DEFAULT 0,
    changed_at TEXT NOT NULL
);
CREATE TABLE study_clock_period (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    status TEXT NOT NULL CHECK(status IN ('running','paused','finished')),
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE UNIQUE INDEX study_clock_one_open ON study_clock_period(owner_id) WHERE status != 'finished';
CREATE TABLE study_clock_interval (
    id TEXT PRIMARY KEY,
    period_id TEXT NOT NULL REFERENCES study_clock_period(id),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    CHECK(ended_at IS NULL OR ended_at >= started_at)
);
CREATE UNIQUE INDEX study_clock_one_interval ON study_clock_interval(period_id) WHERE ended_at IS NULL;
CREATE TABLE study_clock_request (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    request_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    PRIMARY KEY(owner_id, request_key)
);

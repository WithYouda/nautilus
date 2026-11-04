-- Device-owned execution budget. Closed intervals remain the portable learning facts.
CREATE TABLE study_countdown (
    period_id TEXT PRIMARY KEY REFERENCES study_clock_period(id),
    duration_seconds INTEGER NOT NULL CHECK(duration_seconds BETWEEN 60 AND 86340),
    completed_at TEXT
);

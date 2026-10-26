CREATE TABLE sync_history_event_archive (
    history_kind TEXT NOT NULL,
    event_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    PRIMARY KEY(history_kind,event_id)
);

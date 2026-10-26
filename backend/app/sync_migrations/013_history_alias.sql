CREATE TABLE sync_history_alias (
    view_revision_id TEXT PRIMARY KEY,
    source_revision_id TEXT NOT NULL
);

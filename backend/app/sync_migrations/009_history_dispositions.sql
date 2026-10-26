-- Verified safe-history replacements are distinct from original revisions.
CREATE TABLE sync_history_replacement (
    source_revision_id TEXT PRIMARY KEY,
    replacement_revision_id TEXT NOT NULL,
    purge_ids_json TEXT NOT NULL CHECK(json_valid(purge_ids_json)),
    verified INTEGER NOT NULL CHECK(verified=1)
);
CREATE TABLE sync_history_event (
    event_id TEXT PRIMARY KEY,
    replacement_revision_id TEXT NOT NULL,
    source_event_hash TEXT NOT NULL,
    portable_event_digest TEXT NOT NULL,
    source_device_id TEXT NOT NULL
);

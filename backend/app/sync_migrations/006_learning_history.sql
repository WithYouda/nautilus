-- Preserve source event hashes alongside the owner-mapped local structural hash.
-- Original facts and original hashes remain immutable in the revision payload.
CREATE TABLE sync_event_origin (
    event_id TEXT PRIMARY KEY, revision_id TEXT NOT NULL,
    source_event_hash TEXT NOT NULL, local_event_hash TEXT NOT NULL
);

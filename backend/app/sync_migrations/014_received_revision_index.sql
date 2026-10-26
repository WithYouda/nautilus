-- Verified wire metadata only, so a fence can authorize a known causal prefix
-- before that prefix's body has been downloaded or projected.
CREATE TABLE sync_received_revision (
    revision_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    object_id TEXT NOT NULL,
    revision_cipher BLOB NOT NULL
);

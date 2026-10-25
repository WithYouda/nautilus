-- Trusted local row deltas are a recovery plan, never an exported row protocol.
CREATE TABLE sync_local_group (
    group_id TEXT PRIMARY KEY, plan_digest TEXT NOT NULL, plan_cipher BLOB NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('planned','published'))
);
CREATE TABLE sync_local_apply_marker (
    group_id TEXT PRIMARY KEY, plan_digest TEXT NOT NULL
);

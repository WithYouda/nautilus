-- Durable remote coordinator. No peer authorization is inferred from content.
CREATE TABLE sync_receive_group (
    group_id TEXT PRIMARY KEY, manifest_digest TEXT NOT NULL,
    manifest_cipher BLOB NOT NULL, peer_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('staged','applying','applied')),
    plan_cipher BLOB NOT NULL
);
CREATE TABLE sync_receive_blob (
    group_id TEXT NOT NULL REFERENCES sync_receive_group(group_id),
    sha256 TEXT NOT NULL, byte_length INTEGER NOT NULL, codec TEXT NOT NULL,
    content_cipher BLOB NOT NULL, PRIMARY KEY(group_id,sha256)
);
CREATE TABLE sync_selected (
    kind TEXT NOT NULL, object_id TEXT NOT NULL, revision_id TEXT NOT NULL,
    PRIMARY KEY(kind,object_id)
);
-- Local scheduling cutoff; imported preferences cannot backfill notifications.
CREATE TABLE sync_reminder_fence (
    owner_id TEXT PRIMARY KEY, not_before TEXT NOT NULL
);
CREATE TABLE sync_capture_scope (
    kind TEXT PRIMARY KEY
);

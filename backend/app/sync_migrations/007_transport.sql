-- Transport-only progress. No business authority, credentials or raw content.
CREATE TABLE sync_transport_manifest (
    group_id TEXT PRIMARY KEY, peer_id TEXT NOT NULL, payload_json TEXT NOT NULL
);
CREATE TABLE sync_transport_ack (
    peer_id TEXT PRIMARY KEY, pairing_id TEXT NOT NULL, frontier_json TEXT NOT NULL
);
CREATE TABLE sync_transport_notify (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL
);
INSERT INTO sync_transport_notify VALUES (1,0);
CREATE TABLE sync_transport_cache (
    group_id TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(group_id,sha256)
);
-- S3 cannot reconcile S4 fences; remember the refusal across reconnections.
CREATE TABLE sync_transport_block (
    peer_id TEXT PRIMARY KEY, reason TEXT NOT NULL
);

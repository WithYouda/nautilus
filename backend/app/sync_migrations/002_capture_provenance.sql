-- Device-local indexes for typed capture and erasure, never raw-row exports.
CREATE TABLE sync_object_owner (
    kind TEXT NOT NULL, object_id TEXT NOT NULL, owner_id TEXT NOT NULL,
    PRIMARY KEY(kind,object_id)
);
CREATE TABLE sync_lineage (
    revision_id TEXT NOT NULL, owner_id TEXT NOT NULL, root_kind TEXT NOT NULL, root_id TEXT NOT NULL,
    PRIMARY KEY(revision_id,root_kind,root_id)
);
CREATE INDEX sync_lineage_root ON sync_lineage(owner_id,root_kind,root_id);
CREATE TABLE sync_redaction (
    actor_id TEXT NOT NULL, partition TEXT NOT NULL, seq INTEGER NOT NULL,
    proof_json TEXT NOT NULL CHECK(json_valid(proof_json)),
    PRIMARY KEY(actor_id,partition,seq)
);
CREATE TABLE sync_owner_map (
    local_owner TEXT PRIMARY KEY, workspace_owner TEXT NOT NULL UNIQUE
);

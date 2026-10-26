CREATE TABLE sync_evidence_continuation (
    revision_id TEXT PRIMARY KEY,
    basis_view_ids_json TEXT NOT NULL CHECK(json_valid(basis_view_ids_json)),
    verified INTEGER NOT NULL CHECK(verified=1)
);
CREATE TABLE sync_object_replacement (
    source_revision_id TEXT PRIMARY KEY,
    replacement_revision_id TEXT NOT NULL,
    purge_ids_json TEXT NOT NULL CHECK(json_valid(purge_ids_json)),
    verified INTEGER NOT NULL CHECK(verified=1)
);
CREATE TABLE sync_purge_scope (
    purge_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    scope_json TEXT NOT NULL CHECK(json_valid(scope_json)),
    PRIMARY KEY(purge_id,owner_id)
);

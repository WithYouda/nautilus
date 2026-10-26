-- Local erasure completion markers are restored with business snapshots.
-- The authoritative fence/holder ledger stays outside those snapshots.
CREATE TABLE sync_purge_applied (
    purge_id TEXT PRIMARY KEY,
    scope_digest TEXT NOT NULL
);
CREATE INDEX sync_redaction_object ON sync_redaction(
    json_extract(proof_json,'$.object.kind'),
    json_extract(proof_json,'$.object.object_id')
);

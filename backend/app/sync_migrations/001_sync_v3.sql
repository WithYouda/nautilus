-- Opt-in Sync V3 metadata; independent of main 001-010 and learning 011+.
-- Payloads and recovery plans are authenticated ciphertext, never raw snapshots.
CREATE TABLE sync_identity (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    workspace_id TEXT NOT NULL, actor_id TEXT NOT NULL,
    device_id TEXT NOT NULL, partition TEXT NOT NULL CHECK (partition IN ('main','learning','control')),
    next_seq INTEGER NOT NULL DEFAULT 1 CHECK (next_seq BETWEEN 1 AND 9007199254740991)
);
CREATE TABLE sync_group (
    group_id TEXT PRIMARY KEY, plan_digest TEXT NOT NULL,
    plan_cipher BLOB NOT NULL, state TEXT NOT NULL CHECK (state IN ('planned','published'))
);
CREATE TABLE sync_journal (
    actor_id TEXT NOT NULL, partition TEXT NOT NULL, seq INTEGER NOT NULL CHECK (seq>0),
    group_id TEXT NOT NULL, revision_id TEXT NOT NULL, change_digest TEXT NOT NULL,
    change_cipher BLOB NOT NULL, published INTEGER NOT NULL DEFAULT 0 CHECK (published IN (0,1)),
    PRIMARY KEY(actor_id,partition,seq)
);
CREATE INDEX sync_journal_group ON sync_journal(group_id);
CREATE TABLE sync_revision (
    revision_id TEXT PRIMARY KEY, kind TEXT NOT NULL, object_id TEXT NOT NULL,
    revision_cipher BLOB NOT NULL
);
CREATE INDEX sync_revision_object ON sync_revision(kind,object_id);
CREATE TABLE sync_head (
    kind TEXT NOT NULL, object_id TEXT NOT NULL, revision_id TEXT NOT NULL REFERENCES sync_revision(revision_id),
    PRIMARY KEY(kind,object_id,revision_id)
);
CREATE TABLE sync_payload (
    sha256 TEXT PRIMARY KEY, byte_length INTEGER NOT NULL, codec TEXT NOT NULL,
    content_cipher BLOB NOT NULL
);
-- Staging retains typed provenance even if the process exits before plan commit.
-- This is also a purge lookup; no orphan ciphertext may outlive its last use.
CREATE TABLE sync_payload_use (
    group_id TEXT NOT NULL, sha256 TEXT NOT NULL REFERENCES sync_payload(sha256),
    revision_id TEXT NOT NULL, revision_cipher BLOB NOT NULL,
    finalized INTEGER NOT NULL DEFAULT 0 CHECK(finalized IN (0,1)),
    PRIMARY KEY(group_id,sha256,revision_id)
);
CREATE INDEX sync_payload_use_hash ON sync_payload_use(sha256);
CREATE INDEX sync_payload_use_staging ON sync_payload_use(finalized,group_id);
CREATE TABLE sync_apply_marker (
    group_id TEXT PRIMARY KEY, plan_digest TEXT NOT NULL
);
CREATE TABLE sync_inbox (
    actor_id TEXT NOT NULL, partition TEXT NOT NULL, seq INTEGER NOT NULL CHECK(seq>0),
    change_digest TEXT NOT NULL, change_cipher BLOB NOT NULL,
    applied INTEGER NOT NULL DEFAULT 0 CHECK(applied IN (0,1)),
    PRIMARY KEY(actor_id,partition,seq)
);
CREATE TABLE sync_cursor (
    actor_id TEXT NOT NULL, partition TEXT NOT NULL,
    received INTEGER NOT NULL DEFAULT 0, applied INTEGER NOT NULL DEFAULT 0,
    quarantined INTEGER NOT NULL DEFAULT 0 CHECK(quarantined IN (0,1)),
    PRIMARY KEY(actor_id,partition), CHECK(applied<=received)
);
CREATE TABLE sync_sparse_range (
    actor_id TEXT NOT NULL, partition TEXT NOT NULL, phase TEXT NOT NULL CHECK(phase IN ('received','applied')),
    first_seq INTEGER NOT NULL CHECK(first_seq>0), last_seq INTEGER NOT NULL CHECK(last_seq>=first_seq),
    PRIMARY KEY(actor_id,partition,phase,first_seq)
);

-- Device-local execution state. These rows grant no model/tool authority and
-- must never be imported as an instruction to resume work on another device.
CREATE TABLE learning_harness_run (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    id TEXT NOT NULL,
    scope_kind TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    configuration_hash TEXT NOT NULL,
    source_refs_json TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued'
        CHECK(state IN ('queued','running','interrupted','succeeded','failed','canceled','purged')),
    header_json TEXT,
    inherited_event_count INTEGER NOT NULL DEFAULT 0 CHECK(inherited_event_count >= 0),
    core_event_count INTEGER NOT NULL DEFAULT 0 CHECK(core_event_count >= 0),
    model_event_count INTEGER NOT NULL DEFAULT 0 CHECK(model_event_count >= 0),
    epoch INTEGER NOT NULL DEFAULT 0 CHECK(epoch >= 0),
    writer_host TEXT,
    writer_token TEXT,
    host_state_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(owner_id, id)
);

CREATE INDEX learning_harness_scope ON learning_harness_run(owner_id, scope_kind, scope_id);

CREATE TABLE learning_harness_event (
    owner_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    stream TEXT NOT NULL CHECK(stream IN ('core','model')),
    seq INTEGER NOT NULL CHECK(seq >= 0),
    payload_json TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    PRIMARY KEY(owner_id, run_id, stream, seq),
    FOREIGN KEY(owner_id, run_id) REFERENCES learning_harness_run(owner_id, id) ON DELETE CASCADE
);

CREATE TRIGGER learning_harness_event_no_update
BEFORE UPDATE ON learning_harness_event
BEGIN SELECT RAISE(ABORT, 'harness events are immutable'); END;

CREATE TABLE learning_harness_effect (
    owner_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    operation_key TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    arguments_hash TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('started','applied','unknown')),
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(owner_id, run_id, operation_key),
    FOREIGN KEY(owner_id, run_id) REFERENCES learning_harness_run(owner_id, id) ON DELETE CASCADE
);

-- A fact's event ID distinguishes parallel branches with the same local version.
-- Database._migrate disables foreign keys outside this transaction and validates
-- all dependent rows before committing the rebuild.
CREATE TEMP TABLE learning_event_sequence_054 (seq INTEGER NOT NULL);
INSERT INTO learning_event_sequence_054 SELECT seq FROM sqlite_sequence WHERE name='learning_event';

CREATE TABLE learning_event_054 (
    position INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    aggregate_version INTEGER NOT NULL CHECK(aggregate_version > 0),
    event_type TEXT NOT NULL,
    event_version INTEGER NOT NULL CHECK(event_version > 0),
    command_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('user', 'agent', 'system')),
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND json_type(payload_json) = 'object'),
    metadata_json TEXT NOT NULL CHECK(json_valid(metadata_json) AND json_type(metadata_json) = 'object'),
    projection_version INTEGER NOT NULL CHECK(projection_version > 0),
    privacy TEXT NOT NULL CHECK(privacy IN ('metadata', 'private')),
    event_hash TEXT NOT NULL CHECK(length(event_hash) = 64),
    previous_hash TEXT,
    UNIQUE(owner_id, event_id),
    FOREIGN KEY(owner_id, command_id, actor_id, idempotency_key)
        REFERENCES learning_command(owner_id, id, actor_id, idempotency_key)
);
INSERT INTO learning_event_054 SELECT * FROM learning_event;
DROP TABLE learning_event;
ALTER TABLE learning_event_054 RENAME TO learning_event;
UPDATE sqlite_sequence SET seq=MAX(seq, COALESCE((SELECT seq FROM learning_event_sequence_054), 0))
    WHERE name='learning_event';
DROP TABLE learning_event_sequence_054;
CREATE TRIGGER learning_event_no_update BEFORE UPDATE ON learning_event
BEGIN SELECT RAISE(ABORT, 'event is append only'); END;
CREATE TRIGGER learning_event_no_delete BEFORE DELETE ON learning_event
BEGIN SELECT RAISE(ABORT, 'event is append only'); END;

CREATE TABLE learning_raw_artifact_054 (
    artifact_id TEXT NOT NULL,
    content_version INTEGER NOT NULL CHECK(content_version > 0),
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    session_id TEXT NOT NULL,
    fact_event_id TEXT NOT NULL,
    content TEXT,
    content_hash TEXT,
    privacy TEXT NOT NULL CHECK(privacy = 'private'),
    created_at TEXT NOT NULL,
    purged_at TEXT,
    PRIMARY KEY(artifact_id, content_version, fact_event_id),
    UNIQUE(owner_id, artifact_id, content_version, fact_event_id),
    CHECK((purged_at IS NULL AND content IS NOT NULL AND length(content) > 0
           AND content_hash IS NOT NULL AND length(content_hash) = 64)
        OR (purged_at IS NOT NULL AND content IS NULL AND content_hash IS NULL)),
    FOREIGN KEY(owner_id, session_id) REFERENCES learning_session(owner_id, id),
    FOREIGN KEY(owner_id, fact_event_id) REFERENCES learning_event(owner_id, event_id)
);
INSERT INTO learning_raw_artifact_054 SELECT * FROM learning_raw_artifact;

-- An absent or ambiguous legacy source must abort instead of losing a current row.
CREATE TEMP TABLE learning_artifact_source_check_054 (matches INTEGER NOT NULL CHECK(matches=1));
INSERT INTO learning_artifact_source_check_054
    SELECT COUNT(raw.fact_event_id) FROM learning_artifact AS current
    LEFT JOIN learning_raw_artifact AS raw ON raw.owner_id=current.owner_id
      AND raw.artifact_id=current.id AND raw.content_version=current.content_version
    GROUP BY current.owner_id, current.id;
DROP TABLE learning_artifact_source_check_054;
CREATE TABLE learning_artifact_054 (
    id TEXT PRIMARY KEY NOT NULL,
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    content_version INTEGER NOT NULL CHECK(content_version > 0),
    visibility TEXT NOT NULL CHECK(visibility IN ('visible', 'soft_deleted', 'purged')),
    evidence_status TEXT NOT NULL CHECK(evidence_status IN ('eligible', 'withdrawn', 'invalidated')),
    version INTEGER NOT NULL CHECK(version > 0),
    fact_event_id TEXT NOT NULL,
    UNIQUE(owner_id, id),
    FOREIGN KEY(owner_id, id, content_version, fact_event_id)
        REFERENCES learning_raw_artifact(owner_id, artifact_id, content_version, fact_event_id)
);
INSERT INTO learning_artifact_054
    SELECT current.*, raw.fact_event_id FROM learning_artifact AS current
    JOIN learning_raw_artifact AS raw ON raw.owner_id=current.owner_id
      AND raw.artifact_id=current.id AND raw.content_version=current.content_version;
DROP TABLE learning_artifact;
DROP TABLE learning_raw_artifact;
ALTER TABLE learning_raw_artifact_054 RENAME TO learning_raw_artifact;
ALTER TABLE learning_artifact_054 RENAME TO learning_artifact;
CREATE TRIGGER learning_raw_artifact_immutable BEFORE UPDATE ON learning_raw_artifact
WHEN NOT (
    OLD.purged_at IS NULL AND NEW.purged_at IS NOT NULL
    AND NEW.content IS NULL AND NEW.content_hash IS NULL
    AND NEW.artifact_id = OLD.artifact_id AND NEW.content_version = OLD.content_version
    AND NEW.owner_id = OLD.owner_id AND NEW.session_id = OLD.session_id
    AND NEW.fact_event_id = OLD.fact_event_id AND NEW.privacy = OLD.privacy AND NEW.created_at = OLD.created_at
)
BEGIN SELECT RAISE(ABORT, 'artifact content is immutable'); END;
CREATE TRIGGER learning_raw_artifact_no_delete BEFORE DELETE ON learning_raw_artifact
BEGIN SELECT RAISE(ABORT, 'artifact history cannot be deleted'); END;
CREATE TRIGGER learning_delayed_source_erased AFTER UPDATE OF purged_at ON learning_raw_artifact
WHEN NEW.purged_at IS NOT NULL
BEGIN
 UPDATE learning_delayed_follow_up SET purged_at=NEW.purged_at
 WHERE owner_id=NEW.owner_id AND source_artifact_id=NEW.artifact_id;
END;

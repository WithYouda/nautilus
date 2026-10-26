-- Local branch selection is a projection. Existing immutable event facts and hashes
-- remain unchanged; a conflicting legacy version must stop the upgrade.
CREATE UNIQUE INDEX learning_event_branch_identity
    ON learning_event(owner_id,aggregate_type,aggregate_id,aggregate_version,event_id);
CREATE TABLE learning_event_selection (
    owner_id TEXT NOT NULL,
    aggregate_type TEXT NOT NULL,
    aggregate_id TEXT NOT NULL,
    aggregate_version INTEGER NOT NULL CHECK(aggregate_version>0),
    event_id TEXT NOT NULL,
    PRIMARY KEY(owner_id,aggregate_type,aggregate_id,aggregate_version),
    UNIQUE(owner_id,event_id),
    FOREIGN KEY(owner_id,aggregate_type,aggregate_id,aggregate_version,event_id)
        REFERENCES learning_event(owner_id,aggregate_type,aggregate_id,aggregate_version,event_id)
);
INSERT INTO learning_event_selection
    SELECT owner_id,aggregate_type,aggregate_id,aggregate_version,event_id FROM learning_event;


CREATE TABLE learning_plan_private_056 (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    kind TEXT NOT NULL CHECK(kind IN ('plan','module')),
    object_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0),
    event_id TEXT NOT NULL REFERENCES learning_event(event_id),
    content_json TEXT CHECK(content_json IS NULL OR json_valid(content_json)),
    content_hash TEXT,
    purged_at TEXT,
    PRIMARY KEY(owner_id,kind,object_id,revision,event_id)
);

INSERT INTO learning_plan_private_056 SELECT * FROM learning_plan_private;

DROP TABLE learning_plan_private;

ALTER TABLE learning_plan_private_056 RENAME TO learning_plan_private;

CREATE TABLE learning_coach_private_056 (
 owner_id TEXT NOT NULL, run_id TEXT NOT NULL, revision INTEGER NOT NULL, event_id TEXT NOT NULL,
 content_json TEXT, content_hash TEXT, purged_at TEXT,
 PRIMARY KEY(owner_id,run_id,revision,event_id)
);

INSERT INTO learning_coach_private_056 SELECT * FROM learning_coach_private;

DROP TABLE learning_coach_private;

ALTER TABLE learning_coach_private_056 RENAME TO learning_coach_private;

CREATE TABLE learning_outcome_relation_history_056 (
    owner_id TEXT NOT NULL,
    relation_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    source_outcome_id TEXT NOT NULL,
    target_outcome_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    candidate_id TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES learning_event(event_id),
    PRIMARY KEY(owner_id,relation_id,revision,event_id)
);

INSERT INTO learning_outcome_relation_history_056 SELECT * FROM learning_outcome_relation_history;

DROP TABLE learning_outcome_relation_history;

ALTER TABLE learning_outcome_relation_history_056 RENAME TO learning_outcome_relation_history;

CREATE TABLE learning_session_feedback_history_056 (
 owner_id TEXT NOT NULL, session_id TEXT NOT NULL, revision INTEGER NOT NULL,
 data_json TEXT NOT NULL CHECK(json_valid(data_json)), event_id TEXT NOT NULL REFERENCES learning_event(event_id),
 created_at TEXT NOT NULL, PRIMARY KEY(owner_id,session_id,revision,event_id)
);

INSERT INTO learning_session_feedback_history_056 SELECT * FROM learning_session_feedback_history;

DROP TABLE learning_session_feedback_history;

ALTER TABLE learning_session_feedback_history_056 RENAME TO learning_session_feedback_history;

-- Path versions already reference a private row; preserve that relationship with
-- its event identity instead of retaining the old, branch-blocking uniqueness.

CREATE TABLE learning_path_private_056 (
    owner_id TEXT NOT NULL,
    object_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    event_id TEXT NOT NULL REFERENCES learning_event(event_id),
    content_json TEXT CHECK(content_json IS NULL OR json_valid(content_json)),
    content_hash TEXT,
    purged_at TEXT,
    PRIMARY KEY(owner_id,object_id,revision,event_id)
);

INSERT INTO learning_path_private_056 SELECT * FROM learning_path_private;

CREATE TABLE learning_path_version_056 (
    id TEXT PRIMARY KEY NOT NULL,
    owner_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    route_id TEXT NOT NULL,
    previous_version_id TEXT,
    parent_version_id TEXT,
    branch_node_id TEXT,
    data_json TEXT NOT NULL CHECK(json_valid(data_json)),
    private_object_id TEXT NOT NULL,
    private_revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    purged_at TEXT,
    private_event_id TEXT NOT NULL,
    UNIQUE(owner_id,id),
    FOREIGN KEY(owner_id,plan_id) REFERENCES learning_plan(owner_id,id),
    FOREIGN KEY(owner_id,private_object_id,private_revision,private_event_id)
        REFERENCES learning_path_private(owner_id,object_id,revision,event_id)
);

INSERT INTO learning_path_version_056
    SELECT version.*, (SELECT private.event_id FROM learning_path_private AS private
        WHERE private.owner_id=version.owner_id AND private.object_id=version.private_object_id
          AND private.revision=version.private_revision)
    FROM learning_path_version AS version;

DROP TABLE learning_path_version;

DROP TABLE learning_path_private;

ALTER TABLE learning_path_private_056 RENAME TO learning_path_private;

ALTER TABLE learning_path_version_056 RENAME TO learning_path_version;

CREATE INDEX learning_path_version_plan ON learning_path_version(owner_id,plan_id,created_at);

CREATE TABLE learning_commitment_private_056 (
 owner_id TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('draft','run','feedback')),
 object_id TEXT NOT NULL, revision INTEGER NOT NULL, event_id TEXT NOT NULL REFERENCES learning_event(event_id),
 content_json TEXT CHECK(content_json IS NULL OR json_valid(content_json)), content_hash TEXT, purged_at TEXT,
 PRIMARY KEY(owner_id,kind,object_id,revision,event_id)
);

INSERT INTO learning_commitment_private_056 SELECT * FROM learning_commitment_private;

CREATE TABLE learning_commitment_source_056 (
 owner_id TEXT NOT NULL, kind TEXT NOT NULL, object_id TEXT NOT NULL, revision INTEGER NOT NULL,
 source_kind TEXT NOT NULL, source_id TEXT NOT NULL, source_revision INTEGER NOT NULL,
 private_event_id TEXT NOT NULL,
 PRIMARY KEY(owner_id,kind,object_id,revision,source_kind,source_id,source_revision,private_event_id),
 FOREIGN KEY(owner_id,kind,object_id,revision,private_event_id) REFERENCES learning_commitment_private(owner_id,kind,object_id,revision,event_id)
);

INSERT INTO learning_commitment_source_056
    SELECT source.*, (SELECT private.event_id FROM learning_commitment_private AS private
        WHERE private.owner_id=source.owner_id AND private.kind=source.kind
          AND private.object_id=source.object_id AND private.revision=source.revision)
    FROM learning_commitment_source AS source;

DROP TABLE learning_commitment_source;

DROP TABLE learning_commitment_private;

ALTER TABLE learning_commitment_private_056 RENAME TO learning_commitment_private;

ALTER TABLE learning_commitment_source_056 RENAME TO learning_commitment_source;

CREATE INDEX learning_commitment_source_lookup ON learning_commitment_source(owner_id,source_kind,source_id);

-- Graph originals predate an explicit event column. Use only their real event
-- declarations, including the candidate ID in run_finished's candidate array.
CREATE TEMP TABLE learning_graph_private_event_056 (
    owner_id TEXT NOT NULL, kind TEXT NOT NULL, object_id TEXT NOT NULL,
    revision INTEGER NOT NULL, event_id TEXT NOT NULL
);
INSERT INTO learning_graph_private_event_056
    SELECT private.owner_id,private.kind,private.object_id,private.revision,event.event_id
    FROM learning_graph_private AS private JOIN learning_event AS event
      ON event.owner_id=private.owner_id AND event.aggregate_type='outcome_relation'
     AND event.aggregate_id=private.object_id AND event.aggregate_version=private.revision
     AND json_extract(event.payload_json,'$.id')=private.object_id
    WHERE private.kind='relation' AND event.event_type IN ('graph.relation_created','graph.relation_revised');
INSERT INTO learning_graph_private_event_056
    SELECT private.owner_id,private.kind,private.object_id,private.revision,event.event_id
    FROM learning_graph_private AS private JOIN learning_event AS event
      ON event.owner_id=private.owner_id AND event.aggregate_type='graph_run'
     AND event.aggregate_id=private.object_id AND event.aggregate_version=1
     AND json_extract(event.payload_json,'$.id')=private.object_id
    WHERE private.kind='run' AND private.revision=1 AND event.event_type='graph.run_started';
INSERT INTO learning_graph_private_event_056
    SELECT private.owner_id,private.kind,private.object_id,private.revision,event.event_id
    FROM learning_graph_private AS private JOIN learning_event AS event
      ON event.owner_id=private.owner_id AND event.aggregate_type='graph_run'
     AND json_extract(event.payload_json,'$.id')=event.aggregate_id
    JOIN json_each(event.payload_json,'$.candidates') AS candidate
      ON json_extract(candidate.value,'$.id')=private.object_id
    WHERE private.kind='candidate' AND private.revision=1 AND event.event_type='graph.run_finished';
CREATE TEMP TABLE learning_graph_source_check_056 (matches INTEGER NOT NULL CHECK(matches=1));
INSERT INTO learning_graph_source_check_056
    SELECT COUNT(source.event_id) FROM learning_graph_private AS private
    LEFT JOIN learning_graph_private_event_056 AS source
      ON source.owner_id=private.owner_id AND source.kind=private.kind
     AND source.object_id=private.object_id AND source.revision=private.revision
    GROUP BY private.owner_id,private.kind,private.object_id,private.revision;
DROP TABLE learning_graph_source_check_056;


CREATE TABLE learning_graph_private_056 (
    owner_id TEXT NOT NULL REFERENCES local_identity(id),
    kind TEXT NOT NULL CHECK(kind IN ('relation','run','candidate')),
    object_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    content_json TEXT CHECK(content_json IS NULL OR json_valid(content_json)),
    content_hash TEXT,
    purged_at TEXT,
    event_id TEXT NOT NULL,
    PRIMARY KEY(owner_id,kind,object_id,revision,event_id),
    FOREIGN KEY(owner_id,event_id) REFERENCES learning_event(owner_id,event_id)
);

INSERT INTO learning_graph_private_056
    SELECT private.*, source.event_id FROM learning_graph_private AS private
    JOIN learning_graph_private_event_056 AS source ON source.owner_id=private.owner_id
      AND source.kind=private.kind AND source.object_id=private.object_id AND source.revision=private.revision;

CREATE TABLE learning_graph_source_056 (
    owner_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    object_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_version INTEGER NOT NULL,
    private_event_id TEXT NOT NULL,
    PRIMARY KEY(owner_id,kind,object_id,revision,source_kind,source_id,source_version,private_event_id),
    FOREIGN KEY(owner_id,kind,object_id,revision,private_event_id) REFERENCES learning_graph_private(owner_id,kind,object_id,revision,event_id)
);

INSERT INTO learning_graph_source_056
    SELECT source.*, (SELECT private.event_id FROM learning_graph_private_056 AS private
        WHERE private.owner_id=source.owner_id AND private.kind=source.kind
          AND private.object_id=source.object_id AND private.revision=source.revision)
    FROM learning_graph_source AS source;

DROP TABLE learning_graph_source;

DROP TABLE learning_graph_private;

ALTER TABLE learning_graph_private_056 RENAME TO learning_graph_private;

ALTER TABLE learning_graph_source_056 RENAME TO learning_graph_source;

CREATE INDEX learning_graph_source_lookup ON learning_graph_source(owner_id,source_kind,source_id);

DROP TABLE learning_graph_private_event_056;

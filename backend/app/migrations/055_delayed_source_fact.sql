-- Pin each historical follow-up to its actual source fact. A numeric legacy
-- version must have exactly one raw source; choosing a current branch is unsafe.
CREATE TEMP TABLE learning_delayed_source_check_055 (matches INTEGER NOT NULL CHECK(matches=1));
INSERT INTO learning_delayed_source_check_055
    SELECT COUNT(raw.fact_event_id) FROM learning_delayed_follow_up AS follow_up
    LEFT JOIN learning_raw_artifact AS raw ON raw.owner_id=follow_up.owner_id
      AND raw.artifact_id=follow_up.source_artifact_id
      AND raw.content_version=follow_up.source_content_version
    GROUP BY follow_up.owner_id, follow_up.id;
DROP TABLE learning_delayed_source_check_055;

CREATE TABLE learning_delayed_follow_up_055 (
 id TEXT PRIMARY KEY NOT NULL,
 owner_id TEXT NOT NULL,
 outcome_id TEXT NOT NULL,
 delegation_id TEXT NOT NULL,
 source_artifact_id TEXT NOT NULL,
 source_content_version INTEGER NOT NULL,
 source_criterion_id TEXT,
 standard_id TEXT NOT NULL,
 standard_snapshot_json TEXT,
 request_key TEXT NOT NULL,
 request_fingerprint TEXT,
 status TEXT NOT NULL CHECK(status IN ('initial','scheduled','started','completed','skipped','purged')),
 due_at TEXT,
 timezone TEXT,
 arranged_at TEXT,
 started_at TEXT,
 history_json TEXT,
 created_at TEXT NOT NULL,
 purged_at TEXT,
 source_fact_event_id TEXT NOT NULL,
 UNIQUE(owner_id,id),
 UNIQUE(owner_id,request_key),
 UNIQUE(owner_id,outcome_id,standard_id),
 FOREIGN KEY(owner_id,outcome_id) REFERENCES learning_outcome(owner_id,id),
 FOREIGN KEY(owner_id,delegation_id) REFERENCES learning_delegation(owner_id,id),
 FOREIGN KEY(owner_id,source_artifact_id) REFERENCES learning_artifact(owner_id,id),
 FOREIGN KEY(owner_id,source_artifact_id,source_content_version,source_fact_event_id)
   REFERENCES learning_raw_artifact(owner_id,artifact_id,content_version,fact_event_id)
);
INSERT INTO learning_delayed_follow_up_055
    SELECT follow_up.*, raw.fact_event_id FROM learning_delayed_follow_up AS follow_up
    JOIN learning_raw_artifact AS raw ON raw.owner_id=follow_up.owner_id
      AND raw.artifact_id=follow_up.source_artifact_id
      AND raw.content_version=follow_up.source_content_version;
DROP TRIGGER learning_delayed_source_erased;
DROP TABLE learning_delayed_follow_up;
ALTER TABLE learning_delayed_follow_up_055 RENAME TO learning_delayed_follow_up;
CREATE INDEX learning_delayed_due ON learning_delayed_follow_up(owner_id,status,due_at);
CREATE TRIGGER learning_delayed_source_erased AFTER UPDATE OF purged_at ON learning_raw_artifact
WHEN NEW.purged_at IS NOT NULL
BEGIN
 UPDATE learning_delayed_follow_up SET purged_at=NEW.purged_at
 WHERE owner_id=NEW.owner_id AND source_artifact_id=NEW.artifact_id;
END;
CREATE TRIGGER learning_delayed_erased AFTER UPDATE OF purged_at ON learning_delayed_follow_up
WHEN NEW.purged_at IS NOT NULL
BEGIN
 UPDATE learning_delayed_follow_up SET status='purged',standard_snapshot_json=NULL,request_fingerprint=NULL,
 history_json=NULL,due_at=NULL,timezone=NULL,arranged_at=NULL,started_at=NULL WHERE id=NEW.id;
 UPDATE learning_delayed_attempt SET answers_json=NULL,user_report=NULL,condition_json=NULL,submit_fingerprint=NULL,
 result_json=NULL,check_status='not_checked',purged_at=NEW.purged_at WHERE owner_id=NEW.owner_id AND follow_up_id=NEW.id;
 UPDATE learning_delayed_view SET provided_at=NULL,displayed_at=NULL,after_arranging=NULL,purged_at=NEW.purged_at
 WHERE owner_id=NEW.owner_id AND follow_up_id=NEW.id;
END;

-- Historical remote reminders never become local dispatch work. Keep rowids
-- stable because the public history cursor uses them, including legacy rows.
CREATE TABLE learning_coach_reminder_v52 (
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES local_identity(id),
 occurrence_key TEXT NOT NULL, stage TEXT NOT NULL, revision INTEGER NOT NULL,
 status TEXT NOT NULL, scheduled_at TEXT NOT NULL, dispatched_at TEXT,
 source_json TEXT NOT NULL, source_revision TEXT NOT NULL,
 settings_revision INTEGER NOT NULL, reason TEXT, created_at TEXT NOT NULL,
 execution_device_id TEXT NOT NULL DEFAULT '',
 UNIQUE(owner_id,execution_device_id,occurrence_key,stage)
);
INSERT INTO learning_coach_reminder_v52
 (rowid,id,owner_id,occurrence_key,stage,revision,status,scheduled_at,dispatched_at,
  source_json,source_revision,settings_revision,reason,created_at)
 SELECT rowid,id,owner_id,occurrence_key,stage,revision,status,scheduled_at,dispatched_at,
  source_json,source_revision,settings_revision,reason,created_at
 FROM learning_coach_reminder;
DROP TABLE learning_coach_reminder;
ALTER TABLE learning_coach_reminder_v52 RENAME TO learning_coach_reminder;
CREATE INDEX learning_coach_reminder_owner ON learning_coach_reminder(owner_id,scheduled_at);

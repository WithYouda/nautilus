-- Empty ownership marks existing/local execution. Nonempty device IDs retain
-- remote running history without creating local work or consuming local slots.
ALTER TABLE learning_coach_run ADD COLUMN execution_device_id TEXT NOT NULL DEFAULT '';
ALTER TABLE learning_commitment_run ADD COLUMN execution_device_id TEXT NOT NULL DEFAULT '';
ALTER TABLE learning_graph_run ADD COLUMN execution_device_id TEXT NOT NULL DEFAULT '';
ALTER TABLE learning_session ADD COLUMN execution_device_id TEXT NOT NULL DEFAULT '';
DROP INDEX learning_one_running_session;
CREATE UNIQUE INDEX learning_one_running_session ON learning_session(owner_id,execution_device_id)
WHERE status='running';
DROP INDEX learning_coach_one_active;
CREATE UNIQUE INDEX learning_coach_one_active ON learning_coach_run(owner_id,execution_device_id)
WHERE status IN ('queued','running');

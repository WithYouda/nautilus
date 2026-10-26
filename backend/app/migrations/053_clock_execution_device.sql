-- Remote clock facts never become this device's active stopwatch.
ALTER TABLE study_clock_period ADD COLUMN execution_device_id TEXT NOT NULL DEFAULT '';
DROP INDEX study_clock_one_open;
CREATE UNIQUE INDEX study_clock_one_open ON study_clock_period(owner_id,execution_device_id) WHERE status != 'finished';

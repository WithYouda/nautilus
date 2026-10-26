-- Confirmed remote timer snapshots never consume a local active study slot.
CREATE TABLE sync_legacy_active_timer (
    owner_id TEXT NOT NULL,
    session_id TEXT PRIMARY KEY,
    source_device_id TEXT NOT NULL CHECK(length(source_device_id)>0),
    snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json))
);
CREATE INDEX sync_legacy_active_timer_owner ON sync_legacy_active_timer(owner_id,source_device_id);
-- Provenance survives removal of the active mirror on terminal reception.
CREATE TABLE sync_legacy_session_origin (
    owner_id TEXT NOT NULL,
    session_id TEXT PRIMARY KEY,
    source_device_id TEXT NOT NULL CHECK(length(source_device_id)>0)
);

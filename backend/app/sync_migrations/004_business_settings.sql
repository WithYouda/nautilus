-- Only portable business values enter this table, encrypted with the local key.
CREATE TABLE sync_business_setting (
    owner_id TEXT NOT NULL, family TEXT NOT NULL, content_cipher BLOB NOT NULL,
    PRIMARY KEY(owner_id,family)
);
-- The prepared file stays in CredentialStore's protected directory. No API key
-- or whole credential document is stored in SQLite or in a wire payload.
CREATE TABLE sync_settings_file_plan (
    token TEXT PRIMARY KEY, previous_sha256 TEXT NOT NULL, next_sha256 TEXT NOT NULL
);

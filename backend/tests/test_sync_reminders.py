"""Reminder preference boundaries in disposable learning stores; no scheduler."""
from copy import deepcopy
from types import MethodType, SimpleNamespace

import hashlib
import pytest
from cryptography.fernet import Fernet

from app.coach_reminders import ReminderSettings
from app.learning_storage import open_learning_database
from app.sync_canonical import encode, parse
from app.sync_capture import CaptureRuntime
from app.sync_reminders import PREFERENCE_FIELDS, capture, project, required_blobs, validate_payload
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore


OWNER = "local-owner"
PORTABLE = "workspace-owner"
BEFORE = "2026-10-25T08:00:00Z"
APPLIED = "2026-10-25T10:00:00Z"
LATER = "2026-10-25T11:00:00Z"


@pytest.fixture
def database(tmp_path):
    database = open_learning_database(tmp_path / "synthetic-reminders.sqlite3")
    for owner in (OWNER, "other-owner"):
        database.connection.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)",
                                    (owner, owner + "-device", "Synthetic", "UTC", BEFORE, BEFORE))
    try:
        yield database
    finally:
        database.connection.close()


def recorder(database):
    store = SyncStore(database, PayloadCipher(Fernet.generate_key()), workspace_id="synthetic-workspace",
                      actor_id="synthetic-actor", device_id="synthetic-device", partition="learning")
    result = SimpleNamespace(stores={"learning": store}, owner_mapping={OWNER: PORTABLE},
                             workspace="synthetic-workspace", device="synthetic-device",
                             check_revision=lambda *_: None)
    result._record = MethodType(CaptureRuntime._record, result)
    return result


def preferences(**changes):
    defaults = ReminderSettings().model_dump(mode="json")
    return {key: defaults[key] for key in PREFERENCE_FIELDS} | changes


def payload(**changes):
    return dict(owner_id=PORTABLE, id=PORTABLE,
                settings=preferences(study_times=[dict(id="morning", weekdays=[1, 3, 5], time="09:30")], **changes))


def revision(body):
    raw = encode(body)
    return dict(workspace_id="synthetic-workspace", kind="reminder_preferences", object_id=body["id"],
                schema_version=1, operation="put", parents=[], refs=[], lineage=[],
                origin_device_id="remote-device", created_at=None,
                payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"))


def store_settings(database, settings, *, local_revision=5, activated_at=BEFORE, owner=OWNER):
    values = ReminderSettings().model_dump(mode="json") | settings
    if activated_at is not None:
        values["activated_at"] = activated_at
    with database.transaction() as connection:
        connection.execute("""INSERT INTO learning_coach_reminder_settings VALUES (?,?,?,?)
            ON CONFLICT(owner_id) DO UPDATE SET revision=excluded.revision,
            settings_json=excluded.settings_json,updated_at=excluded.updated_at""",
            (owner, local_revision, encode(values).decode(), BEFORE))


def settings_row(database, owner=OWNER):
    row = database.fetchone("SELECT * FROM learning_coach_reminder_settings WHERE owner_id=?", (owner,))
    return None if row is None else dict(row) | dict(settings=parse(row["settings_json"].encode()))


def no_blob(_):
    pytest.fail("Reminder preferences must not read blobs")


def apply(database, body, *, owner=OWNER, applied_at=APPLIED):
    # The host owns this metadata table; the isolated adapter fixture supplies
    # only its agreed schema without invoking a scheduler or service runtime.
    database.connection.execute("CREATE TABLE IF NOT EXISTS sync_reminder_fence (owner_id TEXT PRIMARY KEY,not_before TEXT)")
    with database.transaction() as connection:
        project(connection, revision(body), body, owner, no_blob, applied_at=applied_at)


def operational_snapshot(database):
    return {table: [tuple(row) for row in database.fetchall("SELECT * FROM " + table + " ORDER BY 1")]
            for table in ("learning_coach_reminder", "learning_coach_request", "learning_coach_reminder_budget")}


def seed_operational_history(database):
    with database.transaction() as connection:
        connection.execute("""INSERT INTO learning_coach_request VALUES
            (?,'dispatch','existing-request','fingerprint','existing-reminder',?)""", (OWNER, BEFORE))
        connection.execute("INSERT INTO learning_coach_reminder_budget VALUES (?,?,?,2)", (OWNER, BEFORE, LATER))
        connection.execute("""INSERT INTO learning_coach_reminder VALUES
            ('existing-reminder',?,'occurrence','initial',4,'dispatched',?,?, '{}','source-revision',5,NULL,?)""",
            (OWNER, BEFORE, BEFORE, BEFORE))


def test_capture_filters_device_settings_and_local_tokens_then_ignores_local_only_edits(database):
    runtime = recorder(database)
    store_settings(database, payload()["settings"] | dict(enabled=True, browser_enabled=True), local_revision=999)
    with database.transaction() as connection:
        saved = capture(runtime, connection, "initial-group", OWNER)
    change, blobs = saved
    value = change["revision"]
    assert (value["kind"], change["partition"], value["object_id"], value["created_at"]) == ("reminder_preferences", "learning", PORTABLE, BEFORE)
    assert value["refs"] == value["lineage"] == []
    encrypted = database.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (value["payload"]["sha256"],))[0]
    exported = parse(runtime.stores["learning"].cipher.open(encrypted))
    assert exported == payload()
    assert required_blobs(value, exported) == []
    assert blobs == [value["payload"]]
    store_settings(database, payload()["settings"] | dict(enabled=False, browser_enabled=False), local_revision=1000, activated_at=LATER)
    with database.transaction() as connection:
        assert capture(runtime, connection, "local-only-group", OWNER) is None
    assert database.fetchone("SELECT count(*) FROM sync_journal")[0] == 1
    store_settings(database, payload()["settings"] | dict(followup_delay_minutes=45), local_revision=1001)
    with database.transaction() as connection:
        later = capture(runtime, connection, "business-change-group", OWNER)
    assert later[0]["revision"]["parents"] == [change["revision_id"]]


def test_remote_preferences_preserve_activation_history_and_local_optimistic_token(database):
    store_settings(database, dict(enabled=True, browser_enabled=True), local_revision=91)
    seed_operational_history(database)
    before = operational_snapshot(database)
    body = payload(timezone="Asia/Shanghai", followup_delay_minutes=60)
    apply(database, body)
    row = settings_row(database)
    assert row["owner_id"] == OWNER and row["revision"] == 92 and row["updated_at"] == APPLIED
    assert row["settings"]["enabled"] is True and row["settings"]["browser_enabled"] is True
    assert row["settings"]["activated_at"] == BEFORE
    assert {key: row["settings"][key] for key in PREFERENCE_FIELDS} == body["settings"]
    assert database.fetchone("SELECT not_before FROM sync_reminder_fence WHERE owner_id=?", (OWNER,))[0] == APPLIED
    assert operational_snapshot(database) == before
    assert settings_row(database, PORTABLE) is None
    total_changes = database.connection.total_changes
    apply(database, body, applied_at=LATER)
    assert database.connection.total_changes == total_changes
    assert settings_row(database) == row
    assert operational_snapshot(database) == before


def test_first_remote_preferences_stay_disabled_and_create_no_execution_records(database):
    apply(database, payload())
    row = settings_row(database)
    assert row["revision"] == 1 and row["updated_at"] == APPLIED
    assert row["settings"]["enabled"] is False and row["settings"]["browser_enabled"] is False
    assert row["settings"]["activated_at"] == APPLIED
    assert all(not rows for rows in operational_snapshot(database).values())
    assert database.fetchall("PRAGMA foreign_key_check") == []


def test_fence_compares_actual_instants_and_never_regresses_with_device_clock(database):
    apply(database, payload())
    with database.transaction() as connection:
        # 19:00 +08:00 is 11:00 UTC, later than the first reception.
        connection.execute("UPDATE sync_reminder_fence SET not_before=? WHERE owner_id=?",
                           ("2026-10-25T19:00:00+08:00", OWNER))
    apply(database, payload(max_per_day=3), applied_at=BEFORE)
    assert settings_row(database)["updated_at"] == BEFORE
    assert database.fetchone("SELECT not_before FROM sync_reminder_fence")[0] == "2026-10-25T19:00:00+08:00"
    apply(database, payload(max_per_day=4), applied_at="2026-10-25T12:00:00Z")
    assert database.fetchone("SELECT not_before FROM sync_reminder_fence")[0] == "2026-10-25T12:00:00Z"


def test_existing_legacy_activation_fallback_is_preserved(database):
    store_settings(database, dict(enabled=True), activated_at=None)
    apply(database, payload())
    assert settings_row(database)["settings"]["activated_at"] == BEFORE


def test_no_business_change_keeps_row_token_and_fence_untouched(database):
    body = payload()
    store_settings(database, body["settings"] | dict(enabled=True))
    before = settings_row(database)
    apply(database, body)
    assert settings_row(database) == before
    assert database.fetchone("SELECT count(*) FROM sync_reminder_fence")[0] == 0


@pytest.mark.parametrize("mutation", [
    lambda body: body.update(revision=5000),
    lambda body: body.update(updated_at=BEFORE),
    lambda body: body.update(owner_id="another-owner"),
    lambda body: body.update(owner_id=4),
    lambda body: body["settings"].update(enabled=True),
    lambda body: body["settings"].update(browser_enabled=True),
    lambda body: body["settings"].update(activated_at=BEFORE),
    lambda body: body["settings"].update(api_key="SYNTHETIC"),
    lambda body: body["settings"].update(permission={"notifications": True}),
    lambda body: body["settings"].pop("timezone"),
    lambda body: body["settings"].update(timezone="Invalid/Zone"),
    lambda body: body["settings"].update(quiet_enabled="true"),
    lambda body: body["settings"].update(followup_enabled=1),
    lambda body: body["settings"].update(max_per_day=True),
    lambda body: body["settings"].update(followup_delay_minutes="30"),
    lambda body: body["settings"].update(followup_delay_minutes=30.0),
    lambda body: body["settings"].update(max_per_day=0),
    lambda body: body["settings"].update(quiet_start="24:00"),
    lambda body: body["settings"].update(quiet_end=body["settings"]["quiet_start"]),
    lambda body: body["settings"]["study_times"][0].update(permission=True),
    lambda body: body["settings"]["study_times"][0].update(id=""),
    lambda body: body["settings"]["study_times"][0].update(weekdays=[True]),
    lambda body: body["settings"]["study_times"][0].update(weekdays=["1"]),
    lambda body: body["settings"]["study_times"][0].update(weekdays=[1, 1]),
    lambda body: body["settings"]["study_times"][0].update(weekdays=[8]),
    lambda body: body["settings"]["study_times"][0].update(time="9:30"),
    lambda body: body["settings"]["study_times"].append(deepcopy(body["settings"]["study_times"][0])),
])
def test_payload_rejects_owner_device_authority_unknown_fields_and_coercion(mutation):
    body = payload()
    mutation(body)
    with pytest.raises(SyncStorageError):
        validate_payload(revision(body), body)


@pytest.mark.parametrize("mutation", [
    lambda value: value.update(kind="reminder_settings"),
    lambda value: value.update(schema_version=2),
    lambda value: value.update(operation="resolve"),
    lambda value: value.update(object_id="another-owner"),
    lambda value: value["payload"].update(sha256="0" * 64),
    lambda value: value["payload"].update(byte_length=1),
    lambda value: value["payload"].update(codec="raw"),
    lambda value: value["refs"].append(dict(kind="conversation", object_id="chat", revision_id="0" * 64, role="organization")),
    lambda value: value["lineage"].append(dict(kind="material_root", object_id="source")),
])
def test_revision_boundary_and_payload_digest_are_strict(mutation):
    body = payload()
    value = revision(body)
    mutation(value)
    with pytest.raises(SyncStorageError):
        required_blobs(value, body)


def test_capture_rejects_unmapped_missing_or_unclassified_local_settings(database):
    runtime = recorder(database)
    with database.transaction() as connection:
        with pytest.raises(SyncStorageError, match="owner_unmapped"):
            capture(runtime, connection, "unmapped", "other-owner")
        with pytest.raises(SyncStorageError, match="settings_missing"):
            capture(runtime, connection, "missing", OWNER)
    store_settings(database, dict(permission=True))
    with database.transaction() as connection:
        with pytest.raises(SyncStorageError, match="source_fields"):
            capture(runtime, connection, "unclassified", OWNER)
    assert database.fetchone("SELECT count(*) FROM sync_journal")[0] == 0


def test_projection_requires_host_transaction_owner_and_aware_local_timestamp(database):
    body = payload()
    with pytest.raises(SyncStorageError, match="transaction_required"):
        project(database.connection, revision(body), body, OWNER, no_blob, applied_at=APPLIED)
    with pytest.raises(SyncStorageError, match="local_owner_missing"):
        apply(database, body, owner="unmapped-owner")
    with pytest.raises(SyncStorageError, match="invalid_time"):
        apply(database, body, applied_at="2026-10-25T10:00:00")
    assert settings_row(database) is None

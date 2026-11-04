"""Finished clock facts in temporary current-schema databases; no live services."""
from copy import deepcopy
from datetime import date, datetime
from types import MethodType, SimpleNamespace

import hashlib
import pytest
from cryptography.fernet import Fernet

from app.learning_storage import open_learning_database
from app.study_clock import StudyClock
from app.sync_canonical import encode, parse
from app.sync_capture import CaptureRuntime
from app.sync_clock import capture, project, required_blobs, validate_payload
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore


OWNER = "local-owner"
PORTABLE_OWNER = "workspace-owner"
START = "2026-10-25T10:00:00+00:00"
PAUSE = "2026-10-25T10:05:00+00:00"
RESUME = "2026-10-25T10:10:00+00:00"
FINISH = "2026-10-25T10:15:00+00:00"


@pytest.fixture
def database(tmp_path):
    db = open_learning_database(tmp_path / "synthetic-learning.sqlite3")
    for owner in (OWNER, "other-owner"):
        db.connection.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)",
                              (owner, owner + "-device", "Synthetic", "UTC", START, START))
    SyncStore(db, PayloadCipher(Fernet.generate_key()), workspace_id="synthetic-workspace",
              actor_id="synthetic-actor", device_id="synthetic-device", partition="learning")
    db.connection.execute('INSERT INTO sync_owner_map VALUES (?,?)',(OWNER,PORTABLE_OWNER))
    try:
        yield db
    finally:
        db.connection.close()


def clock(database):
    return StudyClock(SimpleNamespace(database=database, principal=lambda _: None))


def change(service, operation, revision, at):
    service.now = lambda: datetime.fromisoformat(at)
    return service.change({"id": OWNER}, operation, revision, operation + str(revision))


def runtime(database):
    store = SyncStore(database, PayloadCipher(Fernet.generate_key()), workspace_id="synthetic-workspace",
                      actor_id="synthetic-actor", device_id="synthetic-device", partition="learning")
    result = SimpleNamespace(local=SimpleNamespace(baseline=False), stores={"learning": store}, owner_mapping={OWNER: PORTABLE_OWNER},
                             workspace="synthetic-workspace", device="synthetic-device",
                             check_revision=lambda *_: None, source_device=lambda _: "synthetic-device")
    # Exercise the existing record primitive without requiring trigger/host integration.
    result._record = MethodType(CaptureRuntime._record, result)
    return result


def finished_body(object_id="remote-period"):
    return dict(owner_id=PORTABLE_OWNER, id=object_id, status="finished", started_at=START,
                finished_at=FINISH, intervals=[
                    dict(id=object_id + "-first", period_id=object_id, started_at=START, ended_at=PAUSE),
                    dict(id=object_id + "-second", period_id=object_id, started_at=RESUME, ended_at=FINISH),
                ])


def revision(body):
    raw = encode(body)
    return dict(workspace_id="synthetic-workspace", kind="study_clock_period", object_id=body["id"],
                schema_version=1, operation="put", parents=[], refs=[], lineage=[],
                origin_device_id="remote-device", created_at=body["finished_at"],
                payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"))


def no_blob(_):
    pytest.fail("Clock projection must not read a blob")


def apply(database, body, owner=OWNER):
    with database.transaction() as connection:
        project(connection, revision(body), body, owner, no_blob)


def snapshot(database):
    return {table: [tuple(row) for row in database.fetchall("SELECT * FROM " + table + " ORDER BY 1")]
            for table in ("study_clock", "study_clock_period", "study_clock_interval", "study_clock_request")}


def test_capture_closed_intervals_during_pause_resume_and_finish(database):
    recorder, service = runtime(database), clock(database)
    started = change(service, "start", 0, START)
    period_id = started["period"]["id"]
    with database.transaction() as connection:
        assert capture(recorder,connection,'initial-open',period_id) is None
    published=[]
    for operation, local_revision, at in (("pause", 1, PAUSE), ("resume", 2, RESUME)):
        change(service, operation, local_revision, at)
        with database.transaction() as connection:
            item=capture(recorder,connection,'group-'+operation,period_id)
        raw=database.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(item[0]['revision']['payload']['sha256'],))[0]
        body=parse(recorder.stores['learning'].cipher.open(raw));published.append(body)
    assert [item['status'] for item in published]==['paused','running']
    assert published[0]['intervals']==published[1]['intervals']
    assert len(published[1]['intervals'])==1
    change(service, "pause", 3, FINISH)
    with database.transaction() as connection:
        assert capture(recorder, connection, "group-paused", period_id) is not None
    assert database.fetchone("SELECT count(*) FROM sync_journal")[0] == 3
    change(service, "finish", 4, FINISH)
    before = snapshot(database)
    with database.transaction() as connection:
        result = capture(recorder, connection, "finished-group", period_id)
    change_record, dependencies = result
    wire_revision = change_record["revision"]
    assert (wire_revision["kind"], change_record["partition"], wire_revision["created_at"]) == ("study_clock_period", "learning", FINISH)
    assert wire_revision["refs"] == wire_revision["lineage"] == []
    store = recorder.stores["learning"]
    payload = database.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (wire_revision["payload"]["sha256"],))[0]
    body = parse(store.cipher.open(payload))
    assert wire_revision['schema_version']==2
    assert body == finished_body(period_id) | dict(origin_device_id='synthetic-device',intervals=[
        dict(row) for row in database.fetchall("SELECT * FROM study_clock_interval WHERE period_id=? ORDER BY started_at,id", (period_id,))])
    assert required_blobs(wire_revision, body) == []
    assert dependencies == [wire_revision["payload"]]
    with database.transaction() as connection:
        assert capture(recorder, connection, "replay-group", period_id) is None
    assert database.fetchone("SELECT count(*) FROM sync_journal")[0] == 4
    assert snapshot(database) == before


def test_finished_source_with_open_interval_rejects_inconsistent_commit(database):
    recorder = runtime(database)
    with database.transaction() as connection:
        connection.execute("INSERT INTO study_clock_period(id,owner_id,status,started_at,finished_at) VALUES (?,?,'finished',?,?)", ("incomplete", OWNER, START, FINISH))
        connection.execute("INSERT INTO study_clock_interval VALUES (?,?,?,NULL)", ("unclosed", "incomplete", START))
        with pytest.raises(SyncStorageError,match='finished_interval_incomplete'):
            capture(recorder, connection, "incomplete-group", "incomplete")
    assert database.fetchone("SELECT count(*) FROM sync_journal")[0] == 0


def test_remote_history_keeps_local_open_clock_and_replay_is_write_free(database):
    service = clock(database)
    local = change(service, "start", 0, START)
    before = snapshot(database)
    body = finished_body()
    apply(database, body)
    after = snapshot(database)
    assert after["study_clock"] == before["study_clock"]
    assert after["study_clock_request"] == before["study_clock_request"]
    assert database.fetchone("SELECT status FROM study_clock_period WHERE id=?", (local["period"]["id"],))[0] == "running"
    assert database.fetchone("SELECT ended_at FROM study_clock_interval WHERE period_id=?", (local["period"]["id"],))[0] is None
    assert database.fetchone("SELECT owner_id FROM study_clock_period WHERE id=?", (body["id"],))[0] == OWNER
    before_changes = database.connection.total_changes
    apply(database, body)
    assert database.connection.total_changes == before_changes
    assert snapshot(database) == after
    assert service.get({"id": OWNER})["revision"] == 1
    assert service.stats({"id": OWNER}, "day", date(2026, 10, 25), "UTC")["seconds"] == 600
    assert database.fetchall("PRAGMA foreign_key_check") == []


def test_periods_from_multiple_devices_keep_overlap_statistics_rule(database):
    apply(database, finished_body("device-a-period"))
    apply(database, finished_body("device-b-period"))
    assert database.fetchone("SELECT count(*) FROM study_clock_period")[0] == 2
    assert clock(database).stats({"id": OWNER}, "day", date(2026, 10, 25), "UTC")["seconds"] == 600


def test_zero_duration_source_period_is_valid(database):
    service, recorder = clock(database), runtime(database)
    active = change(service, "start", 0, START)
    change(service, "finish", 1, START)
    with database.transaction() as connection:
        result = capture(recorder, connection, "zero-duration", active["period"]["id"])
    assert result is not None
    assert service.stats({"id": OWNER}, "day", date(2026, 10, 25), "UTC")["seconds"] == 0


@pytest.mark.parametrize("mutation", [
    lambda body: body.update(finished_at="2026-10-25T10:20:00+00:00"),
    lambda body: body["intervals"][0].update(ended_at="2026-10-25T10:04:00+00:00"),
    lambda body: body["intervals"].pop(),
])
def test_completed_history_cannot_be_rewritten(database, mutation):
    body = finished_body()
    apply(database, body)
    before = snapshot(database)
    changed = deepcopy(body)
    mutation(changed)
    with pytest.raises(SyncStorageError, match="immutable_content"):
        apply(database, changed)
    assert snapshot(database) == before


def test_projection_rejects_owner_and_active_id_collisions_without_mutation(database):
    body = finished_body()
    apply(database, body)
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(database, body, owner="other-owner")
    active = change(clock(database), "start", 0, START)
    before = snapshot(database)
    with pytest.raises(SyncStorageError, match="origin_mismatch"):
        apply(database, finished_body(active["period"]["id"]))
    colliding = finished_body("new-period")
    colliding["intervals"][0]["id"] = body["intervals"][0]["id"]
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(database, colliding, owner="other-owner")
    assert snapshot(database) == before


def test_capture_rejects_mutated_finished_facts_and_allows_owner_alias_change(database):
    recorder = runtime(database)
    service=clock(database)
    active=change(service,'start',0,START)
    change(service,'pause',1,PAUSE);change(service,'resume',2,RESUME);change(service,'finish',3,FINISH)
    identifier=active['period']['id']
    interval=database.fetchone('SELECT id FROM study_clock_interval WHERE period_id=? ORDER BY started_at',(identifier,))[0]
    with database.transaction() as connection:
        capture(recorder, connection, "first-group", identifier)
    recorder.owner_mapping[OWNER] = "renamed-portable-owner"
    with database.transaction() as connection:
        capture(recorder, connection, "owner-alias-group", identifier)
    before = snapshot(database)
    with pytest.raises(SyncStorageError, match="immutable_content"):
        with database.transaction() as connection:
            connection.execute("UPDATE study_clock_interval SET ended_at=? WHERE id=?",
                               ("2026-10-25T10:04:00+00:00", interval))
            capture(recorder, connection, "altered-group", identifier)
    assert snapshot(database) == before
    with pytest.raises(SyncStorageError, match="immutable_content"):
        with database.transaction() as connection:
            connection.execute("UPDATE study_clock_period SET status='paused',finished_at=NULL WHERE id=?", (identifier,))
            capture(recorder, connection, "reopened-group", identifier)
    assert snapshot(database) == before


@pytest.mark.parametrize("mutation", [
    lambda body: body.update(extra="unclassified"),
    lambda body: body.update(owner_id=1),
    lambda body: body.update(id=""),
    lambda body: body.update(status="paused"),
    lambda body: body.update(finished_at=None),
    lambda body: body.update(started_at="2026-10-25T10:00:00"),
    lambda body: body.update(finished_at=START),
    lambda body: body.update(intervals=[]),
    lambda body: body["intervals"][0].update(extra=True),
    lambda body: body["intervals"][0].update(period_id="other-period"),
    lambda body: body["intervals"][1].update(id=body["intervals"][0]["id"]),
    lambda body: body["intervals"][0].update(ended_at=None),
    lambda body: body["intervals"][0].update(started_at=PAUSE),
    lambda body: body["intervals"][0].update(ended_at=FINISH),
    lambda body: body["intervals"][1].update(ended_at="2026-10-25T10:16:00+00:00"),
    # Chronologically valid, but violates the existing SQLite text constraint.
    lambda body: body["intervals"][0].update(started_at="2026-10-25T11:00:00+01:00"),
])
def test_payload_rejects_unknown_fields_types_and_invalid_interval_relationships(mutation):
    body = finished_body()
    mutation(body)
    with pytest.raises(SyncStorageError):
        validate_payload(revision(body), body)


@pytest.mark.parametrize("mutation", [
    lambda value: value.update(kind="study_clock_interval"),
    lambda value: value.update(schema_version=2),
    lambda value: value.update(operation="resolve"),
    lambda value: value.update(object_id="other-period"),
    lambda value: value["payload"].update(sha256="0" * 64),
    lambda value: value["payload"].update(byte_length=1),
    lambda value: value["payload"].update(codec="raw"),
    lambda value: value["refs"].append(dict(kind="conversation", object_id="chat", revision_id="0" * 64, role="organization")),
    lambda value: value["lineage"].append(dict(kind="material_root", object_id="source")),
])
def test_revision_rejects_unsupported_boundary_and_digest(mutation):
    body = finished_body()
    value = revision(body)
    mutation(value)
    with pytest.raises(SyncStorageError):
        required_blobs(value, body)


def test_projection_requires_host_transaction_and_mapped_local_owner(database):
    body = finished_body()
    with pytest.raises(SyncStorageError, match="transaction_required"):
        project(database.connection, revision(body), body, OWNER, no_blob)
    with pytest.raises(SyncStorageError, match="local_owner_missing"):
        apply(database, body, owner="unmapped-owner")
    assert database.fetchone("SELECT count(*) FROM study_clock_period")[0] == 0

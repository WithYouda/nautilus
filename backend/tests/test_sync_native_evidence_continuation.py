"""Real paired native history receives new evidence without fake old hashes."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app import sync_baseline_evidence as native, sync_evidence as evidence
from app import sync_native_evidence_continuation as continuation
from app.evidence_events import EvidenceEventService, _event_hash
from app.learning_service import LearningService
from app.review import ReviewService
from app.state_derivation import StateDerivationService
from app.sync_canonical import encode, parse, revision_id
from app.sync_history_store import event_archive
from app.sync_purge_scope import load
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore
from test_learning_verifications import IDENTITY
from test_sync_assessment import PORTABLE, TARGET, packet, worlds  # noqa: F401
from test_sync_baseline_evidence import build, completed_follow_up, evidence_history, purge
from test_sync_evidence import capture, seed_base, stream_keys


def runtime(db, owner, fence, device):
    store = SyncStore(db, PayloadCipher(Fernet.generate_key()), workspace_id="synthetic-workspace", actor_id=device + "-actor", device_id=device, partition="learning")
    value = SimpleNamespace(workspace="synthetic-workspace", device=device, owner_mapping={owner: PORTABLE},
        stores={"learning": store}, purges=SimpleNamespace(all_fences=lambda: [fence]),
        history_evidence_scope=lambda item: load(db.connection, item["purge_id"], owner)["evidence"])
    def archive(identifier):
        row = db.fetchone("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (identifier,))
        if row is None:
            raise SyncStorageError("test_archive_missing")
        revision = parse(store.cipher.open(row[0]))
        return parse(store.cipher.open(db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],))[0]))
    value.read_archive = archive
    return value


def store(db, runtime, revision, body):
    (native.validate_payload if revision["schema_version"] == 5 else evidence.validate_payload)(revision, body)
    cipher = runtime.stores["learning"].cipher
    db.connection.execute("INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)", (revision_id(revision), revision["kind"], revision["object_id"], cipher.seal(encode(revision))))
    db.connection.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)", (revision["payload"]["sha256"], len(encode(body)), "json", cipher.seal(encode(body))))
    event_archive(db.connection, revision, body)


def envelope(body, *, parent=None):
    return packet(body["source_kind"], body) | dict(schema_version=5, parents=[] if parent is None else [revision_id(parent)])


@pytest.mark.asyncio
async def test_native_parent_is_preserved_when_peer_creates_real_review_and_state_then_sends_back(worlds, monkeypatch):
    source, target = worlds
    world = await evidence_history(source); fence = world["fence"]
    source_runtime = runtime(source, IDENTITY["id"], fence, "peer-a")
    target_runtime = runtime(target, TARGET, fence, "peer-b")
    seed_base(source, target)
    for result in world["analyses"]:
        revision, body = capture(source, "learning_analysis_run", result["run"]["id"])
        with target.transaction() as c:
            evidence.project(c, revision, body, TARGET, lambda _: pytest.fail("No blobs"))
    baselines = {}
    for key in stream_keys(source):
        body = build(source, [fence], "learning_evidence_stream", key)
        if body is None:
            revision, body = capture(source, "learning_evidence_stream", key)
        else:
            revision = envelope(body)
            baselines[key] = revision, body
        store(source, source_runtime, revision, body)
        with target.transaction() as c:
            if revision["schema_version"] == 5:
                native.project(c, revision, body, TARGET, lambda _: pytest.fail("No blobs"), purge_fences=[fence])
            else:
                evidence.project(c, revision, body, TARGET, lambda _: pytest.fail("No blobs"))
        store(target, target_runtime, revision, body)
    claim = world["claims"][1]
    identifier = evidence.stream_id("state", claim["criterion_id"], claim["dimension_id"])
    previous_revision, previous_body = baselines[identifier]
    old_ids = {item["event"]["id"] for item in previous_body["source_body"]["events"]}
    learning, events = LearningService(target), EvidenceEventService(target)
    reviews = ReviewService(learning, StateDerivationService(learning, events), events)
    review = reviews.review(dict(IDENTITY, id=TARGET), claim["id"], "question", "A REAL POST BASELINE REASON", "new-peer-review")
    with target.transaction() as c:
        value = continuation.snapshot(target_runtime, c, TARGET, identifier, previous_revision, previous_body)
    assert value is not None
    assert value["source_body"]["events"][:len(old_ids)] == previous_body["source_body"]["events"]
    added = [item for item in value["source_body"]["events"] if item["event"]["id"] not in old_ids]
    assert added and all(set(item) == native.KNOWN_ENVELOPE and "original_metadata_missing" not in item for item in added)
    assert all(item["event"]["owner_id"] == TARGET for item in added)
    revision = envelope(value, parent=previous_revision)
    bad_parent = deepcopy(previous_body); bad_parent["source_body"]["events"][0]["retained_device_id"] = "invented"
    with pytest.raises(SyncStorageError, match="basis_archive_mismatch"):
        with target.transaction() as c:
            continuation.snapshot(target_runtime, c, TARGET, identifier, previous_revision, bad_parent)
    altered = deepcopy(value); altered["source_body"]["events"][0]["retained_device_id"] = "invented"
    before = source.connection.total_changes
    with pytest.raises(SyncStorageError, match="basis_events_changed"):
        with source.transaction() as c:
            native.project(c, envelope(altered, parent=previous_revision), altered, IDENTITY["id"], lambda _: pytest.fail("No blobs"), purge_fences=[fence], runtime=source_runtime)
    assert source.connection.total_changes == before
    with pytest.raises(SyncStorageError, match="continuation_runtime_required"):
        with source.transaction() as c:
            native.project(c, revision, value, IDENTITY["id"], lambda _: pytest.fail("No blobs"), purge_fences=[fence])
    store(target, target_runtime, revision, value)
    with target.transaction() as c:
        assert continuation.snapshot(target_runtime, c, TARGET, identifier, revision, value) is None
    # Transfer the real review and B's current claim before its derived state.
    for key in (evidence.stream_id("review", review["id"]), evidence.stream_id("claim", claim["id"])):
        with target.transaction() as c:
            body = evidence.snapshot(c, "learning_evidence_stream", key, PORTABLE, read_archive=target_runtime.read_archive, source_device_id=target_runtime.device)
        ordinary_revision = packet("learning_evidence_stream", body)
        with source.transaction() as c:
            evidence.project(c, ordinary_revision, body, IDENTITY["id"], lambda _: pytest.fail("No blobs"))
        store(source, source_runtime, ordinary_revision, body)
    monkeypatch.setattr(EvidenceEventService, "replay", lambda *_args, **_kwargs: pytest.fail("No replay on receive"))
    monkeypatch.setattr(StateDerivationService, "derive", lambda *_args, **_kwargs: pytest.fail("No derivation on receive"))
    with source.transaction() as c:
        assert continuation.validate_continuation(source_runtime, c, revision, value) == (revision, value)
        native.project(c, revision, value, IDENTITY["id"], lambda _: pytest.fail("No blobs"), purge_fences=[fence], runtime=source_runtime)
    store(source, source_runtime, revision, value)
    assert source.fetchone("SELECT id,status FROM learning_derived_state WHERE criterion_id=? AND dimension_id=?", (claim["criterion_id"], claim["dimension_id"]))[:] == target.fetchone("SELECT id,status FROM learning_derived_state WHERE criterion_id=? AND dimension_id=?", (claim["criterion_id"], claim["dimension_id"]))[:]
    assert source.fetchone("SELECT statement,status FROM learning_evidence_claim WHERE id=?", (world["claims"][0]["id"],))[:] == ("内容已彻底删除", "invalidated")
    for identifier in old_ids:
        assert source.fetchone("SELECT 1 FROM sync_event_origin WHERE event_id=?", (identifier,)) is None
    for item in added:
        row = source.fetchone("SELECT * FROM learning_evidence_event WHERE id=?", (item["event"]["id"],))
        origin = source.fetchone("SELECT * FROM sync_event_origin WHERE event_id=?", (item["event"]["id"],))
        assert row["event_hash"] == _event_hash(dict(row)) == origin["local_event_hash"]
        assert origin["source_event_hash"] == item["source_event_hash"] != row["event_hash"]
    before = source.connection.total_changes
    with source.transaction() as c:
        native.project(c, revision, value, IDENTITY["id"], lambda _: pytest.fail("No blobs"), purge_fences=[fence], runtime=source_runtime)
    assert source.connection.total_changes == before
    assert source.fetchone("PRAGMA foreign_key_check") is None


def test_repeated_cleared_outcome_capture_uses_fixed_archive_and_returns_no_new_put(worlds):
    source, _ = worlds
    _, identifier = completed_follow_up(source)
    fence = purge(source, "learning_delayed_follow_up", identifier)
    value = build(source, [fence], "learning_delayed_follow_up", identifier)
    host = runtime(source, IDENTITY["id"], fence, "peer-a")
    revision = envelope(value)
    store(source, host, revision, value)
    before = source.connection.total_changes
    with source.transaction() as c:
        assert continuation.outcome_snapshot(host, c, IDENTITY["id"], "learning_delayed_follow_up", identifier, revision, value) is None
    assert source.connection.total_changes == before

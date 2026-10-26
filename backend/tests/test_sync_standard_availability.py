"""Retirement facts have their own revisions and never mutate a standard."""
import pytest

from app import sync_standard_availability as availability
from app.standards import load_approved_standard_package, seed_standard_package
from app.sync_learning_stream import capture_standard
from app.sync_storage import SyncStorageError
from test_learning_verifications import IDENTITY
from test_sync_assessment import NOW, PORTABLE, TARGET, packet, worlds  # noqa: F401
from test_sync_capture import records
from test_sync_receive import deliver, peer
from test_sync_receive_redaction import transfer_groups


def standard_worlds(worlds):
    source, target = worlds
    seed_standard_package(source, IDENTITY["id"], load_approved_standard_package())
    with target.transaction() as c:
        for table in ("learning_outcome", "learning_standard_package", "learning_criterion_version"):
            for row in source.fetchall("SELECT * FROM " + table):
                values = dict(row) | dict(owner_id=TARGET)
                c.execute("INSERT INTO " + table + "(" + ",".join(values) + ") VALUES (" + ",".join("?" for _ in values) + ")", tuple(values.values()))
    return source, target, source.fetchone("SELECT id FROM learning_criterion_version")[0]


def test_availability_typed_projection_owner_dependency_unknown_fields_and_schema(worlds):
    source, target, criterion = standard_worlds(worlds)
    with source.transaction() as c:
        assert availability.snapshot(c, "criterion_availability", criterion, PORTABLE) is None
        c.execute("INSERT INTO learning_criterion_availability VALUES (?,?,?,?)", (IDENTITY["id"], criterion, "retired", NOW))
        body = availability.snapshot(c, "criterion_availability", criterion, PORTABLE)
    revision = packet("criterion_availability", body)
    assert availability.dependencies("criterion_availability", body) == [("learning_criterion_version", criterion, "organization")]
    with target.transaction() as c:
        availability.project(c, revision, body, TARGET, lambda _: pytest.fail("No blobs"))
        availability.project(c, revision, body, TARGET, lambda _: pytest.fail("No blobs"))
    assert target.fetchone("SELECT * FROM learning_criterion_availability")[:] == (TARGET, criterion, "retired", NOW)
    for changes in ({"owner_id": "foreign-owner"}, {"reason": "available"}, {"unregistered": "private"}, {"changed_at": 3}):
        invalid = body | changes
        with pytest.raises(SyncStorageError):
            with target.transaction() as c:
                availability.project(c, packet("criterion_availability", invalid), invalid, TARGET, lambda _: None)
    missing = body | dict(id="missing-criterion")
    with pytest.raises(SyncStorageError, match="dependency_missing"):
        with target.transaction() as c:
            availability.project(c, packet("criterion_availability", missing), missing, TARGET, lambda _: None)
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        with target.transaction() as c:
            availability.project(c, revision, body, "unrelated-owner", lambda _: None)
    with source.transaction() as c:
        c.execute("ALTER TABLE learning_criterion_availability ADD COLUMN unknown TEXT")
        with pytest.raises(SyncStorageError, match="unclassified_columns"):
            availability.snapshot(c, "criterion_availability", criterion, PORTABLE)


def test_transaction_capture_and_two_concurrent_retirement_heads_preserve_first_selection(tmp_path):
    with peer(tmp_path / "a", "A") as (a, source, owner, _), peer(tmp_path / "b", "B") as (_, target, other, _), peer(tmp_path / "c", "C") as (_, third, remote, _):
        a.app.state.learning.principal(owner)
        db = source.databases["learning"]
        criterion, package = db.fetchone("SELECT id,package_id FROM learning_criterion_version")
        original_standard = records(source, "learning", "standard_package")[-1]
        original_body = source.read_archive(original_standard["revision_id"])
        with db.transaction() as c:
            c.execute("INSERT INTO learning_criterion_availability VALUES (?,?,?,?)", (owner["id"], criterion, "retired", NOW))
        first = records(source, "learning", "criterion_availability")[-1]
        assert first["revision"]["object_id"] == criterion
        assert first["revision"]["refs"][0]["role"] == "organization"
        # Re-capturing an immutable package with a retired member is allowed,
        # but does not inject retirement state into the original package bytes.
        with db.transaction() as c:
            assert capture_standard(source, c, "unchanged-standard", package) is None
        assert source.read_archive(original_standard["revision_id"]) == original_body
        for runtime in (target, third):
            transfer_groups(source, runtime)
        assert target.databases["learning"].fetchone("SELECT owner_id,reason,changed_at FROM learning_criterion_availability WHERE criterion_id=?", (criterion,))[:] == (other["id"], "retired", NOW)
        with source.databases["learning"].transaction() as c:
            c.execute("UPDATE learning_criterion_availability SET changed_at=? WHERE criterion_id=?", ("2026-10-26T08:00:00Z", criterion))
        selected = records(source, "learning", "criterion_availability")[-1]
        with third.databases["learning"].transaction() as c:
            c.execute("UPDATE learning_criterion_availability SET reason='invalidated',changed_at=? WHERE criterion_id=?", ("2099-01-01T00:00:00Z", criterion))
        concurrent = records(third, "learning", "criterion_availability")[-1]
        assert selected["revision"]["parents"] == concurrent["revision"]["parents"] == [first["revision_id"]]
        deliver(target, source.receiver.export_group("B", selected["group_id"]))
        manifest, changes, blobs = third.receiver.export_group("B", concurrent["group_id"])
        target.receiver.receive_manifest("C", manifest)
        for change in changes:
            target.receiver.receive_change("C", change)
        for sha, raw in blobs.items():
            target.receiver.receive_blob("C", manifest["group_id"], sha, raw)
        target.receiver.apply(manifest["group_id"])
        assert target.stores["learning"].heads("criterion_availability", criterion) == {selected["revision_id"], concurrent["revision_id"]}
        assert target.databases["learning"].fetchone("SELECT reason,changed_at FROM learning_criterion_availability WHERE criterion_id=?", (criterion,))[:] == ("retired", "2026-10-26T08:00:00Z")
        assert target.databases["learning"].fetchone("PRAGMA foreign_key_check") is None

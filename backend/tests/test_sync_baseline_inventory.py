"""First-baseline approval reads only isolated, actual business schemas."""
import json
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.db import Database
from app.learning_storage import open_learning_database
from app.standards import load_approved_standard_package, seed_standard_package
from app.sync_baseline import BOOTSTRAP_SCOPES, SCOPES, capture_keys, preview
from app.sync_canonical import encode, parse
from app.sync_registry import SyncRegistryError, load_registry
from test_sync_learning_stream import chain


OWNER, PORTABLE, NOW = "baseline-owner", "portable-owner", "2026-10-26T08:00:00Z"


class Conversations:
    def __init__(self, database):
        self.database = database

    @property
    def credentials(self):
        pytest.fail("Inventory must not read credentials")


@pytest.fixture
def world(tmp_path):
    main = Database(tmp_path / "main.db", Path(__file__).resolve().parents[1] / "app/migrations")
    learning = open_learning_database(tmp_path / "learning.db")
    for db in (main, learning):
        with db.transaction() as c:
            c.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)", (OWNER, "device", "PRIVATE PROFILE", "UTC", NOW, NOW))
    materials = SimpleNamespace(db=learning, conversations=Conversations(main), lock=threading.RLock())
    runtime = SimpleNamespace(materials=materials, workspace="workspace", device="device", owner_mapping={OWNER: PORTABLE})
    try:
        yield materials, runtime, main, learning
    finally:
        main.close()
        learning.close()


def current(materials, **changes):
    return preview(materials, **(dict(workspace_id="workspace", device_id="device", owner_mapping={OWNER: PORTABLE}) | changes))


def material(db, identifier="material", *, cleared=False):
    with db.transaction() as c:
        c.execute("INSERT INTO learning_task_material(id,material_id,owner_id,scope_kind,scope_id,version,title,content,content_kind,created_at,purged_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (identifier, "root-" + identifier, OWNER, "conversation", "conversation", 1,
                   None if cleared else "PRIVATE TITLE", None if cleared else "PRIVATE CONTENT", "text", NOW, NOW if cleared else None))
        if not cleared:
            c.execute("INSERT INTO learning_material_original VALUES (?,?,?,?,?,?)",
                      (identifier, "PRIVATE FILENAME", "application/octet-stream", b"PRIVATE BLOB A", "a" * 64, None))


def test_preview_is_value_free_read_only_and_covers_every_explicit_source_scope(world):
    materials, runtime, main, learning = world
    registry = load_registry()
    for partition in SCOPES:
        covered = set(BOOTSTRAP_SCOPES[partition]).union(*map(set, SCOPES[partition].values()))
        assert covered == {table for table, entry in registry["partitions"][partition]["tables"].items() if entry["classification"] == "sync"}
    before = [db.connection.total_changes for db in (main, learning)]
    forbidden = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
                 sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_ALTER_TABLE, sqlite3.SQLITE_DROP_TABLE}

    def only_reads(action, *_args):
        assert materials.lock._is_owned() and main._lock._is_owned() and learning._lock._is_owned()
        return sqlite3.SQLITE_DENY if action in forbidden else sqlite3.SQLITE_OK

    for db in (main, learning):
        db.connection.set_authorizer(only_reads)
    try:
        result = current(materials)
        assert result == current(materials)
        keys = capture_keys(runtime)
    finally:
        for db in (main, learning):
            db.connection.set_authorizer(None)
    assert keys == [("typed", encode([OWNER, "display_profile", OWNER]).decode(), "main")]
    assert result["counts"]["main"]["layout_template"] == 0
    assert result["bootstrap_profiles"] == [dict(partition="main", owner_id=OWNER), dict(partition="learning", owner_id=OWNER)]
    assert result["cleared"] == [] and result["settings_included"] is False
    assert "PRIVATE" not in json.dumps(result)
    assert [db.connection.total_changes for db in (main, learning)] == before
    for db in (main, learning):
        assert not db.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'")


def test_stable_pk_order_and_each_sync_profile_field_changes_the_approval(world):
    materials, _, main, _ = world
    original = current(materials)["digest"]
    for column, value in (("display_name", "CHANGED"), ("timezone", "Asia/Shanghai"),
                          ("created_at", "2025-01-01T00:00:00Z"), ("updated_at", "2027-01-01T00:00:00Z")):
        with main.transaction() as c:
            old = c.execute("SELECT " + column + " FROM local_identity").fetchone()[0]
            c.execute("UPDATE local_identity SET " + column + "=?", (value,))
            assert current(materials)["digest"] != original
            c.execute("UPDATE local_identity SET " + column + "=?", (old,))
    with main.transaction() as c:
        c.execute("UPDATE local_identity SET device_id='LOCAL DEVICE ONLY'")
        c.execute("UPDATE layout_template SET name='SYSTEM TEMPLATE ONLY'")
    assert current(materials)["digest"] == original
    assert current(materials, workspace_id="other-workspace")["digest"] != original
    assert current(materials, device_id="other-device")["digest"] != original
    assert current(materials, owner_mapping={OWNER: "another-binding"})["digest"] != original
    material(materials.db, "z")
    material(materials.db, "a")
    before = current(materials)
    # Reinsert physical rows in the opposite order; stable IDs determine digest.
    with materials.db.transaction() as c:
        originals = c.execute("SELECT * FROM learning_material_original ORDER BY version_id").fetchall()
        versions = c.execute("SELECT * FROM learning_task_material ORDER BY id").fetchall()
        c.execute("DELETE FROM learning_material_original")
        c.execute("DELETE FROM learning_task_material")
        c.executemany("INSERT INTO learning_task_material VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [tuple(row) for row in versions])
        c.executemany("INSERT INTO learning_material_original VALUES (?,?,?,?,?,?)", [tuple(row) for row in originals])
    assert current(materials) == before


def test_private_text_and_same_size_blob_invalidate_without_appearing_in_output(world):
    materials, _, _, learning = world
    material(learning)
    before = current(materials)
    with learning.transaction() as c:
        c.execute("UPDATE learning_material_original SET content=?", (b"PRIVATE BLOB B",))
    after_blob = current(materials)
    assert before["digest"] != after_blob["digest"]
    with learning.transaction() as c:
        c.execute("UPDATE learning_task_material SET content='DIFFERENT PRIVATE CONTENT'")
    after_text = current(materials)
    assert after_text["digest"] != after_blob["digest"]
    assert "PRIVATE" not in json.dumps(after_text)


@pytest.mark.parametrize("mutation,reason", [
    ("CREATE TABLE future_business(id TEXT PRIMARY KEY)", "unclassified_table"),
    ("ALTER TABLE local_identity ADD COLUMN future_field TEXT", "unclassified_column"),
])
def test_unknown_schema_refuses_preview_and_capture_keys(world, mutation, reason):
    materials, runtime, main, _ = world
    with main.transaction() as c:
        c.execute(mutation)
    with pytest.raises(SyncRegistryError, match=reason):
        current(materials)
    with pytest.raises(SyncRegistryError, match=reason):
        capture_keys(runtime)


def test_foreign_and_orphan_owners_cannot_be_implicitly_selected(world):
    materials, runtime, main, learning = world
    with learning.transaction() as c:
        c.execute("INSERT INTO learning_task_material(id,material_id,owner_id,scope_kind,scope_id,version,title,content_kind,created_at) VALUES ('foreign','foreign-root','unmapped','conversation','conversation',1,'DO NOT EXPORT','text',?)", (NOW,))
    with pytest.raises(SyncRegistryError, match="owner_unmapped"):
        current(materials)
    with pytest.raises(SyncRegistryError, match="owner_unmapped"):
        capture_keys(runtime)
    with learning.transaction() as c:
        c.execute("DELETE FROM learning_task_material")
    # Simulate a damaged inherited owner relation, rather than guessing ownership.
    main.connection.execute("PRAGMA foreign_keys=OFF")
    with main.transaction() as c:
        c.execute("INSERT INTO subject(id,goal_id,title,position,created_at,updated_at) VALUES ('orphan','missing','PRIVATE',0,?,?)", (NOW, NOW))
    with pytest.raises(SyncRegistryError, match="owner_missing"):
        current(materials)


def test_capture_inventory_includes_existing_profile_streams_and_explicit_cleared_rows(world):
    materials, runtime, _, learning = world
    seed_standard_package(learning, OWNER, load_approved_standard_package())
    created = chain(learning, OWNER, "baseline")
    criterion = learning.fetchone("SELECT id FROM learning_criterion_version")[0]
    with learning.transaction() as c:
        c.execute("INSERT INTO learning_criterion_availability VALUES (?,?,?,?)", (OWNER, criterion, "retired", NOW))
        c.execute("INSERT INTO learning_revisit_item VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("queue", OWNER, "insufficient_state", "criterion-dimension", None, criterion, "application", "synthetic", NOW, "pending", NOW, NOW))
    material(learning, "cleared", cleared=True)
    result = current(materials)
    keys = capture_keys(runtime)
    typed = {tuple(parse(identifier.encode())[:2]) + (encode(parse(identifier.encode())[2]),)
             for kind, identifier, _ in keys if kind == "typed"}
    assert (OWNER, "display_profile", encode(OWNER)) in typed
    assert (OWNER, "criterion_availability", encode(criterion)) in typed
    assert (OWNER, "evidence_projection", encode(["state", criterion, "application"])) in typed
    assert ("core", encode([OWNER, "action", created["action"]]).decode(), "learning") in keys
    assert any(kind == "standard" for kind, _, _ in keys)
    assert ("material", "cleared", "learning") not in keys
    assert (OWNER, "material_membership", encode("root-cleared")) not in typed
    assert result["purged_counts"]["learning"]["learning_task_material"] == 1
    assert result["cleared"] == [dict(partition="learning", source_table="learning_task_material", key={"id": "cleared"})]


def test_reminder_device_activation_is_excluded_but_portable_preferences_are_bound(world):
    from app.coach_reminders import ReminderSettings

    materials, _, _, learning = world
    settings = ReminderSettings().model_dump(mode="json")
    with learning.transaction() as c:
        c.execute("INSERT INTO learning_coach_reminder_settings VALUES (?,?,?,?)", (OWNER, 0, json.dumps(settings), NOW))
    before = current(materials)["digest"]
    settings.update(enabled=True, browser_enabled=True, activated_at=NOW)
    with learning.transaction() as c:
        c.execute("UPDATE learning_coach_reminder_settings SET settings_json=?", (json.dumps(settings),))
    assert current(materials)["digest"] == before
    settings["followup_enabled"] = not settings["followup_enabled"]
    with learning.transaction() as c:
        c.execute("UPDATE learning_coach_reminder_settings SET settings_json=?", (json.dumps(settings),))
    assert current(materials)["digest"] != before
    settings["unclassified"] = "PRIVATE"
    with learning.transaction() as c:
        c.execute("UPDATE learning_coach_reminder_settings SET settings_json=?", (json.dumps(settings),))
    with pytest.raises(SyncRegistryError, match="unclassified_nested_field"):
        current(materials)

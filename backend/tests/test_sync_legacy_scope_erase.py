"""Real old SQL copies are erased by exact persisted legacy scope only."""
import sqlite3
from types import MethodType, SimpleNamespace

import pytest

from app.material_purge import erase_learning, erase_ordinary
from app.sync_legacy_scope_erase import erase
from app.sync_purge import PurgeCoordinator
from app.sync_purge_scope import empty, save
from app.sync_storage import SyncStorageError
from app.sync_work_unit import WorkspaceGate
from test_sync_baseline_conversation import NOW, WORKSPACE, complete, mapped, worlds  # noqa: F401


def coordinator(runtime):
    value = SimpleNamespace(runtime=SimpleNamespace(stores={key: SimpleNamespace(db=db) for key, db in runtime.databases.items()}))
    value._scope = MethodType(PurgeCoordinator._scope, value)
    return value


def fence(value):
    return dict(purge_id=value["purge_id"], workspace_id=WORKSPACE, initiator_device_id=value["source_device_id"], legacy_origin=True,
        target_roots=value["target_roots"], closure_rule_version=1, confirmed_scope_digest=value["confirmed_scope_digest"],
        target_devices=["current-device"], created_at=value["created_at"])


def test_real_material_erased_run_typed_scope_clears_old_backup_preserves_other_answer_and_dates(worlds, tmp_path):
    from app import sync_baseline_purges as legacy
    from app.sync_canonical import parse
    client, _, source, _, identity, _ = worlds
    owner = identity["id"]
    chats = client.app.state.conversations
    cid = chats.create_conversation(owner, title="KEEP MANUAL TITLE")["conversation"]["id"]
    other = complete(client, owner, cid, "unrelated")
    other_title = chats.prepare_manual_title_run(owner, cid)["run"]
    chats.mark_title_run_running(other_title["id"])
    chats.finalize_title_run(other_title["id"], "succeeded", generated_title="KEEP GENERATED TITLE")
    material = client.app.state.materials.create(identity, "conversation", cid, title="PRIVATE MATERIAL", content="PRIVATE SOURCE")
    selected = complete(client, owner, cid, "selected", material=material)
    chats.rename_conversation(owner, cid, "KEEP MANUAL TITLE")
    main, learning = source.databases["main"], source.databases["learning"]
    backup = sqlite3.connect(":memory:", isolation_level=None)
    backup.row_factory = sqlite3.Row
    main.connection.backup(backup)
    source.gate = WorkspaceGate(tmp_path / "scope.lock")
    try:
        with main.transaction() as c:
            erase_ordinary(c, owner, material["material_id"], NOW)
        with learning.transaction() as c:
            erase_learning(c, owner, material["material_id"], NOW)
        plan = legacy.prepare(source)
        assert not plan["blocked"]
        mapped(source)
        for value in plan["authorities"]:
            for partition, scope in value["scopes"].items():
                with source.databases[partition].transaction() as c:
                    save(c, value["purge_id"], owner, scope)
        selected_values = [value for value in plan["authorities"] if value["target_roots"] == [dict(kind="ordinary_answer", object_id=selected["id"])]]
        assert len(selected_values) == 1
        adapter = coordinator(source)
        original_marker = main.fetchone("SELECT config_snapshot_json FROM ai_run WHERE id=?", (selected["id"],))[0]
        original_run = dict(main.fetchone("SELECT * FROM ai_run WHERE id=?", (selected["id"],)))
        original_chat = dict(main.fetchone("SELECT * FROM conversation WHERE id=?", (cid,)))
        changes = main.connection.total_changes
        with pytest.raises(SyncStorageError, match="owner_mismatch"):
            with main.transaction() as c:
                erase(adapter, c, fence(selected_values[0]), "foreign-owner", selected_values[0]["target_roots"][0])
        with main.transaction() as c:
            for value in selected_values:
                assert erase(adapter, c, fence(value), owner, value["target_roots"][0])
        assert main.connection.total_changes == changes
        assert dict(main.fetchone("SELECT * FROM ai_run WHERE id=?", (selected["id"],))) == original_run
        assert dict(main.fetchone("SELECT * FROM conversation WHERE id=?", (cid,))) == original_chat
        backup.execute("BEGIN")
        for value in selected_values:
            assert erase(adapter, backup, fence(value), owner, value["target_roots"][0])
        backup.commit()
        run = dict(backup.execute("SELECT * FROM ai_run WHERE id=?", (selected["id"],)).fetchone())
        assert run["status"] == "canceled" and run["updated_at"] == run["finished_at"] == NOW
        marker = parse(run["config_snapshot_json"].encode())
        assert marker["source_scope"]["purged"] is True and material["material_id"] in marker["source_scope"]["material_ids"]
        assert "coach_source_purged" not in marker
        assert main.fetchone("SELECT config_snapshot_json FROM ai_run WHERE id=?", (selected["id"],))[0] == original_marker
        assert backup.execute("SELECT content,reasoning_content,status FROM message WHERE id=?", (selected["response_message_id"],)).fetchone()[:] == ("", "", "canceled")
        assert backup.execute("SELECT summary,payload FROM context_snapshot WHERE id=?", (selected["context_snapshot_id"],)).fetchone()[:] == ("", "{}")
        assert backup.execute("SELECT content FROM message WHERE id=?", (other["response_message_id"],)).fetchone()[0] == "PRIVATE_ANSWER_unrelated"
        assert backup.execute("SELECT generated_title,status FROM conversation_title_run WHERE id=?", (other_title["id"],)).fetchone()[:] == ("KEEP GENERATED TITLE", "succeeded")
        assert dict(backup.execute("SELECT * FROM conversation WHERE id=?", (cid,)).fetchone()) == original_chat
        changes = backup.total_changes
        backup.execute("BEGIN")
        for value in selected_values:
            erase(adapter, backup, fence(value), owner, value["target_roots"][0])
        backup.commit()
        assert backup.total_changes == changes
        assert backup.execute("PRAGMA foreign_key_check").fetchone() is None
    finally:
        backup.close(); source.gate.close()


def test_absent_rows_are_idempotent_unknown_scope_is_rejected_and_other_adapters_are_untouched():
    c = sqlite3.connect(":memory:", isolation_level=None); c.row_factory = sqlite3.Row
    try:
        adapter = SimpleNamespace(_scope=lambda *_: empty())
        value = dict(legacy_origin=True, purge_id="legacy", created_at=NOW, target_roots=[])
        c.execute("BEGIN")
        for kind in ("ordinary_answer", "conversation_title_run", "question_discussion"):
            root = dict(kind=kind, object_id="missing")
            value["target_roots"] = [root]
            assert erase(adapter, c, value, "owner", root) is True
            assert erase(adapter, c, value, "owner", root) is True
        assert c.total_changes == 0
        root = dict(kind="ordinary_answer", object_id="missing")
        value["target_roots"] = [root]
        malformed = empty(); malformed["conversation"].append(dict(source_table="credentials", key={"id": "secret"}, lineage_path=[root, dict(kind="credentials", object_id="secret")]))
        adapter._scope = lambda *_: malformed
        with pytest.raises(SyncStorageError, match="scope"):
            erase(adapter, c, value, "owner", root)
        assert erase(adapter, c, dict(value, legacy_origin=False), "owner", root) is False
        assert erase(adapter, c, value, "owner", dict(kind="learning_artifact", object_id="other")) is False
        c.rollback()
    finally:
        c.close()

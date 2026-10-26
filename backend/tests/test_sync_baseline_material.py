"""Actual pre-Sync uploads and OCR erasure, without invented old bytes."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app import sync_baseline_material as native, sync_baseline_purges as legacy, sync_material
from app.material_ocr import MaterialOCR
from app.material_purge import erase_learning
from app.providers import ProviderConfig
from app.sync_canonical import encode
from app.sync_storage import SyncStorageError
from app.sync_work_unit import WorkspaceGate
from test_learning_verifications import response_transport
from test_sync_baseline_conversation import NOW, WORKSPACE, packet
from test_sync_material import worlds, upload  # noqa: F401
from test_task_materials import material_service  # noqa: F401
from test_sync_assessment import PORTABLE, TARGET


@pytest.mark.asyncio
async def test_real_erased_upload_ocr_native_facts_empty_receiver_and_unrelated_successor(worlds, tmp_path, monkeypatch):
    source, target = worlds
    uploaded = upload(source, name="PRIVATE_FILENAME.png")
    untouched = source.create({"id": "owner"}, "conversation", "chat", title="RETAINED", content="UNRELATED_BODY")
    ocr = MaterialOCR(source, None, transport=response_transport(["PRIVATE_OCR_TEXT"]))
    config = ProviderConfig(base_url="http://synthetic.invalid/v1", model="saved-model", api_key="LOCAL_SECRET")
    monkeypatch.setattr(ocr, "_runtime", lambda owner: (dict(id="LOCAL_PROVIDER", config_version=1), config, "LOCAL_MODEL"))
    started = await ocr.start({"id": "owner"}, "conversation", "chat", uploaded["id"])
    job = started["job"]["id"]
    await ocr.tasks[job]
    result = ocr.confirm({"id": "owner"}, "conversation", "chat", uploaded["id"], job, [{"number": 1, "text": "PRIVATE_OCR_TEXT"}])
    with source.db.transaction() as c:
        erase_learning(c, "owner", uploaded["material_id"], NOW)
    gate = WorkspaceGate(tmp_path / "native-material.lock")
    runtime = SimpleNamespace(workspace=WORKSPACE, gate=gate, owner_mapping={"owner": PORTABLE},
        databases={"main": source.conversations.database, "learning": source.db})
    try:
        changes = [db.connection.total_changes for db in runtime.databases.values()]
        plan = legacy.prepare(runtime)
        assert plan["blocked"] == []
        assert plan == legacy.prepare(runtime)
        assert changes == [db.connection.total_changes for db in runtime.databases.values()]
        assert len(plan["authorities"]) == 1
        authority = plan["authorities"][0]
        assert authority["target_roots"] == [dict(kind="material_root", object_id=uploaded["material_id"])]
        fences = [dict(purge_id=authority["purge_id"], workspace_id=WORKSPACE, initiator_device_id=authority["source_device_id"],
            legacy_origin=True, target_roots=authority["target_roots"], closure_rule_version=1,
            confirmed_scope_digest=authority["confirmed_scope_digest"], target_devices=["real-network-device"], created_at=authority["created_at"])]
        runtime.purges = SimpleNamespace(all_fences=lambda: fences)
        bodies = []
        for kind, identifier in (("material_version", uploaded["id"]), ("material_version", result["id"]), ("material_ocr", job)):
            with source.db.transaction() as c:
                body = native.build(runtime, c, "owner", kind, identifier)
            revision = packet(kind, body)
            native.validate_payload(revision, body)
            assert native.required_blobs(revision, body) == []
            assert all(role == "organization" for _, _, role in native.dependencies(kind, body))
            with target.db.transaction() as c:
                native.project(c, revision, body, TARGET, lambda _: pytest.fail("No lost blob can be read"), purge_fences=fences)
            count = target.db.connection.total_changes
            with target.db.transaction() as c:
                native.project(c, revision, body, TARGET, lambda _: pytest.fail("No tools"), purge_fences=fences)
            assert target.db.connection.total_changes == count
            bodies.append(body)
        assert all(word not in encode(plan) + encode(bodies) for word in (b"PRIVATE_", b"LOCAL_SECRET", b"LOCAL_PROVIDER"))
        assert bodies[0]["source_body"]["original"] == dict(version_id=uploaded["id"], purged_at=NOW)
        assert bodies[2]["source_body"]["status"] == "purged"
        assert bodies[2]["source_body"]["updated_at"] == NOW
        assert target.db.fetchone("SELECT content,purged_at FROM learning_material_original WHERE version_id=?", (uploaded["id"],))[:] == (None, NOW)
        with source.db.transaction() as c:
            safe_next = sync_material.snapshot(c, "material_version", untouched["id"], PORTABLE)
        with target.db.transaction() as c:
            sync_material.project(c, packet("material_version", safe_next, 1), safe_next, TARGET, lambda _: pytest.fail("No blob"))
        assert target.db.fetchone("SELECT content FROM learning_task_material WHERE id=?", (untouched["id"],))[0] == "UNRELATED_BODY"
        assert target.db.fetchone("PRAGMA foreign_key_check") is None
        for mutate in (lambda body: body["source_body"].update(content="RESIDUAL"),
                lambda body: body.update(unknown=True), lambda body: body["source_body"].update(material_id="wrong-root"),
                lambda body: body["private_dispositions"][0].update(unavailable_fields=[])):
            forged = deepcopy(bodies[0]); mutate(forged)
            before = target.db.connection.total_changes
            with pytest.raises(SyncStorageError), target.db.transaction() as c:
                native.project(c, packet("material_version", forged), forged, TARGET, lambda _: pytest.fail("No blob"), purge_fences=fences)
            assert target.db.connection.total_changes == before
        before = target.db.connection.total_changes
        with pytest.raises(SyncStorageError), target.db.transaction() as c:
            native.project(c, packet("material_version", bodies[0]), bodies[0], "foreign-owner", lambda _: b"", purge_fences=fences)
        assert target.db.connection.total_changes == before
        with source.db.transaction() as c:
            c.execute("UPDATE learning_task_material SET content='RESIDUAL' WHERE id=?", (uploaded["id"],))
        damaged = legacy.prepare(runtime)
        assert any(item["reason"] == "incomplete_material_erasure" for item in damaged["blocked"])
        assert damaged["authorities"] == []
    finally:
        gate.close()

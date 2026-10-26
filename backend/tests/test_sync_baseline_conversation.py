"""Actual legacy chat erasers, native first archives and inert SQL receivers."""
from copy import deepcopy
from types import SimpleNamespace
import hashlib
import json

import pytest

from app import sync_baseline_conversation as native, sync_conversation as chat, sync_reading as reading
from app.coach_conversation_purge import erase_learning as erase_coach_learning, erase_ordinary as erase_coach
from app.conversation_branches import create_branch
from app.material_purge import erase_learning, erase_ordinary
from app.routers.conversation_state import CurrentStatePut
from app.sync_canonical import encode
from app.sync_purge_scope import before, changed
from app.sync_storage import SyncStorageError, install_sync_schema
from test_ai_conversations import authorize, configure_provider, make_client, streaming_handler
from test_sync_conversation import send


WORKSPACE, PORTABLE, NOW = "native-chat-workspace", "portable-owner", "2030-01-01T00:00:00Z"


def packet(kind, body, schema=5, parents=()):
    raw = encode(body)
    return dict(workspace_id=WORKSPACE, kind=kind, object_id=body["id"], schema_version=schema, operation="put",
        parents=list(parents), refs=[], lineage=[], origin_device_id="original-device", created_at=NOW,
        payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"))


def host(client, owner):
    runtime = SimpleNamespace(workspace=WORKSPACE, owner_mapping={owner: PORTABLE},
        databases={"main": client.app.state.database, "learning": client.app.state.materials.db}, fences=[], scopes={})
    runtime.purges = SimpleNamespace(all_fences=lambda: runtime.fences)
    runtime.history_conversation_scope = lambda fence: runtime.scopes.get(fence["purge_id"], [])
    return runtime


def fence(runtime, kind, identifier):
    value = dict(purge_id="native-" + kind + "-" + identifier, workspace_id=WORKSPACE, initiator_device_id="original-device",
        legacy_origin=True, target_roots=[dict(kind=kind, object_id=identifier)], closure_rule_version=1,
        confirmed_scope_digest="a" * 64, target_devices=["actual-A", "actual-B"], created_at=NOW)
    runtime.fences.append(value)
    return value


def mapped(runtime):
    owner = next(iter(runtime.owner_mapping))
    identity = runtime.databases["main"].fetchone("SELECT * FROM local_identity WHERE id=?", (owner,))
    with runtime.databases["learning"].transaction() as c:
        c.execute("INSERT OR IGNORE INTO local_identity VALUES (?,?,?,?,?,?)", tuple(identity))
    for db in runtime.databases.values():
        install_sync_schema(db)
        db.connection.execute("INSERT OR IGNORE INTO sync_owner_map VALUES (?,?)", (owner, PORTABLE))


def complete(client, owner, cid, key, *, material=None, parent=None):
    service = client.app.state.conversations
    run = service.prepare_run(owner, cid, content="PRIVATE_QUESTION_" + key, client_message_id=key,
        parent_message_id=parent, source_scope={"mode": "reference", "version_ids": [material["id"]]} if material else {"mode": "unspecified", "version_ids": []})["run"]
    service.finalize_run(run["id"], "succeeded", content="PRIVATE_ANSWER_" + key, reasoning_content="PRIVATE_REASON_" + key)
    return run


def clear_material(runtime, owner, material):
    main, learning = (runtime.databases[key] for key in ("main", "learning"))
    authority = fence(runtime, "material_root", material["material_id"])
    with main.transaction() as c:
        previous = before(c, owner)
        ids = erase_ordinary(c, owner, material["material_id"], NOW)
        runtime.scopes[authority["purge_id"]] = changed(c, owner, authority["target_roots"][0], previous)["conversation"]
        message_ids = [row[0] for row in c.execute("SELECT id FROM message WHERE status='canceled'")]
        chats = [row[0] for row in c.execute("SELECT DISTINCT conversation_id FROM ai_run WHERE id IN (" + ",".join("?" for _ in ids) + ")", tuple(ids))]
    with learning.transaction() as c:
        erase_learning(c, owner, material["material_id"], NOW, source_message_ids=message_ids, affected_conversation_ids=chats)
    return authority


def build(runtime, owner, kind, identifier):
    partition = "learning" if kind == "reading_state" else "main"
    db = runtime.databases[partition]
    before_changes = db.connection.total_changes
    with db.transaction() as c:
        body = native.build(runtime, c, owner, kind, identifier)
    assert db.connection.total_changes == before_changes
    return body


def anchor(source, target, owner, cid):
    row = source.databases["main"].fetchone("SELECT created_at FROM conversation WHERE id=?", (cid,))
    body = dict(owner_id=PORTABLE, id=cid, created_at=row[0])
    with target.databases["main"].transaction() as c:
        chat.project(c, packet("conversation_identity", body, 2), body, owner, lambda _: pytest.fail("No blob"))


def project(runtime, owner, kind, body, known):
    partition = "learning" if kind == "reading_state" else "main"
    with runtime.databases[partition].transaction() as c:
        native.project(runtime, c, packet(kind, body), body, owner, lambda _: pytest.fail("No blob"), purge_fences=known)


@pytest.fixture
def worlds(tmp_path):
    with make_client(tmp_path / "source", streaming_handler) as a, make_client(tmp_path / "target", streaming_handler) as b:
        authorize(a); configure_provider(a); authorize(b)
        ai, bi = a.app.state.auth.ensure_local_identity(), b.app.state.auth.ensure_local_identity()
        source, target = host(a, ai["id"]), host(b, bi["id"])
        yield a, b, source, target, ai, bi


def test_real_legacy_answer_branch_title_and_manual_chat_preserve_actual_cleared_facts(worlds, monkeypatch):
    a, _, source, target, ai, bi = worlds
    owner, receiving = ai["id"], bi["id"]
    service, db = a.app.state.conversations, source.databases["main"]
    cid = service.create_conversation(owner, title="MANUAL_TITLE_RETAINED")["conversation"]["id"]
    untouched = complete(a, owner, cid, "UNRELATED")
    other = service.create_conversation(owner, title="OTHER_CHAT")["conversation"]["id"]
    complete(a, owner, other, "OTHER_CHAT")
    material = a.app.state.materials.create(ai, "conversation", cid, title="PRIVATE_MATERIAL", content="PRIVATE_MATERIAL_BODY")
    run = complete(a, owner, cid, "TARGET", material=material)
    branch = create_branch(service, owner, cid, run["response_message_id"], "fork")
    bid = branch["conversation"]["id"]
    send(a, bid, "DERIVED_PRIVATE", "derived", parent_message_id=branch["messages"][-1]["id"])
    title = service.prepare_manual_title_run(owner, bid)["run"]["id"]
    service.mark_title_run_running(title)
    service.finalize_title_run(title, "succeeded", generated_title="PRIVATE_GENERATED_TITLE")
    clear_material(source, owner, material)
    assert all(not db.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'") for db in source.databases.values())
    runs = [row[0] for row in db.fetchall("SELECT id FROM ai_run WHERE error_kind='content_purged' ORDER BY created_at,id")]
    values = {rid: build(source, owner, "ordinary_answer", rid) for rid in runs}
    metadata = {chat_id: build(source, owner, "conversation", chat_id) for chat_id in (cid, bid)}
    assert build(source, owner, "conversation_title_run", title) is None
    assert build(source, owner, "ordinary_answer", untouched["id"]) is None
    assert build(source, owner, "conversation", other) is None
    assert metadata[cid]["source_body"]["title"] == "MANUAL_TITLE_RETAINED"
    assert not any(item["source_table"] == "conversation" for item in metadata[cid]["private_dispositions"])
    assert ("ordinary_answer", run["id"], "organization") in native.dependencies(metadata[cid])
    assert ("ordinary_answer", run["id"]) not in native.represented_objects(metadata[cid])
    for body in values.values():
        native.validate_fences(packet("ordinary_answer", body), body, source.fences)
        actual = db.fetchone("SELECT status,finished_at,updated_at,provider_kind,model FROM ai_run WHERE id=?", (body["id"],))
        assert tuple(body["source_body"][name] for name in ("status", "finished_at", "updated_at", "provider_kind", "model")) == actual[:]
        assert body["source_body"]["status"] == "canceled"
        assert "status" in next(item["unavailable_fields"] for item in body["private_dispositions"] if item["source_table"] == "ai_run")
    packed = encode([*values.values(), *metadata.values()]).decode()
    assert all(text not in packed for text in ("PRIVATE_QUESTION_TARGET", "PRIVATE_ANSWER_TARGET", "PRIVATE_MATERIAL_BODY"))
    mapped(source); mapped(target)
    for chat_id in (cid, bid):
        anchor(source, target, receiving, chat_id)
    monkeypatch.setattr("app.providers.build_provider", lambda *_args, **_kwargs: pytest.fail("No Provider execution"))
    for item in db.fetchall("SELECT r.id FROM ai_run r JOIN message m ON m.id=r.response_message_id WHERE r.conversation_id IN (?,?) ORDER BY CASE r.conversation_id WHEN ? THEN 0 ELSE 1 END,m.sequence", (cid, bid, cid)):
        rid = item[0]
        if rid in values:
            project(target, receiving, "ordinary_answer", values[rid], source.fences)
            project(target, receiving, "ordinary_answer", values[rid], source.fences)
        else:
            with db.transaction() as c:
                clean = chat.snapshot(c, "ordinary_answer", rid, PORTABLE)
            with target.databases["main"].transaction() as c:
                chat.project(c, packet("ordinary_answer", clean, 2), clean, receiving, lambda _: None)
    with db.transaction() as c:
        title_body = chat.snapshot(c, "conversation_title_run", title, PORTABLE)
    with target.databases["main"].transaction() as c:
        chat.project(c, packet("conversation_title_run", title_body, 2), title_body, receiving, lambda _: None)
    for body in metadata.values():
        project(target, receiving, "conversation", body, source.fences)
        project(target, receiving, "conversation", body, source.fences)
    receiving_db = target.databases["main"]
    assert receiving_db.fetchone("SELECT title FROM conversation WHERE id=?", (cid,))[0] == "MANUAL_TITLE_RETAINED"
    assert receiving_db.fetchone("SELECT content FROM message WHERE id=?", (untouched["response_message_id"],))[0] == "PRIVATE_ANSWER_UNRELATED"
    assert receiving_db.fetchone("SELECT content,status FROM message WHERE id=?", (run["response_message_id"],))[:] == ("", "canceled")
    assert receiving_db.fetchone("PRAGMA foreign_key_check") is None
    # A real post-clear manual metadata update continues through normal schema2.
    service.rename_conversation(owner, cid, "NEW_USER_TITLE")
    with db.transaction() as c:
        successor = chat.snapshot(c, "conversation", cid, PORTABLE)
    with receiving_db.transaction() as c:
        chat.project(c, packet("conversation", successor, 2), successor, receiving, lambda _: None)
    assert receiving_db.fetchone("SELECT title FROM conversation WHERE id=?", (cid,))[0] == "NEW_USER_TITLE"
    with pytest.raises(SyncStorageError, match="source_facts_changed"):
        project(target, receiving, "conversation", metadata[cid], source.fences)


def test_own_run_fence_accepts_actual_lost_ancestry_but_foreign_fence_and_forged_text_fail_before_writes(worlds):
    a, _, source, target, ai, bi = worlds
    owner = ai["id"]
    cid = a.app.state.conversations.create_conversation(owner, title="MANUAL")["conversation"]["id"]
    run = complete(a, owner, cid, "DIRECT")
    a.app.state.conversation_state.put(ai, "conversation", cid, CurrentStatePut(expected_revision=0,
        leaf_id=run["response_message_id"], paths={run["request_message_id"]: run["response_message_id"]},
        source_scope={"mode": "unspecified", "version_ids": []}))
    with source.databases["main"].transaction() as c:
        erase_coach(c, owner, NOW, run_ids=[run["id"]])
    fence(source, "material_root", "UNPROVABLE_ANCESTOR")
    with pytest.raises(SyncStorageError, match="fence_required|scope_unprovable"):
        build(source, owner, "ordinary_answer", run["id"])
    source.fences.clear()
    fence(source, "ordinary_answer", run["id"])
    body = build(source, owner, "ordinary_answer", run["id"])
    mapped(target); anchor(source, target, bi["id"], cid)
    for change in (lambda value: value["source_body"]["messages"][1].update(content="RESURRECTED"),
            lambda value: value["source_body"]["snapshot"].update(model={"prompt": "private"}),
            lambda value: value["source_body"].update(status="succeeded"),
            lambda value: value.update(replaces={"revision_id": "a" * 64})):
        wrong = deepcopy(body); change(wrong)
        count = target.databases["main"].connection.total_changes
        with pytest.raises(SyncStorageError):
            project(target, bi["id"], "ordinary_answer", wrong, source.fences)
        assert count == target.databases["main"].connection.total_changes
    wrong = deepcopy(body); wrong["owner_id"] = wrong["source_body"]["owner_id"] = "FOREIGN"
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        project(target, bi["id"], "ordinary_answer", wrong, source.fences)
    project(target, bi["id"], "ordinary_answer", body, source.fences)
    # The run eraser clears its response only. Its surviving question stays a
    # content reference even when the saved path also selects that response.
    selected = build(source, owner, "reading_state", reading.state_id("conversation", cid))
    assert ("message", run["request_message_id"], "content") in native.dependencies(selected)
    assert ("message", run["response_message_id"], "organization") in native.dependencies(selected)
    project(target, bi["id"], "reading_state", selected, source.fences)


def test_actual_title_eraser_has_native_own_identity_without_fabricated_inputs_or_success(worlds):
    a, _, source, target, ai, bi = worlds
    owner = ai["id"]
    service = a.app.state.conversations
    cid = service.create_conversation(owner, title="manual")["conversation"]["id"]
    run = complete(a, owner, cid, "TITLE")
    title = service.prepare_manual_title_run(owner, cid)["run"]["id"]
    service.mark_title_run_running(title)
    service.finalize_title_run(title, "succeeded", generated_title="PRIVATE_TITLE_TO_ERASE")
    with source.databases["main"].transaction() as c:
        erase_coach(c, owner, NOW, run_ids=[run["id"]])
    fence(source, "conversation_title_run", title)
    body = build(source, owner, "conversation_title_run", title)
    assert body["source_body"]["input_message_ids"] == [] and body["source_body"]["status"] == "superseded"
    assert "input_message_ids" in body["private_dispositions"][0]["unavailable_fields"]
    assert "PRIVATE_TITLE_TO_ERASE" not in encode(body).decode() and "replaces" not in body
    mapped(target); anchor(source, target, bi["id"], cid)
    project(target, bi["id"], "conversation_title_run", body, source.fences)
    project(target, bi["id"], "conversation_title_run", body, source.fences)
    row = target.databases["main"].fetchone("SELECT status,input_message_ids_json,generated_title,finished_at FROM conversation_title_run WHERE id=?", (title,))
    assert row[:] == ("superseded", "[]", None, NOW)


def test_retained_reading_keeps_unrelated_selection_and_requires_actual_material_tombstone_then_successor(worlds):
    a, b, source, target, ai, bi = worlds
    owner, receiving = ai["id"], bi["id"]
    cid = a.app.state.conversations.create_conversation(owner, title="reading")["conversation"]["id"]
    untouched = complete(a, owner, cid, "READING_UNRELATED")
    material = a.app.state.materials.create(ai, "conversation", cid, title="PRIVATE_SOURCE", content="PRIVATE_MATERIAL")
    complete(a, owner, cid, "READING_PURGED", material=material)
    states = a.app.state.conversation_state
    states.put(ai, "conversation", cid, CurrentStatePut(expected_revision=0, leaf_id=untouched["response_message_id"], paths={},
        source_scope={"mode": "reference", "version_ids": [material["id"]]}))
    db = source.databases["learning"]
    # Retained legacy external-tool parameters are actually removed by the
    # business eraser. No source snapshot or pre-erasure Revision is created.
    with db.transaction() as c:
        c.execute("UPDATE learning_conversation_current_state SET search_override_json=? WHERE owner_id=? AND scope_id=?",
            (json.dumps(dict(mode="external", service_id="device-local-service", parameters={"q": "PRIVATE_SEARCH"})), owner, cid))
    clear_material(source, owner, material)
    identifier = reading.state_id("conversation", cid)
    body = build(source, owner, "reading_state", identifier)
    actual = db.fetchone("SELECT * FROM learning_conversation_current_state WHERE owner_id=? AND scope_id=?", (owner, cid))
    assert body["state"]["leaf_id"] == untouched["response_message_id"] and body["state"]["revision"] == actual["revision"]
    assert body["state"]["updated_at"] == actual["updated_at"] == NOW
    assert body["state"]["search_override"] == {"mode": "external"}
    assert any(item["unavailable_fields"] == ["search_override.parameters"] for item in body["private_dispositions"])
    assert "PRIVATE_SEARCH" not in encode(body).decode() and body["message_tombstones"] == []
    assert ("material_version", material["id"], "organization") in native.dependencies(body)
    assert ("message", untouched["response_message_id"], "content") in native.dependencies(body)
    assert all(not store.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'") for store in source.databases.values())
    mapped(source); mapped(target); anchor(source, target, receiving, cid)
    with source.databases["main"].transaction() as c:
        clean = chat.snapshot(c, "ordinary_answer", untouched["id"], PORTABLE)
    with target.databases["main"].transaction() as c:
        chat.project(c, packet("ordinary_answer", clean, 2), clean, receiving, lambda _: None)
    before_changes = target.databases["learning"].connection.total_changes
    with pytest.raises(SyncStorageError, match="material_tombstone_required"):
        project(target, receiving, "reading_state", body, source.fences)
    assert before_changes == target.databases["learning"].connection.total_changes
    retained = dict(db.fetchone("SELECT * FROM learning_task_material WHERE id=?", (material["id"],)))
    retained["owner_id"] = receiving
    with target.databases["learning"].transaction() as c:
        c.execute("INSERT INTO learning_task_material(" + ",".join(retained) + ") VALUES(" + ",".join("?" for _ in retained) + ")", tuple(retained.values()))
    project(target, receiving, "reading_state", body, source.fences)
    current = dict(target.databases["learning"].fetchone("SELECT * FROM learning_conversation_current_state WHERE owner_id=? AND scope_id=?", (receiving, cid)))
    project(target, receiving, "reading_state", body, source.fences)
    assert dict(target.databases["learning"].fetchone("SELECT * FROM learning_conversation_current_state WHERE owner_id=? AND scope_id=?", (receiving, cid))) == current
    from app.learning_domain import DomainError
    with pytest.raises(DomainError):
        b.app.state.materials.freeze(bi, "conversation", cid, {"mode": "reference", "version_ids": [material["id"]]})
    states.put(ai, "conversation", cid, CurrentStatePut(expected_revision=actual["revision"], leaf_id=untouched["response_message_id"], paths={},
        source_scope={"mode": "unspecified", "version_ids": []}, search_override={"mode": "off"}))
    with db.transaction() as c:
        successor = reading.snapshot(c, "reading_state", identifier, PORTABLE)
    with target.databases["learning"].transaction() as c:
        reading.project(c, packet("reading_state", successor, 1), successor, receiving, lambda _: None)
    with pytest.raises(SyncStorageError, match="successor_selected"):
        project(target, receiving, "reading_state", body, source.fences)
    # A parameters-only old mutation has no missing portable bytes: normal
    # schema1 already omits local tool parameters. It needs no guessed ancestry.
    with db.transaction() as c:
        c.execute("UPDATE learning_conversation_current_state SET search_override_json=? WHERE owner_id=? AND scope_id=?",
            (json.dumps(dict(mode="external", service_id="device-local", parameters={"q": "ANOTHER_PRIVATE_SEARCH"})), owner, cid))
        erase_learning(c, owner, material["material_id"], NOW, affected_conversation_ids=[cid])
    with pytest.raises(SyncStorageError, match="reading_scope_unprovable"):
        build(source, owner, "reading_state", identifier)
    with db.transaction() as c:
        ordinary = reading.snapshot(c, "reading_state", identifier, PORTABLE)
    reading.validate_payload(packet("reading_state", ordinary, 1), ordinary)
    assert ordinary["state"]["search_override"] == {"mode": "external"}
    assert all(identifier != material["id"] for _, identifier, _ in reading.dependencies("reading_state", ordinary))
    assert "ANOTHER_PRIVATE_SEARCH" not in encode(ordinary).decode()


def test_reading_downgrades_only_exact_purged_message_and_requires_its_real_run_projection(worlds):
    a, _, source, target, ai, bi = worlds
    owner, receiving = ai["id"], bi["id"]
    cid = a.app.state.conversations.create_conversation(owner, title="reading")["conversation"]["id"]
    material = a.app.state.materials.create(ai, "conversation", cid, title="source", content="PRIVATE_SOURCE")
    run = complete(a, owner, cid, "SELECTED", material=material)
    a.app.state.conversation_state.put(ai, "conversation", cid, CurrentStatePut(expected_revision=0, leaf_id=run["response_message_id"], paths={}, source_scope={"mode": "unspecified", "version_ids": []}))
    clear_material(source, owner, material)
    identifier = reading.state_id("conversation", cid)
    body = build(source, owner, "reading_state", identifier)
    assert body["material_tombstones"] == []
    assert [item["id"] for item in body["message_tombstones"]] == [run["response_message_id"]]
    assert ("message", run["response_message_id"], "organization") in native.dependencies(body)
    mapped(target); anchor(source, target, receiving, cid)
    before_changes = target.databases["learning"].connection.total_changes
    with pytest.raises(SyncStorageError, match="message_tombstone_required"):
        project(target, receiving, "reading_state", body, source.fences)
    assert before_changes == target.databases["learning"].connection.total_changes
    answer = build(source, owner, "ordinary_answer", run["id"])
    project(target, receiving, "ordinary_answer", answer, source.fences)
    project(target, receiving, "reading_state", body, source.fences)
    wrong = deepcopy(body); wrong["message_tombstones"][0]["run_id"] = "UNRELATED_RUN"
    with pytest.raises(SyncStorageError, match="reading_scope_unprovable|message_tombstone_required"):
        project(target, receiving, "reading_state", wrong, source.fences)


def test_missing_reading_row_is_not_invented_and_real_coach_deletion_requires_its_direct_fence(worlds):
    a, _, source, target, ai, bi = worlds
    owner = ai["id"]
    cid = a.app.state.conversations.create_conversation(owner, title="never selected")["conversation"]["id"]
    assert build(source, owner, "reading_state", reading.state_id("conversation", cid)) is None
    response = a.post("/api/learning/coach/conversations", json={"request_key": "coach", "new_conversation": True})
    assert response.status_code == 200, response.text
    coach = response.json()["conversation"]["id"]
    a.app.state.conversation_state.put(ai, "conversation", coach, CurrentStatePut(expected_revision=0, leaf_id=None, paths={}, source_scope={"mode": "unspecified", "version_ids": []}))
    with source.databases["main"].transaction() as c:
        erase_coach(c, owner, NOW, conversations=[coach])
    with source.databases["learning"].transaction() as c:
        erase_coach_learning(c, owner, coach, NOW)
    identifier = reading.state_id("conversation", coach)
    with pytest.raises(SyncStorageError, match="reading_scope_unprovable"):
        build(source, owner, "reading_state", identifier)
    fence(source, "coach_conversation", coach)
    body = build(source, owner, "reading_state", identifier)
    assert body["state"] is None and body["private_dispositions"][0]["unavailable_fields"] == ["state"]
    mapped(target); anchor(source, target, bi["id"], coach)
    project(target, bi["id"], "reading_state", body, source.fences)
    assert not target.databases["learning"].fetchone("SELECT 1 FROM learning_conversation_current_state WHERE scope_id=?", (coach,))


def test_real_sql_authority_import_binds_exact_material_answer_title_and_reading(worlds, tmp_path):
    from app import sync_baseline_purges as legacy, sync_baseline_material as native_material
    from app.sync_purge_scope import load, save
    from app.sync_work_unit import WorkspaceGate
    a, _, source, target, ai, bi = worlds
    owner, receiving = ai["id"], bi["id"]
    chats = a.app.state.conversations
    cid = chats.create_conversation(owner, title="RETAINED_MANUAL")["conversation"]["id"]
    unrelated = complete(a, owner, cid, "IMPORT_UNRELATED")
    material = a.app.state.materials.create(ai, "conversation", cid, title="PRIVATE_MATERIAL", content="PRIVATE_BODY")
    erased = complete(a, owner, cid, "IMPORT_ERASED", material=material)
    title = chats.prepare_manual_title_run(owner, cid)["run"]
    chats.mark_title_run_running(title["id"])
    chats.finalize_title_run(title["id"], "succeeded", generated_title="PRIVATE_GENERATED_TITLE")
    # A later manual choice is an actual independent title fact.
    chats.rename_conversation(owner, cid, "RETAINED_MANUAL")
    a.app.state.conversation_state.put(ai, "conversation", cid, CurrentStatePut(expected_revision=0,
        leaf_id=erased["response_message_id"], paths={}, source_scope={"mode": "reference", "version_ids": [material["id"]]}))
    with source.databases["main"].transaction() as c:
        erase_ordinary(c, owner, material["material_id"], NOW)
        # The actual coach run-only eraser also clears this chat's title runs;
        # it loses material ancestry, so only its retained own-run marker proves it.
        erase_coach(c, owner, NOW, run_ids=[erased["id"]])
    with source.databases["learning"].transaction() as c:
        erase_learning(c, owner, material["material_id"], NOW)
    source.gate = WorkspaceGate(tmp_path / "import-chat.lock")
    try:
        changes = [db.connection.total_changes for db in source.databases.values()]
        plan = legacy.prepare(source)
        assert plan["blocked"] == []
        assert legacy.prepare(source) == plan
        assert changes == [db.connection.total_changes for db in source.databases.values()]
        assert b"PRIVATE_" not in encode(plan) and b"RETAINED_MANUAL" not in encode(plan)
        assert {value["target_roots"][0]["kind"] for value in plan["authorities"]} == {"material_root", "ordinary_answer", "conversation_title_run"}
        scopes = [item for value in plan["authorities"] for item in value["scopes"]["main"]["conversation"]]
        assert not any(item["key"]["id"] in {unrelated["id"], unrelated["response_message_id"], cid} for item in scopes)
        mapped(source); mapped(target)
        source.fences = [dict(purge_id=value["purge_id"], workspace_id=WORKSPACE, initiator_device_id=value["source_device_id"],
            legacy_origin=True, target_roots=value["target_roots"], closure_rule_version=1,
            confirmed_scope_digest=value["confirmed_scope_digest"], target_devices=["actual-network"], created_at=value["created_at"]) for value in plan["authorities"]]
        for value in plan["authorities"]:
            for partition, scope in value["scopes"].items():
                with source.databases[partition].transaction() as c:
                    save(c, value["purge_id"], owner, scope)
        source.history_conversation_scope = lambda fence: load(source.databases["main"].connection, fence["purge_id"], owner)["conversation"]
        answer = build(source, owner, "ordinary_answer", erased["id"])
        conversation = build(source, owner, "conversation", cid)
        generated = build(source, owner, "conversation_title_run", title["id"])
        selected = build(source, owner, "reading_state", reading.state_id("conversation", cid))
        assert conversation["source_body"]["title"] == "RETAINED_MANUAL"
        assert answer["source_body"]["status"] == "canceled"
        assert ("message", erased["response_message_id"], "organization") in native.dependencies(selected)
        anchor(source, target, receiving, cid)
        with source.databases["main"].transaction() as c:
            unrelated_body = chat.snapshot(c, "ordinary_answer", unrelated["id"], PORTABLE)
        with target.databases["main"].transaction() as c:
            chat.project(c, packet("ordinary_answer", unrelated_body, 2), unrelated_body, receiving, lambda _: pytest.fail("No blob"))
        with source.databases["learning"].transaction() as c:
            version = native_material.build(source, c, owner, "material_version", material["id"])
        with target.databases["learning"].transaction() as c:
            native_material.project(c, packet("material_version", version), version, receiving, lambda _: pytest.fail("No blob"), purge_fences=source.fences)
        for kind, body in (("ordinary_answer", answer), ("conversation_title_run", generated), ("conversation", conversation), ("reading_state", selected)):
            project(target, receiving, kind, body, source.fences)
        assert target.databases["main"].fetchone("SELECT title FROM conversation WHERE id=?", (cid,))[0] == "RETAINED_MANUAL"
        assert target.databases["main"].fetchone("SELECT content FROM message WHERE id=?", (unrelated["response_message_id"],))[0] == "PRIVATE_ANSWER_IMPORT_UNRELATED"
    finally:
        source.gate.close()


@pytest.mark.asyncio
async def test_actual_material_discussion_turn_has_exact_reading_tombstone(worlds, tmp_path):
    from app import sync_baseline_purges as legacy
    from app.core.commands import CreateLearningAction, CreateOutcome, CreateDelegation
    from app.question_discussion import QuestionDiscussionService
    from app.verification import VerificationService
    from app.conversation_state import CurrentConversationState
    from app.sync_work_unit import WorkspaceGate
    from test_learning_verifications import CHALLENGE, PASS, response_transport
    a, _, source, _, ai, _ = worlds
    owner = ai["id"]
    learning = a.app.state.learning
    principal = learning.principal(ai)
    action = learning.core.execute(principal, CreateLearningAction(title="turn", context_key="native-reading"), "turn-action")
    outcome = learning.core.execute(principal, CreateOutcome(object_description="turn", behavior="explain", context_key="native-reading"), "turn-outcome")
    delegation = learning.core.execute(principal, CreateDelegation(action_id=action["id"], outcome_id=outcome["id"], boundaries="typed", stop_conditions="explain", expected_version=1), "turn-delegation")
    service = VerificationService(learning, a.app.state.conversations, transport=response_transport([CHALLENGE, PASS]))
    current = await service.start(ai, dict(action_id=action["id"], delegation_id=delegation["id"], mode="ai_challenge"), "turn-verification")
    current = await service.submit(ai, current["id"], dict(responses={"q1": "typed answer"}, request_key="turn-answer"))
    current = await service.evaluate(ai, current["id"], current["latest_submission_id"], "turn-evaluate")
    discussions = QuestionDiscussionService(service)
    discussion = discussions.create(ai, current["id"], current["latest_submission_id"], "q1", "native-reading-turn")
    material = a.app.state.materials.create(ai, "discussion", discussion["id"], title="PRIVATE_SOURCE", content="PRIVATE_TEXT")
    service.transport = response_transport(['{"history_query":null}', 'PRIVATE_TURN_ANSWER'])
    sent = await discussions.send(ai, discussion["id"], "PRIVATE_TURN_QUESTION", "native-turn", source_scope={"mode": "reference", "version_ids": [material["id"]]})
    tid = sent["turns"][0]["id"]
    states = CurrentConversationState(a.app.state.materials, a.app.state.conversations, discussions, None)
    states.put(ai, "discussion", discussion["id"], CurrentStatePut(expected_revision=0, leaf_id=tid, paths={}, source_scope={"mode": "reference", "version_ids": [material["id"]]}))
    with source.databases["learning"].transaction() as c:
        erase_learning(c, owner, material["material_id"], NOW)
    source.gate = WorkspaceGate(tmp_path / "native-turn.lock")
    try:
        plan = legacy.prepare(source)
        assert plan["blocked"] == []
        authority = next(value for value in plan["authorities"] if value["target_roots"] == [dict(kind="material_root", object_id=material["material_id"])])
        assert {item["source_table"] for item in authority["scopes"]["learning"]["assessment"]} == {"learning_discussion_turn", "learning_question_discussion"}
        source.fences = [dict(purge_id=value["purge_id"], workspace_id=WORKSPACE, initiator_device_id=value["source_device_id"], legacy_origin=True,
            target_roots=value["target_roots"], closure_rule_version=1, confirmed_scope_digest=value["confirmed_scope_digest"], target_devices=["actual-network"], created_at=value["created_at"]) for value in plan["authorities"]]
        body = build(source, owner, "reading_state", reading.state_id("discussion", discussion["id"]))
        assert body["turn_tombstones"] == [dict(id=tid, discussion_id=discussion["id"], purged_at=NOW)]
        assert ("learning_discussion_turn", tid, "organization") in native.dependencies(body)
        mapped(source)
        changes = source.databases["learning"].connection.total_changes
        project(source, owner, "reading_state", body, source.fences)
        assert source.databases["learning"].connection.total_changes == changes
        forged = deepcopy(body); forged["turn_tombstones"] = []
        forged["private_dispositions"] = [item for item in forged["private_dispositions"] if all(node["kind"] != "learning_discussion_turn" for node in item["lineage_path"])]
        with pytest.raises(SyncStorageError, match="turn_tombstone_required"):
            project(source, owner, "reading_state", forged, source.fences)
        assert source.databases["learning"].connection.total_changes == changes
    finally:
        source.gate.close()


def test_native_question_reclear_view_keeps_original_known_status_and_rejects_unwrapped_schema5(worlds):
    from app.sync_canonical import revision_id
    a, _, source, target, ai, bi = worlds
    owner = ai["id"]
    cid = a.app.state.conversations.create_conversation(owner, title="MANUAL")["conversation"]["id"]
    run = complete(a, owner, cid, "RETAINED_QUESTION")
    with source.databases["main"].transaction() as c:
        erase_coach(c, owner, NOW, run_ids=[run["id"]])
    fence(source, "ordinary_answer", run["id"])
    original = build(source, owner, "ordinary_answer", run["id"])
    value = deepcopy(original)
    later = "2031-01-01T00:00:00Z"
    with source.databases["main"].transaction() as c:
        erase_coach(c, owner, later, conversations=[cid])
    authority = fence(source, "coach_conversation", cid)
    authority["created_at"] = later
    message = value["source_body"]["messages"][0]
    assert message["status"] == "complete"
    message.update(content="", reasoning_content="")
    value["private_dispositions"].append(dict(source_table="message", key={"id": message["id"]}, fields=["content", "reasoning_content"],
        unavailable_fields=[], purge_id=authority["purge_id"], purged_at=later,
        lineage_path=[authority["target_roots"][0], dict(kind="message", object_id=message["id"])]))
    value["baseline_fences"] = sorted([*value["baseline_fences"], authority["purge_id"]])
    native.validate_body(value, view=True)
    with pytest.raises(SyncStorageError):
        native.validate_payload(packet("ordinary_answer", value), value)
    wrapper = value | dict(native_history=True, replaces=dict(revision_id=revision_id(packet("ordinary_answer", original)), schema_version=5, purge_ids=value["baseline_fences"]))
    native.validate_fences(packet("ordinary_answer", wrapper, 3, [wrapper["replaces"]["revision_id"]]), wrapper, source.fences)
    assert message["status"] == "complete" and message["updated_at"] == original["source_body"]["messages"][0]["updated_at"]
    mapped(source); mapped(target)
    target.fences = source.fences
    anchor(source,target,bi['id'],cid)
    from app.sync_native_history import project as project_native
    with target.databases['main'].transaction() as c:
        project_native(target,c,packet('ordinary_answer',wrapper,3,[wrapper['replaces']['revision_id']]),wrapper,bi['id'],lambda _:pytest.fail('No blobs'))
    actual=target.databases['main'].fetchone('SELECT content,status,updated_at FROM message WHERE id=?',(message['id'],))
    assert actual[:]==('', 'canceled', later)
    assert wrapper['source_body']['messages'][0]['status']=='complete'

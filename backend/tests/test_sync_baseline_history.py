"""Native safe baselines from real Core facts erased before any Sync store."""
from copy import deepcopy
import hashlib
from types import SimpleNamespace

import pytest

from app import sync_baseline_history as native
from app.core.commands import (CompleteLearningAction, EndSession, PurgeArtifact, SaveTextArtifact,
                               SoftDeleteArtifact, StartSession)
from app.core.events import canonical, event_digest
from app.core.learning import LearningCore
from app.learning_domain import Principal
from app.learning_storage import open_learning_database
from app.sync_canonical import encode, parse, revision_id
from app.sync_history_redaction import endpoint
from app.sync_learning_stream import (_capture_private_v2, _validate_stream_v2, portable_event_digest,
                                      project as ordinary_project, stream_id)
from app.sync_storage import SyncStorageError, install_sync_schema
from test_sync_learning_stream import chain


SOURCE, TARGET, PORTABLE = "native-source", "native-target", "portable-owner"
WORKSPACE = "native-workspace"
LATER = "2030-01-01T00:00:00Z"


def envelopes(db, aggregate, identifier):
    result, commands, previous = [], {}, None
    for stored in db.fetchall("SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? ORDER BY aggregate_version", (SOURCE, aggregate, identifier)):
        row = dict(stored); row.pop("position")
        assert row["event_hash"] == event_digest(row)
        event = {key: value for key, value in row.items() if key != "event_hash"}
        from app.sync_event_ext import SUPPORTED_TYPES, portable_payload
        if event["event_type"] in SUPPORTED_TYPES:
            event["payload_json"] = canonical(portable_payload(event["event_type"], parse(event["payload_json"].encode())))
        item = dict(event=event, source_event_hash=row["event_hash"], source_device_id="original-source-device", previous_event_id=previous)
        item["portable_event_digest"] = portable_event_digest(item)
        result.append(item); previous = event["event_id"]
        commands[event["command_id"]] = dict(db.fetchone("SELECT * FROM learning_command WHERE id=?", (event["command_id"],)))
    return result, [commands[key] for key in sorted(commands)]


def packet(body, schema=5, parents=()):
    raw = encode(body)
    return dict(workspace_id=WORKSPACE, kind="learning_stream", object_id=body["id"], schema_version=schema,
        parents=list(parents), operation="put", payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"),
        refs=[], lineage=[], origin_device_id="original-source-device", created_at=body["events"][-1]["event"]["occurred_at"])


def fence(identifier, suffix="a", kind="learning_artifact"):
    return dict(purge_id="native-purge-" + suffix, workspace_id=WORKSPACE, initiator_device_id="migration-device",
        target_roots=[dict(kind=kind, object_id=identifier)], closure_rule_version=1,
        confirmed_scope_digest="a" * 64, target_devices=["migration-device", "receiver-device"], created_at=LATER)


def body(db, runtime, aggregate, identifier, *, base=None, selected=None):
    events, commands = envelopes(db, aggregate, identifier)
    if selected is not None:
        events = events[selected:]
        used = {item["event"]["command_id"] for item in events}
        commands = [row for row in commands if row["id"] in used]
    with db.transaction() as c:
        return native.build(runtime, c, SOURCE, base, events, commands, aggregate, identifier)


def ordinary(db, aggregate, identifier):
    events, commands = envelopes(db, aggregate, identifier)
    with db.transaction() as c:
        private = _capture_private_v2(c, SOURCE, events)
    value = dict(owner_id=PORTABLE, history_schema=2, id=stream_id(aggregate, identifier), aggregate_type=aggregate,
        aggregate_id=identifier, through_version=events[-1]["event"]["aggregate_version"], base=None,
        events=events, commands=commands, private_content=private)
    _validate_stream_v2(value)
    return packet(value, 2), value


@pytest.fixture
def world(tmp_path):
    source = open_learning_database(tmp_path / "native-source.sqlite3")
    target = open_learning_database(tmp_path / "native-target.sqlite3")
    for db, owner in ((source, SOURCE), (target, TARGET)):
        with db.transaction() as c:
            c.execute("INSERT INTO local_identity VALUES (?,?,?,?,?,?)", (owner, owner + "-device", "Synthetic", "UTC", "2025-01-01T00:00:00Z", "2025-01-01T00:00:00Z"))
    created = chain(source, SOURCE, "native")
    core, principal = created["core"], created["principal"]
    session = core.execute(principal, StartSession(delegation_id=created["delegation"], expected_version=2), "start")
    artifacts = [core.execute(principal, SaveTextArtifact(session_id=session["id"], content="NATIVE_PRIVATE_" + str(version), expected_version=version), "artifact-" + str(version))["id"] for version in (3, 4)]
    core.execute(principal, EndSession(session_id=session["id"], disposition="ended", expected_version=5), "end")
    core.execute(principal, CompleteLearningAction(action_id=created["action"], delegation_id=created["delegation"], expected_version=6), "complete")
    core.execute(principal, PurgeArtifact(artifact_id=artifacts[0], expected_version=7, confirmation="PURGE"), "purge")
    assert source.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'") is None
    known = [fence(artifacts[0])]
    runtime = SimpleNamespace(workspace=WORKSPACE, owner_mapping={SOURCE: PORTABLE},
        purges=SimpleNamespace(all_fences=lambda: known), history_private_scope=lambda _: [])
    install_sync_schema(target)
    target.connection.execute("INSERT INTO sync_owner_map VALUES (?,?)", (TARGET, PORTABLE))
    try:
        yield dict(source=source, target=target, runtime=runtime, fences=known, created=created,
                   session=session["id"], artifacts=artifacts)
    finally:
        source.close(); target.close()


def test_first_native_baseline_preserves_completed_facts_without_any_original_revision(world, monkeypatch):
    source, target, runtime = world["source"], world["target"], world["runtime"]
    saved = [dict(row) for row in source.fetchall("SELECT * FROM learning_event ORDER BY position")]
    changes = source.connection.total_changes
    value = body(source, runtime, "action", world["created"]["action"])
    revision = packet(value)
    native.validate_payload(revision, value)
    native.validate_fences(revision, value, world["fences"])
    assert source.connection.total_changes == changes
    assert source.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'") is None
    assert "replaces" not in value and "NATIVE_PRIVATE_3" not in encode(value).decode()
    assert "NATIVE_PRIVATE_4" in encode(value).decode()
    assert [item["source_event_hash"] for item in value["events"]] == [row["event_hash"] for row in saved if row["aggregate_type"] == "action"]
    purged_at = source.fetchone("SELECT purged_at FROM learning_raw_artifact WHERE artifact_id=?", (world["artifacts"][0],))[0]
    assert value["private_dispositions"][0]["purged_at"] == purged_at != LATER
    assert native.required_blobs(revision, value) == []
    assert ("learning_artifact", world["artifacts"][0]) in native.represented_objects(value)
    prerequisite = ordinary(source, "outcome", world["created"]["outcome"])
    monkeypatch.setattr(LearningCore, "execute", lambda *args, **kwargs: pytest.fail("No Core command reexecution"))
    monkeypatch.setattr("app.providers.build_provider", lambda *args, **kwargs: pytest.fail("No provider execution"))
    with target.transaction() as c:
        ordinary_project(c, *prerequisite, TARGET, lambda _: pytest.fail("No blob"))
        native.project(c, revision, value, TARGET, lambda _: pytest.fail("No blob"), purge_fences=world["fences"])
        native.project(c, revision, value, TARGET, lambda _: pytest.fail("No blob"), purge_fences=world["fences"])
    assert target.fetchone("SELECT status FROM learning_action WHERE id=?", (world["created"]["action"],))[0] == "completed"
    assert target.fetchone("SELECT status FROM learning_session WHERE id=?", (world["session"],))[0] == "ended"
    assert target.fetchone("SELECT content,content_hash,purged_at FROM learning_raw_artifact WHERE artifact_id=?", (world["artifacts"][0],))[:] == (None, None, purged_at)
    assert target.fetchone("SELECT content FROM learning_raw_artifact WHERE artifact_id=?", (world["artifacts"][1],))[0] == "NATIVE_PRIVATE_4"
    for item in value["events"]:
        local = target.fetchone("SELECT source_event_hash,revision_id FROM sync_event_origin WHERE event_id=?", (item["event"]["event_id"],))
        assert local[:] == (item["source_event_hash"], revision_id(revision))
    assert target.fetchone("PRAGMA foreign_key_check") is None
    assert [dict(row) for row in source.fetchall("SELECT * FROM learning_event ORDER BY position")] == saved


def test_no_authority_missing_rows_live_fenced_text_and_forged_metadata_are_rejected(world):
    source, runtime, known = world["source"], world["runtime"], world["fences"]
    value = body(source, runtime, "action", world["created"]["action"])
    revision = packet(value)
    with pytest.raises(SyncStorageError, match="fence_required"):
        native.validate_fences(revision, value, [])
    known.clear()
    with pytest.raises(SyncStorageError, match="purge_requires_fence|fence_required"):
        body(source, runtime, "action", world["created"]["action"])
    known.append(fence(world["artifacts"][0]))
    extra = fence(world["artifacts"][1], "b")
    with pytest.raises(SyncStorageError, match="residual_body_fenced"):
        native.validate_fences(revision, value, [*known, extra])
    known.append(extra)
    with pytest.raises(SyncStorageError, match="residual_body_fenced"):
        body(source, runtime, "action", world["created"]["action"])
    known.pop()
    bad = deepcopy(value); bad["private_dispositions"][0]["lineage_path"][-1]["object_id"] = "forged-private-key"
    with pytest.raises(SyncStorageError, match="path"):
        native.validate_payload(packet(bad), bad)
    bad = deepcopy(value); bad["replaces"] = {"revision_id": "f" * 64}
    with pytest.raises(SyncStorageError, match="fields"):
        native.validate_payload(packet(bad), bad)
    bad_revision = deepcopy(revision); bad_revision["payload"]["sha256"] = "f" * 64
    with pytest.raises(SyncStorageError, match="digest"):
        native.validate_payload(bad_revision, value)
    bad_revision = deepcopy(revision); bad_revision["lineage"] = [known[0]["target_roots"][0]]
    with pytest.raises(SyncStorageError, match="residual_lineage_fenced"):
        native.validate_fences(bad_revision, value, known)
    with world["target"].transaction() as c:
        with pytest.raises(SyncStorageError, match="owner_mismatch"):
            native.project(c, revision, value, SOURCE, lambda _: None, purge_fences=known)
    # Model a damaged inherited database in this isolated fixture. A fence is
    # not permission to invent a private row which the source no longer has.
    source.connection.execute("PRAGMA foreign_keys=OFF")
    with source.transaction() as c:
        guard = c.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name='learning_raw_artifact' AND sql LIKE '%BEFORE DELETE%'").fetchone()
        c.execute('DROP TRIGGER "' + guard["name"] + '"')
        c.execute("DELETE FROM learning_raw_artifact WHERE artifact_id=?", (world["artifacts"][0],))
        c.execute(guard["sql"])
    source.connection.execute("PRAGMA foreign_keys=ON")
    with pytest.raises(SyncStorageError, match="private_unavailable"):
        body(source, runtime, "action", world["created"]["action"])


def test_second_actual_clear_accumulates_and_normal_v2_can_continue(world):
    source, target, runtime = world["source"], world["target"], world["runtime"]
    first = body(source, runtime, "action", world["created"]["action"])
    core, principal = world["created"]["core"], world["created"]["principal"]
    # Completed actions stay completed. An actual later visibility decision is
    # a legal V2 continuation without reopening a completed session.
    core.execute(principal, SoftDeleteArtifact(artifact_id=world["artifacts"][1], expected_version=8), "soft-delete-b")
    all_events, commands = envelopes(source, "action", world["created"]["action"])
    selected = all_events[len(first["events"]):]
    used = {entry["event"]["command_id"] for entry in selected}
    with source.transaction() as c:
        private = _capture_private_v2(c, SOURCE, selected)
    suffix = dict(owner_id=PORTABLE, history_schema=2, id=first["id"], aggregate_type="action", aggregate_id=first["aggregate_id"],
        through_version=selected[-1]["event"]["aggregate_version"],
        base=dict(event_id=first["events"][-1]["event"]["event_id"], source_event_hash=first["events"][-1]["source_event_hash"]),
        events=selected, commands=[row for row in commands if row["id"] in used], private_content=private)
    first_revision = packet(first)
    with target.transaction() as c:
        ordinary_project(c, *ordinary(source, "outcome", world["created"]["outcome"]), TARGET, lambda _: None)
        native.project(c, first_revision, first, TARGET, lambda _: None, purge_fences=world["fences"])
        ordinary_project(c, packet(suffix, 2, [revision_id(first_revision)]), suffix, TARGET, lambda _: None)
    assert target.fetchone("SELECT visibility FROM learning_artifact WHERE id=?", (world["artifacts"][1],))[0] == "soft_deleted"
    assert target.fetchone("SELECT content FROM learning_raw_artifact WHERE content IS NOT NULL")[0] == "NATIVE_PRIVATE_4"
    assert "private_dispositions" not in suffix
    core.execute(principal, PurgeArtifact(artifact_id=world["artifacts"][1], expected_version=9, confirmation="PURGE"), "purge-b")
    world["fences"].append(fence(world["artifacts"][1], "b"))
    final = body(source, runtime, "action", world["created"]["action"])
    native.validate_fences(packet(final), final, world["fences"])
    assert final["baseline_fences"] == ["native-purge-a", "native-purge-b"]
    assert len(first["private_dispositions"]) == 1 and len(final["private_dispositions"]) == 2
    assert final["private_content"] == []
    assert final["events"][:len(first["events"])] == first["events"]


def test_real_path_and_derived_commitment_require_the_recorded_scope(world):
    from app.core.organization_commands import CreatePlan
    from app.core.path_commands import SavePathDraft, ConfirmPathDecision
    from app.core.learning_paths import review
    from app.core.commitment_commands import SaveCommitmentDraft
    from app.purge_content import erase
    from app.sync_purge_scope import before, changed, load, save
    source, target, runtime = world["source"], world["target"], world["runtime"]
    core, principal = world["created"]["core"], world["created"]["principal"]
    plan = core.execute(principal, CreatePlan(title="retained-plan"), "plan")["plan_id"]
    draft = core.execute(principal, SavePathDraft(plan_id=plan, expected_revision=0, expected_organization_revision=1,
        title="ERASED_PATH_TITLE", nodes=[dict(id="n", title="ERASED_NODE")], entry_node_id="n", current_node_id="n"), "route")["draft_id"]
    with source.transaction() as c:
        reviewed = review(c, SOURCE, plan, draft)
    route = core.execute(principal, ConfirmPathDecision(plan_id=plan, draft_id=draft, expected_draft_revision=reviewed["draft_revision"],
        expected_revision=reviewed["revision"], review_key=reviewed["review_key"]), "confirm-route")["version_id"]
    promise = core.execute(principal, SaveCommitmentDraft(plan_id=plan, expected_revision=0, route_version_id=route,
        items=[], reason="ERASED_COMMITMENT_REASON"), "promise")["draft_id"]
    root = dict(kind="path_content", object_id=route)
    with source.transaction() as c:
        previous = before(c, SOURCE)
        erase(c, SOURCE, "path_content", route, "2026-10-01T00:00:00Z")
        actual_scope = changed(c, SOURCE, root, previous)
    assert source.fetchone("SELECT 1 FROM sqlite_master WHERE name LIKE 'sync_%'") is None
    purge = fence(route, "route", "path_content")
    world["fences"].append(purge)
    with pytest.raises(SyncStorageError, match="fence_required"):
        body(source, runtime, "path", plan)
    # Only control metadata is installed after the old business erasure. There
    # never was an original Sync Revision or pre-purge captured private body.
    install_sync_schema(source)
    with source.transaction() as c:
        save(c, purge["purge_id"], SOURCE, actual_scope)
    runtime.history_private_scope = lambda item: load(source.connection, item["purge_id"], SOURCE)["private"]
    path_body = body(source, runtime, "path", plan)
    commitment_body = body(source, runtime, "commitment", plan)
    assert path_body["private_content"] == commitment_body["private_content"] == []
    assert path_body["private_dispositions"][0]["key"] == dict(object_id=draft, revision=1, event_id=source.fetchone('SELECT event_id FROM learning_path_private WHERE object_id=?',(draft,))[0])
    assert commitment_body["private_dispositions"][0]["key"] == dict(kind='draft', object_id=promise, revision=1, event_id=source.fetchone('SELECT event_id FROM learning_commitment_private WHERE object_id=?',(promise,))[0])
    assert source.fetchone("SELECT COUNT(*) FROM sync_revision")[0] == 0
    with target.transaction() as c:
        ordinary_project(c, *ordinary(source, "plan_organization", plan), TARGET, lambda _: None)
        for value in (path_body, commitment_body):
            native.project(c, packet(value), value, TARGET, lambda _: None, purge_fences=world["fences"])
    assert target.fetchone("SELECT purged_at FROM learning_path_version WHERE id=?", (route,))[0] == "2026-10-01T00:00:00Z"
    assert target.fetchone("SELECT status FROM learning_commitment_draft WHERE id=?", (promise,))[0] == "purged"
    assert target.fetchone("SELECT title FROM learning_plan WHERE id=?", (plan,))[0] == "retained-plan"


def test_legacy_inline_plan_fields_use_native_dispositions_with_original_hashes(world):
    from test_learning_setup import setup_command
    from app.core.plan_organization import CLEARED_TITLE
    core, principal = world["created"]["core"], world["created"]["principal"]
    created = core.execute(principal, setup_command(), "legacy-setup")
    world["fences"].append(fence(created["plan_id"], "inline", "plan_content"))
    original=world['source'].fetchone("SELECT event_hash FROM learning_event WHERE aggregate_type='setup'")[0]
    value=body(world["source"], world["runtime"], "setup", created["setup_id"])
    assert value['events'][0]['source_event_hash']==original
    assert not value['private_dispositions'] and value['inline_dispositions']
    assert parse(value['events'][0]['event']['payload_json'].encode())['plan']['title']==CLEARED_TITLE
    revision=packet(value)
    native.validate_fences(revision,value,world['fences'])
    with world['target'].transaction() as c:
        for kind in ('outcome','action'):
            ordinary_project(c,*ordinary(world['source'],kind,created[kind+'_id']),TARGET,lambda _:None)
        native.project(c,revision,value,TARGET,lambda _:None,purge_fences=world['fences'])
    assert world['target'].fetchone('SELECT title FROM learning_plan WHERE id=?',(created['plan_id'],))[0]==CLEARED_TITLE
    assert world['target'].fetchone('SELECT source_event_hash FROM sync_event_origin WHERE event_id=?',(value['events'][0]['event']['event_id'],))[0]==original

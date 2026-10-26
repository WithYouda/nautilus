"""Original manifests with body-free members and ordinary surviving projections."""
from copy import deepcopy
import hashlib

import pytest

from app.sync_capture import CaptureRuntime
from app.sync_canonical import encode, parse, revision_id
from app.sync_redaction import make_proof
from app.sync_storage import SyncStorageError, _hash
from test_sync_capture import records
from test_sync_receive import peer, deliver, groups, mixed_bundle, synthetic_bundle


def fence(root="material-root"):
    return dict(purge_id="purge-redaction", workspace_id="synthetic-workspace", initiator_device_id="device-A",
                target_roots=[dict(kind="material_root", object_id=root)], closure_rule_version=1,
                confirmed_scope_digest="a" * 64, target_devices=["device-A", "device-B"], created_at="synthetic-time")


def only_disposed_bundle(two=False):
    manifest, changes, blobs = mixed_bundle()
    doomed = changes.pop()
    manifest["members"] = [manifest["members"][-1]]
    manifest["required_payloads"] = [p for p in manifest["required_payloads"] if p["sha256"] != changes[0]["revision"]["payload"]["sha256"]]
    changes = [doomed]
    if two:
        second = deepcopy(doomed)
        second["seq"] = 2
        second["revision"]["object_id"] = "material-v2"
        second["revision_id"] = revision_id(second["revision"])
        changes.append(second)
        manifest["members"].append(dict(position=dict(stream=dict(actor_id="A", partition="learning"), seq=2),
                                         revision_id=second["revision_id"], change_digest=_hash(b"nautilus/change/3\0", second)))
    return manifest, changes, blobs


def stage_redacted(runtime, manifest, changes, blobs, proofs, *, peer_id="A"):
    runtime.receiver.receive_manifest(peer_id, manifest)
    for proof in proofs:
        runtime.receiver.receive_redaction(peer_id, proof)
    for change in changes:
        runtime.receiver.receive_change(peer_id, change)
    codecs = {value["sha256"]: value["codec"] for value in manifest["required_payloads"]}
    for sha in sorted(blobs, key=lambda value: codecs[value] != "json"):
        runtime.receiver.receive_blob(peer_id, manifest["group_id"], sha, blobs[sha])


def disposition_rows(runtime, manifest):
    result = []
    for member in manifest["members"]:
        pos = member["position"]
        store = runtime.stores[pos["stream"]["partition"]]
        row = store.db.fetchone("SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?",
                               (pos["stream"]["actor_id"], pos["stream"]["partition"], pos["seq"]))
        if row is not None:
            result.append(parse(row[0].encode()))
    return result


def test_first_seen_all_disposed_group_advances_only_after_group_commit_and_never_reads_blobs(tmp_path, monkeypatch):
    with peer(tmp_path, "B") as (_, runtime, _, _):
        manifest, changes, _ = only_disposed_bundle()
        f = fence()
        runtime.purges.accept(f)
        proof = make_proof(changes[0], f, manifest)
        stage_redacted(runtime, manifest, [], {}, [proof])
        assert runtime.receiver.frontier("A", "learning")["received"] == 1
        assert runtime.receiver.frontier("A", "learning")["applied"] == 0
        monkeypatch.setattr(runtime.receiver, "_blob", lambda *_: pytest.fail("disposed body must never be requested"))
        runtime.receiver.apply(manifest["group_id"])
        runtime.receiver.apply(manifest["group_id"])
        assert runtime.receiver.frontier("A", "learning")["applied"] == 1
        assert runtime.receiver.export_group("C", manifest["group_id"]) == (manifest, [], {})
        store = runtime.stores["learning"]
        row = store.db.fetchone("SELECT change_digest,change_cipher,published FROM sync_journal WHERE seq=1")
        assert tuple(row) == (manifest["members"][0]["change_digest"], b"", 1)
        assert store.db.fetchone("SELECT count(*) FROM sync_payload")[0] == 0
        assert store.db.fetchone("SELECT count(*) FROM sync_revision")[0] == 0
        runtime.receiver.receive_redaction("A", proof)
        runtime.receiver.receive_change("A", changes[0])
        assert store.db.fetchone("SELECT change_cipher,applied FROM sync_inbox WHERE seq=1")[:] == (b"", 1)
        assert store.next_seq() == 1


def test_mixed_group_publishes_pure_disposition_partition_and_forwards_original_manifest(tmp_path, monkeypatch):
    with peer(tmp_path / "b", "B") as (client, target, _, _), peer(tmp_path / "c", "C") as (_, third, _, _):
        manifest, changes, blobs = mixed_bundle()
        survivor, doomed = changes
        f = fence()
        target.purges.accept(f)
        third.purges.accept(f)
        proof = make_proof(doomed, f, manifest)
        keep = {survivor["revision"]["payload"]["sha256"]: blobs[survivor["revision"]["payload"]["sha256"]]}
        stage_redacted(target, manifest, [survivor], keep, [proof])
        for sha in set(blobs) - set(keep):
            with pytest.raises(SyncStorageError, match="blob_unauthorized"):
                target.receiver.receive_blob("A", manifest["group_id"], sha, blobs[sha])
        actual = target.receiver._blob
        def surviving_only(group, sha):
            assert sha in keep
            return actual(group, sha)
        monkeypatch.setattr(target.receiver, "_blob", surviving_only)
        assert all(target.receiver.frontier("A", part)["applied"] == 0 for part in ("main", "learning"))
        target.receiver.apply(manifest["group_id"])
        assert client.app.state.database.fetchone("SELECT title FROM conversation WHERE id='chat'")[0] == "Synthetic"
        assert client.app.state.materials.db.fetchone("SELECT count(*) FROM learning_task_material")[0] == 0
        forwarded = target.receiver.export_group("C", manifest["group_id"])
        assert forwarded == (manifest, [survivor], keep)
        assert disposition_rows(target, manifest) == [proof]
        stage_redacted(third, *forwarded, [proof], peer_id="B")
        third.receiver.apply(manifest["group_id"])
        for runtime in (target, third):
            for part in ("main", "learning"):
                assert runtime.receiver.frontier("A", part)["applied"] == 1
                assert runtime.stores[part].next_seq() == 1
        for original in changes:
            target.receiver.receive_change("A", original)
        for sha, raw in blobs.items():
            target.receiver.receive_blob("A", manifest["group_id"], sha, raw)
        assert target.receiver.db.fetchone("SELECT count(*) FROM sync_receive_blob")[0] == 0
        assert target.stores["learning"].db.fetchone("SELECT change_cipher FROM sync_journal WHERE seq=1")[0] == b""


@pytest.mark.parametrize("shared_original", [False, True])
def test_actual_material_erasure_preserves_mixed_group_and_only_live_blob_uses(tmp_path, shared_original):
    with peer(tmp_path / "a", "A") as (a, source, identity, _), peer(tmp_path / "b", "B") as (b, target, _, _):
        chat = a.app.state.conversations.create_conversation(identity["id"], title="Synthetic")["conversation"]["id"]
        removed_raw = b"SHARED ORIGINAL" if shared_original else b"ERASE THIS"
        kept_raw = b"SHARED ORIGINAL" if shared_original else b"RETAIN THIS"
        with source.source_units.operation():
            doomed = a.app.state.materials.create(identity, "conversation", chat, title="Erase", content="Erase content", original=(removed_raw, "erase.txt", "text/plain"))
            keep = a.app.state.materials.create(identity, "conversation", chat, title="Keep", content="Keep content", original=(kept_raw, "keep.txt", "text/plain"))
        conversation_group = records(source, "main", "conversation")[-1]["group_id"]
        deliver(target, source.receiver.export_group("B", conversation_group))
        group = records(source, "learning", "material_version")[-1]["group_id"]
        original, originals, blobs = source.receiver.export_group("B", group)
        deleted = next(ch for ch in originals if ch["revision"]["object_id"] == doomed["id"])
        kept = next(ch for ch in originals if ch["revision"]["object_id"] == keep["id"])
        f = fence(doomed["material_id"])
        source.purges.accept(f)
        target.purges.accept(f)
        forwarded = source.receiver.export_group("B", group)
        assert forwarded[0] == original
        assert forwarded[1] == [change for change in originals if change["revision_id"] != deleted["revision_id"]]
        assert deleted["revision"]["payload"]["sha256"] not in forwarded[2]
        proofs = disposition_rows(source, original)
        stage_redacted(target, *forwarded, proofs)
        target.receiver.apply(group)
        assert b.app.state.materials.db.fetchone("SELECT 1 FROM learning_task_material WHERE id=?", (doomed["id"],)) is None
        assert b.app.state.materials.db.fetchone("SELECT 1 FROM learning_task_material WHERE id=?", (keep["id"],)) is not None
        with pytest.raises(SyncStorageError, match="blob_unauthorized"):
            source.receiver.export_blob("B", group, deleted["revision"]["payload"]["sha256"])
        raw = (b"SHARED ORIGINAL" if shared_original else b"ERASE THIS")
        sha = hashlib.sha256(raw).hexdigest()
        if shared_original:
            assert source.receiver.export_blob("B", group, sha) == raw
        else:
            with pytest.raises(SyncStorageError, match="blob_unauthorized"):
                source.receiver.export_blob("B", group, sha)
        assert target.receiver.export_group("C", group) == forwarded


def test_bad_proofs_do_not_advance_missing_position_or_apply_partial_group(tmp_path):
    with peer(tmp_path, "B") as (_, runtime, _, _):
        manifest, changes, _ = only_disposed_bundle(two=True)
        f = fence()
        runtime.purges.accept(f)
        runtime.receiver.receive_manifest("A", manifest)
        proofs = [make_proof(change, f, manifest) for change in changes]
        runtime.receiver.receive_redaction("A", proofs[1])
        assert runtime.receiver.frontier("A", "learning")["received"] == 0
        original = proofs[0]
        malformed = []
        for field, value in (("group_member_index", 99), ("revision_id", "f" * 64), ("purge_id", "unknown")):
            changed = deepcopy(original); changed[field] = value; malformed.append(changed)
        changed = deepcopy(original); changed["lineage_path"][0]["object_id"] = "unrelated"; malformed.append(changed)
        changed = deepcopy(original); changed["object"]["kind"] = "unregistered"; changed["lineage_path"][-1]["kind"] = "unregistered"; malformed.append(changed)
        changed = deepcopy(original); changed["body"] = "forbidden"; malformed.append(changed)
        for changed in malformed:
            with pytest.raises(SyncStorageError):
                runtime.receiver.receive_redaction("A", changed)
            assert runtime.receiver.frontier("A", "learning")["received"] == 0
            assert runtime.receiver.frontier("A", "learning")["applied"] == 0
        with pytest.raises(SyncStorageError, match="incomplete_members"):
            runtime.receiver.apply(manifest["group_id"])
        runtime.receiver.receive_redaction("A", original)
        assert runtime.receiver.frontier("A", "learning")["received"] == 2
        runtime.receiver.apply(manifest["group_id"])
        assert runtime.receiver.frontier("A", "learning")["applied"] == 2


def test_redaction_requires_current_peer_fence_and_known_object_owner_authorization(tmp_path):
    with peer(tmp_path, "B") as (_, runtime, _, _):
        manifest, changes, _ = only_disposed_bundle()
        f = fence(); proof = make_proof(changes[0], f, manifest)
        runtime.receiver.receive_manifest("A", manifest)
        with pytest.raises(SyncStorageError, match="redaction_fence_required"):
            runtime.receiver.receive_redaction("A", proof)
        runtime.purges.accept(f)
        with pytest.raises(SyncStorageError, match="unauthorized_peer"):
            runtime.receiver.receive_redaction("revoked", proof)
        with runtime.internal(), runtime.stores["learning"].db.transaction() as c:
            c.execute("INSERT INTO sync_object_owner VALUES ('material_version',?,'other-owner')", (proof["object"]["object_id"],))
        with pytest.raises(SyncStorageError, match="owner_unauthorized"):
            runtime.receiver.receive_redaction("A", proof)
        assert runtime.receiver.frontier("A", "learning")["received"] == 0


def test_position_collision_with_original_inbox_quarantines_without_recording_proof(tmp_path):
    with peer(tmp_path, "B") as (_, runtime, _, _):
        manifest, changes, _ = only_disposed_bundle()
        f = fence(); runtime.purges.accept(f)
        other, existing, _ = synthetic_bundle(group="other-group")
        # The colliding position is in the same partition; its typed body is
        # irrelevant because reception has not yet attempted a business apply.
        existing[0]["partition"] = "learning"
        existing[0]["revision"] = deepcopy(changes[0]["revision"])
        existing[0]["revision"]["lineage"] = []
        existing[0]["revision"]["object_id"] = "unrelated-material"
        existing[0]["revision_id"] = revision_id(existing[0]["revision"])
        other["members"] = [dict(position=dict(stream=dict(actor_id="A", partition="learning"), seq=1),
                                revision_id=existing[0]["revision_id"], change_digest=_hash(b"nautilus/change/3\0", existing[0]))]
        runtime.receiver.receive_manifest("A", other)
        runtime.receiver.receive_change("A", existing[0])
        runtime.receiver.receive_manifest("A", manifest)
        with pytest.raises(SyncStorageError, match="sequence_collision"):
            runtime.receiver.receive_redaction("A", make_proof(changes[0], f, manifest))
        with runtime.internal():
            assert runtime.stores["learning"].db.fetchone("SELECT quarantined FROM sync_cursor WHERE actor_id='A'")[0] == 1
            assert runtime.stores["learning"].db.fetchone("SELECT count(*) FROM sync_redaction")[0] == 0


def test_replayed_proof_with_changed_object_quarantines_instead_of_rebinding_position(tmp_path):
    with peer(tmp_path, "B") as (_, runtime, _, _):
        manifest, changes, _ = only_disposed_bundle()
        f = fence(); runtime.purges.accept(f)
        proof = make_proof(changes[0], f, manifest)
        stage_redacted(runtime, manifest, [], {}, [proof])
        changed = deepcopy(proof)
        changed["object"]["object_id"] = "different-object"
        changed["lineage_path"][-1]["object_id"] = "different-object"
        with pytest.raises(SyncStorageError, match="sequence_collision"):
            runtime.receiver.receive_redaction("A", changed)
        with runtime.internal():
            assert disposition_rows(runtime, manifest) == [proof]


def test_unseen_late_revision_and_blob_are_rejected_before_persisting_after_erased_receipt(tmp_path):
    with peer(tmp_path,'B') as (_,runtime,_,_):
        manifest,changes,blobs=only_disposed_bundle()
        runtime.purges.accept(fence())
        before=runtime.purges.ledger.receipts()
        assert before and all(row['status']=='erased' for row in before)
        change=deepcopy(changes[0]);r=change['revision']
        body=parse(blobs[r['payload']['sha256']]);body['id']='new-after-purge'
        if body['original'] is not None:body['original']['version_id']=body['id']
        raw=encode(body)
        r['object_id']=body['id'];r['payload']=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json')
        change.update(group_id='new-late-group',seq=2,revision_id=revision_id(r))
        manifest.update(group_id=change['group_id'],members=[dict(position=dict(stream=dict(actor_id='A',partition='learning'),seq=2),
            revision_id=change['revision_id'],change_digest=_hash(b'nautilus/change/3\0',change))],
            required_payloads=[r['payload'],*[value for value in manifest['required_payloads'] if value['codec']=='raw']])
        runtime.receiver.receive_manifest('A',manifest)
        with pytest.raises(SyncStorageError,match='content_purged'):
            runtime.receiver.receive_change('A',change)
        with pytest.raises(SyncStorageError,match='incomplete_members'):
            runtime.receiver.receive_blob('A',change['group_id'],r['payload']['sha256'],raw)
        assert runtime.stores['learning'].db.fetchone('SELECT count(*) FROM sync_inbox')[0]==0
        assert runtime.receiver.db.fetchone('SELECT count(*) FROM sync_receive_blob')[0]==0
        assert runtime.purges.ledger.receipts()==before


@pytest.mark.parametrize("boundary", ["receive_planned", "receive_partition_main", "receive_publish_learning"])
def test_mixed_disposition_recovery_keeps_all_partitions_and_original_digests(tmp_path, boundary):
    class Crash(BaseException):
        pass
    with peer(tmp_path, "B") as (client, runtime, _, options):
        manifest, changes, blobs = mixed_bundle()
        survivor, doomed = changes
        f = fence(); runtime.purges.accept(f)
        proof = make_proof(doomed, f, manifest)
        live = {survivor["revision"]["payload"]["sha256"]: blobs[survivor["revision"]["payload"]["sha256"]]}
        stage_redacted(runtime, manifest, [survivor], live, [proof])
        def crash(at):
            if at == boundary:
                raise Crash()
        runtime.receiver.fault = crash
        with pytest.raises(Crash):
            runtime.receiver.apply(manifest["group_id"])
        assert not runtime.gate.ready
        runtime.close()
        resumed = CaptureRuntime(client.app.state.materials, **options)
        try:
            assert resumed.gate.ready
            assert resumed.receiver.export_group("C", manifest["group_id"]) == (manifest, [survivor], live)
            for part in ("main", "learning"):
                assert resumed.receiver.frontier("A", part)["applied"] == 1
                assert resumed.stores[part].next_seq() == 1
            assert disposition_rows(resumed, manifest) == [proof]
        finally:
            resumed.close()


def transfer_groups(source,target):
    pending=[source.receiver.export_group('B',group) for group in groups(source)]
    while pending:
        progress=False
        for bundle in pending[:]:
            try:
                deliver(target,bundle)
            except SyncStorageError as error:
                if any(reason in str(error) for reason in ('dependency_missing','dependency_unavailable')):
                    continue
                raise
            pending.remove(bundle);progress=True
        assert progress,'Every typed dependency must have an available group'


def test_legacy_nested_task_reference_and_personal_records_project_between_owners(tmp_path):
    from test_plans import plan_payload
    with peer(tmp_path/'a','A') as (a,source,identity,_), peer(tmp_path/'b','B') as (b,target,other,_):
        response=a.post('/api/plans/manual',json=plan_payload())
        assert response.status_code==201,response.text
        task=response.json()['subjects'][0]['topics'][0]['tasks'][0]
        assert a.post('/api/tasks/'+task['id']+'/timer',json=dict(action='start',timer_mode='count_up')).status_code==200
        assert a.post('/api/tasks/'+task['id']+'/complete').status_code==200
        with a.app.state.database.transaction() as c:
            c.execute('UPDATE local_identity SET display_name=? WHERE id=?',('Synced profile',identity['id']))
        layout=[dict(id=name,visible=name!='summary') for name in ('tasks','timer','summary','context')]
        assert a.put('/api/layout',json=dict(modules=layout)).status_code==200
        assert a.post('/api/layout/templates',json=dict(name='Synthetic template')).status_code==201
        transfer_groups(source,target)
        saved=b.app.state.database.fetchone('SELECT learning_goal.identity_id,task.status FROM task JOIN topic ON topic.id=task.topic_id JOIN subject ON subject.id=topic.subject_id JOIN learning_goal ON learning_goal.id=subject.goal_id WHERE task.id=?',(task['id'],))
        assert tuple(saved)==(other['id'],'completed')
        session=b.app.state.database.fetchone('SELECT identity_id,status FROM study_session WHERE task_id=?',(task['id'],))
        assert tuple(session)==(other['id'],'completed')
        assert b.app.state.database.fetchone('SELECT display_name FROM local_identity WHERE id=?',(other['id'],))[0]=='Synced profile'
        assert b.get('/api/layout').json()['modules']==layout
        assert b.app.state.database.fetchone('SELECT identity_id FROM layout_template WHERE name=?',('Synthetic template',))[0]==other['id']
        assert {row[0] for row in target.stores['main'].db.fetchall('SELECT DISTINCT kind FROM sync_revision')} >= {
            'legacy_plan','legacy_study_session','display_profile','dashboard_layout'}
        assert target.stores['main'].next_seq()==1
        session_change=records(source,'main','legacy_study_session')[-1]
        rid=session_change['revision_id'];body=source.receiver._body(rid,{})
        with pytest.raises(SyncStorageError,match='references_incomplete'):
            target.receiver._typed_references(body,session_change['revision']|dict(refs=[]),{})


@pytest.mark.asyncio
async def test_assessment_nested_submission_reference_uses_typed_aggregate_members(tmp_path):
    from test_sync_learning_stream import chain
    from test_learning_verifications import CHALLENGE,response_transport
    with peer(tmp_path/'a','A') as (a,source,identity,_), peer(tmp_path/'b','B') as (b,target,other,_):
        created=chain(source.databases['learning'],identity['id'])
        verification=a.app.state.verification
        verification.transport=response_transport([CHALLENGE])
        current=await verification.start(identity,dict(action_id=created['action'],delegation_id=created['delegation'],session_id=None,mode='ai_challenge'),'typed-start')
        current=await verification.submit(identity,current['id'],dict(responses={'q1':'Synthetic independent answer'},request_key='typed-answer',evidence_condition='independent'))
        discussion=a.app.state.discussions.create(identity,current['id'],current['latest_submission_id'],'q1','typed-discussion')
        transfer_groups(source,target)
        assert b.app.state.materials.db.fetchone('SELECT owner_id FROM learning_verification WHERE id=?',(current['id'],))[0]==other['id']
        assert b.app.state.materials.db.fetchone('SELECT owner_id FROM learning_verification_submission WHERE id=?',(current['latest_submission_id'],))[0]==other['id']
        assert b.app.state.materials.db.fetchone('SELECT owner_id FROM learning_question_discussion WHERE id=?',(discussion['id'],))[0]==other['id']
        vrid=next(iter(target.stores['learning'].heads('verification',current['id'])))
        assert ('learning_verification_submission',current['latest_submission_id']) in target.receiver._represented(vrid,{})
        change=records(source,'learning','question_discussion')[-1]
        body=source.receiver._body(change['revision_id'],{})
        with pytest.raises(SyncStorageError,match='references_incomplete'):
            target.receiver._typed_references(body,change['revision']|dict(refs=[]),{})
        assert target.stores['learning'].next_seq()==1

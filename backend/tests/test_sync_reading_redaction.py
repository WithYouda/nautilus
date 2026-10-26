"""Actual captured reading choices become empty, reusable scope identities."""
from copy import deepcopy
import hashlib

import pytest

from app.core.commands import StartSession
from app.routers.conversation_state import CurrentStatePut
from app.sync_canonical import encode, revision_id
from app.sync_reading import state_id, project as ordinary_project, validate_payload
from app.sync_reading_redaction import (dependencies, index_replacement, prepare, project, validate_replacement)
from app.sync_redaction import make_proof
from app.sync_storage import SyncStorageError
from test_sync_capture import records, body as captured_body
from test_sync_learning_stream import chain
from test_sync_receive import deliver, peer


NOW='2026-10-26T09:00:00Z'


def source_choice(client,runtime,identity):
    chat=client.app.state.conversations.create_conversation(identity['id'],title='Reading scope')['conversation']['id']
    anchor=runtime.receiver.export_group('B',records(runtime,'main','conversation')[-1]['group_id'])
    material=client.app.state.materials.create(identity,'conversation',chat,title='Reading source',content='PRIVATE READING SOURCE')
    run=client.app.state.conversations.prepare_run(identity['id'],chat,content='Question',client_message_id='reading-clear',
        source_scope={'mode':'reference','version_ids':[material['id']]})['run']
    client.app.state.conversations.finalize_run(run['id'],'succeeded',content='Reading answer')
    service=client.app.state.conversation_state
    current=service.get(identity,'conversation',chat)
    service.put(identity,'conversation',chat,CurrentStatePut(expected_revision=current['revision'],leaf_id=run['response_message_id'],
        paths={},source_scope={'mode':'reference','version_ids':[material['id']]}))
    change=records(runtime,'learning','reading_state')[-1]
    original=(change['revision'],captured_body(runtime,'learning',change))
    manifest=runtime.receiver.export_group('B',change['group_id'])[0]
    fence=dict(purge_id='reading-clear-a',workspace_id=runtime.workspace,initiator_device_id=runtime.purges.ledger.device_id,
        target_roots=[dict(kind='material_root',object_id=material['material_id'])],closure_rule_version=1,
        confirmed_scope_digest='a'*64,target_devices=[runtime.purges.ledger.device_id],created_at=NOW)
    runtime.purges.ledger.accept_fence(fence)
    safe=prepare(runtime,fence,*original)
    authority=proof(change,manifest,fence,safe[0])
    return dict(chat=chat,anchor=anchor,material=material,run=run,change=change,original=original,manifest=manifest,
        fence=fence,safe=safe,proof=authority)


def proof(change,manifest,fence,safe):
    value=make_proof(change,fence,manifest)
    value.update(proof_version=2,replacement=dict(source_revision_id=change['revision_id'],source_revision=deepcopy(change['revision']),revision=safe))
    return value


def archive(runtime,c,pair):
    revision,body=pair;cipher=runtime.stores['learning'].cipher
    c.execute('INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)',
        (revision_id(revision),revision['kind'],revision['object_id'],cipher.seal(encode(revision))))
    c.execute('INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)',
        (revision['payload']['sha256'],len(encode(body)),'json',cipher.seal(encode(body))))


def install(runtime,owner,value):
    revision,body=value['safe'];source=value['original'][0]
    runtime.purges.ledger.accept_fence(value['fence'])
    with runtime.internal(),runtime.databases['learning'].transaction() as c:
        cipher=runtime.stores['learning'].cipher
        # The host retains only source metadata; its private choice never arrives.
        c.execute('INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)',
            (revision_id(source),source['kind'],source['object_id'],cipher.seal(encode(source))))
        archive(runtime,c,value['safe'])
        index_replacement(runtime,c,revision,body,value['proof'],runtime.purges.all_fences())
        project(runtime,c,revision,body,owner,value['proof'],runtime.purges.all_fences())
        identifier=revision_id(revision)
        c.execute('INSERT INTO sync_history_alias VALUES (?,?)',(identifier,revision_id(source)))
        c.execute('INSERT INTO sync_object_owner VALUES (?,?,?)',('reading_state',body['id'],owner))
        c.execute('INSERT INTO sync_head VALUES (?,?,?)',('reading_state',body['id'],identifier))
        c.execute('INSERT INTO sync_selected VALUES (?,?,?)',('reading_state',body['id'],identifier))
        ch=value['change']
        c.execute('INSERT INTO sync_redaction VALUES (?,?,?,?)',(ch['actor_id'],'learning',ch['seq'],encode(value['proof']).decode()))


def rehash(revision,body):
    raw=encode(body)
    return revision|dict(payload=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json'))


def test_captured_reading_choice_becomes_empty_and_new_selection_continues_without_clearing_room_link(tmp_path):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        value=source_choice(a,source,ai);safe,body=value['safe']
        validate_replacement(safe,body,value['proof'],source.purges.all_fences(),manifest=value['manifest'],
            original_revision=value['original'][0],original_body=value['original'][1])
        assert body['state'] is None and (body['id'],body['scope_id'],body['owner_id'])==(
            value['original'][1]['id'],value['chat'],'workspace-owner')
        assert all(key not in encode(body).decode() for key in ('source_scope','leaf_id','paths',value['run']['response_message_id']))
        assert safe['lineage']==[] and safe['refs']==[ref for ref in value['original'][0]['refs'] if ref['role']=='organization']
        assert dependencies(body)==[('conversation',value['chat'],'organization')]
        deliver(target,value['anchor'])
        other=b.app.state.conversations.create_conversation(bi['id'],title='Other scope')['conversation']['id']
        b.app.state.conversation_state.put(bi,'conversation',other,CurrentStatePut(expected_revision=0,leaf_id=None,
            paths={},source_scope={'mode':'unspecified','version_ids':[]}))
        created=chain(target.databases['learning'],bi['id'],'room-link')
        session=created['core'].execute(created['principal'],StartSession(delegation_id=created['delegation'],expected_version=2),'room-session')
        with target.internal(),target.databases['learning'].transaction() as c:
            c.execute('INSERT INTO learning_room_conversation VALUES (?,?,?,?)',(bi['id'],session['id'],value['chat'],NOW))
        install(target,bi['id'],value)
        db=target.databases['learning']
        assert db.fetchone('SELECT 1 FROM learning_conversation_current_state WHERE owner_id=? AND scope_id=?',(bi['id'],value['chat'])) is None
        assert db.fetchone('SELECT 1 FROM learning_conversation_current_state WHERE owner_id=? AND scope_id=?',(bi['id'],other))
        assert db.fetchone('SELECT session_id FROM learning_room_conversation WHERE conversation_id=?',(value['chat'],))[0]==session['id']
        assert db.fetchone('SELECT 1 FROM sync_payload WHERE sha256=?',(value['original'][0]['payload']['sha256'],)) is None
        fresh=b.app.state.materials.create(bi,'conversation',value['chat'],title='New source',content='SURVIVING NEW SOURCE')
        b.app.state.conversation_state.put(bi,'conversation',value['chat'],CurrentStatePut(expected_revision=0,leaf_id=None,
            paths={},source_scope={'mode':'reference','version_ids':[fresh['id']]}))
        successor=records(target,'learning','reading_state')[-1]
        assert successor['revision']['schema_version']==1 and successor['revision']['parents']==[revision_id(safe)]
        assert dict(kind='material_root',object_id=value['material']['material_id']) not in successor['revision']['lineage']
        assert dict(kind='material_root',object_id=fresh['material_id']) in successor['revision']['lineage']
        assert target.stores['learning'].heads('reading_state',body['id'])=={successor['revision_id']}
        assert b.app.state.conversation_state.get(bi,'conversation',value['chat'])['source_scope']=={'mode':'reference','version_ids':[fresh['id']]}


def test_cumulative_fences_only_add_authority_and_cannot_clear_selected_successor(tmp_path):
    with peer(tmp_path/'a','A') as (a,source,ai,_),peer(tmp_path/'b','B') as (b,target,bi,_):
        value=source_choice(a,source,ai);deliver(target,value['anchor']);install(target,bi['id'],value)
        b.app.state.conversation_state.put(bi,'conversation',value['chat'],CurrentStatePut(expected_revision=0,leaf_id=None,
            paths={},source_scope={'mode':'unspecified','version_ids':[]}))
        successor=records(target,'learning','reading_state')[-1]['revision_id']
        second=value['fence']|dict(purge_id='reading-clear-b',confirmed_scope_digest='b'*64)
        target.purges.ledger.accept_fence(second)
        second=target.purges.ledger.get_fence(second['purge_id'])
        latest=prepare(target,second,*value['safe'])
        assert latest[1]['replaces']['purge_ids']==['reading-clear-a','reading-clear-b']
        authority=proof(value['change'],value['manifest'],second,latest[0])
        with target.internal(),target.databases['learning'].transaction() as c:
            archive(target,c,latest)
            index_replacement(target,c,*latest,authority,target.purges.all_fences())
        with target.internal(),target.databases['learning'].transaction() as c:
            with pytest.raises(SyncStorageError,match='successor_selected'):
                project(target,c,*latest,bi['id'],authority,target.purges.all_fences())
            with pytest.raises(SyncStorageError,match='nonmonotonic_replacement'):
                index_replacement(target,c,*value['safe'],value['proof'],target.purges.all_fences())
        assert target.stores['learning'].heads('reading_state',latest[1]['id'])=={successor}
        assert b.app.state.conversation_state.get(bi,'conversation',value['chat'])['revision']==1


@pytest.mark.parametrize('mutation',['scope','source_metadata','member','owner','private_state'])
def test_safe_reading_rejects_forged_scope_source_member_owner_and_private_state(tmp_path,mutation):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        value=source_choice(client,runtime,identity)
        revision,body=deepcopy(value['safe']);authority=deepcopy(value['proof'])
        if mutation=='scope':
            body['scope_id']='different-scope';body['id']=state_id(body['scope_kind'],body['scope_id'])
            revision['object_id']=body['id'];revision=rehash(revision,body)
            authority['object']['object_id']=body['id'];authority['replacement']['revision']=revision
        elif mutation=='source_metadata':authority['replacement']['source_revision']['parents']=['a'*64]
        elif mutation=='member':authority['group_member_index']=len(value['manifest']['members'])
        elif mutation=='private_state':
            body['state']=value['original'][1]['state'];revision=rehash(revision,body);authority['replacement']['revision']=revision
        else:
            with runtime.internal(),runtime.databases['learning'].transaction() as c:
                with pytest.raises(SyncStorageError,match='owner_mismatch'):
                    project(runtime,c,revision,body,'foreign-owner',authority,runtime.purges.all_fences())
                body['owner_id']='foreign-workspace-owner';revision=rehash(revision,body);authority['replacement']['revision']=revision
                with pytest.raises(SyncStorageError,match='owner_mismatch'):
                    index_replacement(runtime,c,revision,body,authority,runtime.purges.all_fences())
            return
        with pytest.raises(SyncStorageError):
            validate_replacement(revision,body,authority,runtime.purges.all_fences(),manifest=value['manifest'])


def test_unrelated_fence_and_unproved_safe_projection_are_rejected(tmp_path):
    with peer(tmp_path,'A') as (client,runtime,identity,_):
        value=source_choice(client,runtime,identity)
        unrelated=value['fence']|dict(purge_id='unrelated',target_roots=[dict(kind='material_root',object_id='unrelated')])
        with pytest.raises(SyncStorageError,match='scope_unrelated'):
            prepare(runtime,unrelated,*value['original'])
        validate_payload(*value['safe'])
        with runtime.internal(),runtime.databases['learning'].transaction() as c:
            with pytest.raises(SyncStorageError,match='proof_required'):
                ordinary_project(c,*value['safe'],identity['id'],lambda _:None)

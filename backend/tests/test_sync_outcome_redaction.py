"""Real outcome services, strict surviving facts and current SQL tombstones."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app.completion import CompletionService
from app.core.learning import LearningCore
from app.delayed_follow_up import ChooseFollowUp, ScheduleFollowUp, SubmitAnswer, approved_standard
from app.purge_content import erase
from app.sync_canonical import encode, revision_id
from app.sync_evidence import validate_payload
from app.sync_outcome_redaction import (dependencies, endpoint, index_replacement, prepare, project,
    represented_objects, validate_replacement)
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore
from test_completion import OPINION, request
from test_learning_verifications import IDENTITY, create_context, verification_service
from test_sync_assessment import PORTABLE, TARGET, packet, worlds  # noqa: F401
from test_sync_evidence import apply, base, capture, delayed, seed_base, submit_initial


NOW = '2026-10-29T09:00:00Z'
NEXT = '2026-10-30T09:00:00Z'
FIELDS = {
    'learning_completion': ('content_json', 'contract_snapshot_json', 'request_fingerprint', 'purged_at'),
    'learning_completion_review': ('result_json', 'user_response', 'provider_name', 'model', 'reason', 'status', 'finished_at'),
    'learning_delayed_follow_up': ('standard_snapshot_json', 'request_fingerprint', 'history_json', 'purged_at'),
    'learning_delayed_attempt': ('answers_json', 'user_report', 'condition_json', 'submit_fingerprint', 'result_json', 'purged_at'),
    'learning_delayed_view': ('provided_at', 'displayed_at', 'after_arranging', 'purged_at'),
}


def host(db,owner):
    runtime=SimpleNamespace(workspace='synthetic-workspace',device='source-device',owner_mapping={owner:PORTABLE},
        history_fences=[],scopes={})
    runtime.stores={'learning':SyncStore(db,PayloadCipher(Fernet.generate_key()),workspace_id=runtime.workspace,
        actor_id='source-actor',device_id=runtime.device,partition='learning')}
    runtime.history_outcome_scope=lambda fence:runtime.scopes.get(fence['purge_id'],[])
    runtime.logical_reference=lambda *_args,**_kwargs:(None,[])
    return runtime


def fence(runtime,kind,identifier,suffix='a',now=NOW):
    return dict(purge_id='purge-'+suffix,workspace_id=runtime.workspace,initiator_device_id=runtime.device,
        target_roots=[dict(kind=kind,object_id=identifier)],closure_rule_version=1,
        confirmed_scope_digest=hashlib.sha256(encode([kind,identifier])).hexdigest(),
        target_devices=['source-device','target-device'],created_at=now)


def before(db):
    return {(table,row['id']):tuple(row[field] for field in fields) for table,fields in FIELDS.items()
        for row in db.fetchall('SELECT * FROM '+table)}


def scope_after(db,runtime,purge,previous):
    runtime.scopes[purge['purge_id']]=[dict(source_table=table,key={'id':identifier},
        lineage_path=[purge['target_roots'][0],endpoint(table,identifier)])
        for (table,identifier),values in before(db).items() if previous.get((table,identifier))!=values]
    runtime.history_fences.append(purge)


def proof(original,purge,safe,metadata=True):
    revision=original[0];source=revision_id(revision)
    return dict(workspace_id=revision['workspace_id'],position=dict(stream=dict(actor_id='source-actor',partition='learning'),seq=4),
        group_id='original-outcome-group',revision_id=source,object=dict(kind=revision['kind'],object_id=revision['object_id']),
        purge_id=purge['purge_id'],lineage_path=[purge['target_roots'][0],dict(kind=revision['kind'],object_id=revision['object_id'])],
        group_member_index=1,proof_version=2,replacement=dict(source_revision_id=source,revision=safe,
            **({'source_revision':deepcopy(revision)} if metadata else {})))


def archive(db,runtime,pair):
    revision,body=pair;cipher=runtime.stores['learning'].cipher
    db.connection.execute('INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)',
        (revision_id(revision),revision['kind'],revision['object_id'],cipher.seal(encode(revision))))
    db.connection.execute('INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)',
        (revision['payload']['sha256'],len(encode(body)),'json',cipher.seal(encode(body))))


def transfer(db,runtime,original,safe,purge):
    authority=proof(original,purge,safe[0])
    with db.transaction() as c:
        archive(db,runtime,safe)
        index_replacement(runtime,c,*safe,authority,runtime.history_fences)
        project(runtime,c,*safe,TARGET,authority,runtime.history_fences)


def rehash(pair,body):
    raw=encode(body)
    return pair[0] | dict(payload=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json')),body


@pytest.mark.asyncio
async def test_first_receiver_keeps_completion_and_review_facts_without_private_content(worlds,monkeypatch):
    source,target=worlds;owner=IDENTITY['id']
    context=create_context(source,start=False)
    service=CompletionService(verification_service(source,[json.dumps(OPINION)]))
    row=service.create(IDENTITY,context['delegation_id'],request('external_material'))
    row=await service.review(IDENTITY,row['id'],'review')
    service.respond(IDENTITY,row['id'],row['reviews'][0]['id'],'USER_RESPONSE_PRIVATE')
    original=capture(source,'learning_completion',row['id'])
    other=create_context(source,key='unrelated-completion',start=False)
    untouched=service.create(IDENTITY,other['delegation_id'],request(key='other').model_copy(update={'note':'UNRELATED_PRIVATE'}))
    unaffected=capture(source,'learning_completion',untouched['id'])
    seed_base(source,target)
    runtime=host(source,owner);purge=fence(runtime,'learning_completion',row['id'])
    previous=before(source)
    with source.transaction() as c:
        erase(c,owner,'completion',row['id'],NOW)
    scope_after(source,runtime,purge,previous)
    safe=prepare(runtime,purge,*original)
    with pytest.raises(SyncStorageError,match='unsupported'):
        validate_payload(safe[0] | {'schema_version':1},safe[1])
    with pytest.raises(SyncStorageError,match='scope_unrelated'):
        prepare(runtime,purge,*unaffected)
    target_runtime=host(target,TARGET);target_runtime.history_fences=[purge]
    count=target.fetchone('SELECT COUNT(*) FROM learning_event')[0]
    monkeypatch.setattr(LearningCore,'execute',lambda *_args,**_kwargs:pytest.fail('No repeated completion'))
    monkeypatch.setattr('app.completion.build_provider',lambda *_args,**_kwargs:pytest.fail('No imported review'))
    apply(target,*unaffected)
    transfer(target,target_runtime,original,safe,purge)
    body=safe[1]['source_body']
    assert body['state']['verification_kind']==original[1]['state']['verification_kind']=='external_material'
    assert body['state']['created_at']==original[1]['state']['created_at']
    assert body['reviews'][0]['status']==original[1]['reviews'][0]['status']=='succeeded'
    assert body['reviews'][0]['finished_at']==original[1]['reviews'][0]['finished_at']
    assert body['state']['content'] is None and body['state']['contract'] is None
    assert body['reviews'][0]['result'] is None and body['reviews'][0]['user_response'] is None
    assert b'USER_RESPONSE_PRIVATE' not in encode(safe[1])
    assert target.fetchone('SELECT status FROM learning_delegation WHERE id=?',(context['delegation_id'],))[0]=='completed'
    assert target.fetchone('SELECT status,reason,finished_at FROM learning_completion_review WHERE id=?',(row['reviews'][0]['id'],))[:]==('failed','completion_content_deleted',NOW)
    assert target.fetchone('SELECT content_json,contract_snapshot_json,purged_at FROM learning_completion WHERE id=?',(row['id'],))[:]==(None,None,NOW)
    assert 'UNRELATED_PRIVATE' in target.fetchone('SELECT content_json FROM learning_completion WHERE id=?',(untouched['id'],))[0]
    assert target.fetchone('SELECT COUNT(*) FROM learning_event')[0]==count
    assert target.fetchone('PRAGMA foreign_key_check') is None
    with pytest.raises(SyncStorageError,match='purged_content'):
        apply(target,*original)


def completed_delayed(source):
    created=base(source);service,row,now=delayed(source,created)
    initial=row['active_attempt_id']
    row=submit_initial(service,row)
    view=service.reveal(IDENTITY,row['id'],initial)
    service.display(IDENTITY,row['id'],view['view_id'])
    row=service.schedule(IDENTITY,row['id'],ScheduleFollowUp(due_at='2026-10-28T09:00:00Z',timezone='Asia/Shanghai',request_key='arrange'))
    now[0]='2026-10-28T09:00:00Z'
    row=service.choose(IDENTITY,row['id'],ChooseFollowUp(choice='start',request_key='start'))
    attempt=row['active_attempt_id']
    answers={item['id']:item['expected'] for item in approved_standard()['banks']['followup']}
    row=service.submit(IDENTITY,row['id'],attempt,SubmitAnswer(revision=0,answers=answers,user_report='unknown',request_key='followup-submit'))
    service.check(IDENTITY,row['id'],attempt)
    return created,capture(source,'learning_delayed_follow_up',row['id'])


def test_delayed_source_clear_keeps_completed_submission_check_and_exposure_history(worlds,monkeypatch):
    source,target=worlds;owner=IDENTITY['id']
    created,original=completed_delayed(source)
    seed_base(source,target)
    runtime=host(source,owner);purge=fence(runtime,'learning_artifact',created['artifact'])
    previous=before(source)
    with source.transaction() as c:
        erase(c,owner,'artifact',created['artifact'],NOW)
    scope_after(source,runtime,purge,previous)
    safe=prepare(runtime,purge,*original)
    # The first receiver has the source's actual tombstone identity, never its
    # plaintext, when the independently transferred safe aggregate is applied.
    with target.transaction() as c:
        erase(c,TARGET,'artifact',created['artifact'],NOW)
    target_runtime=host(target,TARGET);target_runtime.history_fences=[purge]
    monkeypatch.setattr('app.delayed_follow_up.check_answers',lambda *_:pytest.fail('No repeated checker'))
    monkeypatch.setattr(LearningCore,'execute',lambda *_args,**_kwargs:pytest.fail('No imported commands'))
    transfer(target,target_runtime,original,safe,purge)
    body=safe[1]['source_body'];saved=original[1]
    assert body['state']['status']==saved['state']['status']=='completed'
    for field in ('id','outcome_id','delegation_id','source_artifact_id','source_content_version','source_criterion_id','standard_id','due_at','timezone','arranged_at','started_at','created_at'):
        assert (body if field=='id' else body['state'])[field]==(saved if field=='id' else saved['state'])[field]
    assert body['state']['standard'] is None and body['state']['request_fingerprint'] is None
    assert [dict(item,fingerprint=None) for item in saved['state']['history']]==body['state']['history']
    for new,old in zip(body['attempts'],saved['attempts']):
        assert {field:new['submission'][field] for field in ('revision','submitted_at','submit_key','check_status','checked_at')}=={
            field:old['submission'][field] for field in ('revision','submitted_at','submit_key','check_status','checked_at')}
        assert all(new['submission'][field] is None for field in ('answers','user_report','condition','result','submit_fingerprint'))
    assert body['views']==saved['views'] and all(item['fields']==[] for item in safe[1]['private_dispositions'] if item['source_table']=='learning_delayed_view')
    assert target.fetchone('SELECT status,standard_snapshot_json,history_json,due_at FROM learning_delayed_follow_up WHERE id=?',(body['id'],))[:]==('purged',None,None,None)
    assert all(row['answers_json'] is None and row['result_json'] is None and row['check_status']=='not_checked'
        for row in target.fetchall('SELECT * FROM learning_delayed_attempt WHERE follow_up_id=?',(body['id'],)))
    assert safe[0]['lineage']==[] and all(role=='organization' for _,_,role in dependencies(safe[1]))
    assert ('learning_delayed_attempt',body['attempts'][0]['id']) in represented_objects(safe[1])
    assert target.fetchone('PRAGMA foreign_key_check') is None


def test_cumulative_outcome_authority_strict_masks_owner_and_original_fact_checks(worlds):
    source,target=worlds;owner=IDENTITY['id']
    created,original=completed_delayed(source);seed_base(source,target)
    runtime=host(source,owner);first=fence(runtime,'learning_artifact',created['artifact'])
    previous=before(source)
    with source.transaction() as c:
        erase(c,owner,'artifact',created['artifact'],NOW)
    scope_after(source,runtime,first,previous)
    safe=prepare(runtime,first,*original)
    second=fence(runtime,'learning_delayed_follow_up',original[1]['id'],'b',NEXT)
    previous=before(source)
    with source.transaction() as c:
        erase(c,owner,'delayed',original[1]['id'],NEXT)
    scope_after(source,runtime,second,previous)
    cumulative=prepare(runtime,second,*safe)
    assert cumulative[1]['replaces']['purge_ids']==['purge-a','purge-b']
    assert cumulative[1]['replaces']['revision_id']==revision_id(original[0]) and cumulative[0]['parents']==[revision_id(original[0])]
    target_runtime=host(target,TARGET);target_runtime.history_fences=[first,second]
    transfer(target,target_runtime,original,safe,first)
    transfer(target,target_runtime,original,cumulative,second)
    with pytest.raises(SyncStorageError,match='nonmonotonic'):
        transfer(target,target_runtime,original,safe,first)
    authority=proof(original,second,cumulative[0],metadata=False)
    validate_replacement(*cumulative,authority,[first,second])
    with pytest.raises(SyncStorageError,match='owner_mismatch'):
        with target.transaction() as c:
            project(target_runtime,c,*cumulative,'unrelated-owner',authority,[first,second])
    for mutate in (lambda b:b['source_body']['state'].update(standard={}),
            lambda b:b['source_body']['state']['history'][0].update(fingerprint='f'*64),
            lambda b:b['source_body']['attempts'][0]['submission'].update(answers={}),
            lambda b:b['source_body']['attempts'][0]['submission'].update(unclassified='private')):
        bad=deepcopy(cumulative[1]);mutate(bad);altered=rehash(cumulative,bad)
        with pytest.raises(SyncStorageError):
            validate_replacement(*altered,proof(original,second,altered[0]),[first,second])
    forged=deepcopy(first);forged['target_roots'][0]['object_id']='different-artifact'
    bad=deepcopy(safe[1])
    for item in bad['private_dispositions']:
        item['lineage_path'][0]=deepcopy(forged['target_roots'][0])
    altered=rehash(safe,bad)
    with pytest.raises(SyncStorageError,match='artifact_scope'):
        validate_replacement(*altered,proof(original,forged,altered[0]),[forged])
    verification=fence(runtime,'verification','actual-verification','v')
    bad=deepcopy(safe[1]);bad['replaces']['purge_ids']=['purge-v']
    for item in bad['private_dispositions']:
        item.update(purge_id='purge-v',lineage_path=[verification['target_roots'][0],
            dict(kind='learning_artifact',object_id=created['artifact']),item['lineage_path'][-1]])
    verified=rehash(safe,bad)
    validate_replacement(*verified,proof(original,verification,verified[0]),[verification])
    bad['private_dispositions'][0]['lineage_path'][1]['object_id']='other-artifact'
    altered=rehash(safe,bad)
    with pytest.raises(SyncStorageError,match='verification_artifact_scope'):
        validate_replacement(*altered,proof(original,verification,altered[0]),[verification])
    with target.transaction() as c:
        archive(target,target_runtime,original)
    bad=deepcopy(cumulative[1]);bad['source_body']['state']['status']='skipped'
    altered=rehash(cumulative,bad)
    with pytest.raises(SyncStorageError,match='source_facts_changed'):
        with target.transaction() as c:
            archive(target,target_runtime,altered)
            index_replacement(target_runtime,c,*altered,proof(original,second,altered[0]),[first,second])

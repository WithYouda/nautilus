"""Actual offline Core forks, without shared business-version clocks."""
from contextlib import ExitStack

import pytest

from app.core.commands import CorrectArtifact, CreateOutcome, EndSession, SaveTextArtifact, StartSession
from app.core.graph_commands import CreateRelation
from app.learning_domain import DomainError
from app.sync_storage import SyncStorageError
from app.sync_canonical import parse
from app.sync_conflicts import preview,resolve
from app.sync_learning_stream import stream_id
from test_sync_learning_stream import chain
from test_sync_capture import records
from test_sync_receive import deliver,groups,peer


def send_new(source,target,seen):
    for group in groups(source):
        if group not in seen:
            deliver(target,source.receiver.export_group('B',group));seen.add(group)


def test_same_artifact_offline_corrections_keep_both_facts_select_and_continue(tmp_path):
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        setup=chain(ar.databases['learning'],ai['id'],'fork')
        ac,ap=setup['core'],setup['principal']
        session=ac.execute(ap,StartSession(delegation_id=setup['delegation'],expected_version=2),'session')
        artifact=ac.execute(ap,SaveTextArtifact(session_id=session['id'],content='共同原文',expected_version=3),'original')['id']
        seen_a=set();send_new(ar,br,seen_a)
        bc=b.app.state.learning.core;bp=b.app.state.learning.principal(bi)
        ac.execute(ap,CorrectArtifact(artifact_id=artifact,content='A离线修订',expected_version=4),'offline-a')
        bc.execute(bp,CorrectArtifact(artifact_id=artifact,content='B离线修订',expected_version=4),'offline-b')
        aid=records(ar,'learning','learning_stream')[-1]['revision_id']
        bid=records(br,'learning','learning_stream')[-1]['revision_id']
        a_event=ar.databases['learning'].fetchone("SELECT * FROM learning_event WHERE event_type='artifact.corrected'")
        b_event=br.databases['learning'].fetchone("SELECT * FROM learning_event WHERE event_type='artifact.corrected'")
        a_group=records(ar,'learning','learning_stream')[-1]['group_id']
        b_group=records(br,'learning','learning_stream')[-1]['group_id']
        deliver(ar,br.receiver.export_group('A',b_group))
        deliver(br,ar.receiver.export_group('B',a_group))
        object_id=stream_id('action',setup['action'])
        for runtime,core,principal,own in ((ar,ac,ap,'A离线修订'),(br,bc,bp,'B离线修订')):
            assert runtime.stores['learning'].heads('learning_stream',object_id)=={aid,bid}
            assert core.artifact(principal,artifact)['content']==own
            rows=runtime.databases['learning'].fetchall('SELECT content_version,fact_event_id,content FROM learning_raw_artifact WHERE artifact_id=?',(artifact,))
            assert {(row['content_version'],row['content']) for row in rows}=={(1,'共同原文'),(2,'A离线修订'),(2,'B离线修订')}
            with pytest.raises(DomainError,match='artifact_version_ambiguous'):
                core.artifact(principal,artifact,2)
            assert core.artifact(principal,artifact,2,fact_event_id=b_event['event_id'])['content']=='B离线修订'
            assert runtime.databases['learning'].fetchone('PRAGMA foreign_key_check') is None
        assert ar.databases['learning'].fetchone('SELECT event_hash FROM learning_event WHERE event_id=?',(a_event['event_id'],))[0]==a_event['event_hash']
        assert ar.databases['learning'].fetchone('SELECT source_event_hash FROM sync_event_origin WHERE event_id=?',(b_event['event_id'],))[0]==b_event['event_hash']
        # A relation can cite B's actual historical revision while A's current
        # artifact remains selected. The source pin must not drift to A's head.
        other=ac.execute(ap,CreateOutcome(object_description='另一成果',behavior='比较',context_key='synthetic-context'),'other')['id']
        relation=ac.execute(ap,CreateRelation(source_outcome_id=setup['outcome'],target_outcome_id=other,
            relation_type='overlap',context_key='synthetic-context',rationale='引用B的实际修订',
            source_refs=[dict(kind='artifact',id=artifact,version=2,fact_event_id=b_event['event_id'])]),'relation-b')
        graph_record=records(ar,'learning','learning_stream')[-1]
        graph_revision=graph_record['revision'];graph_body=ar.read_archive(graph_record['revision_id'])
        assert any(ref['revision_id']==bid and ref['role']=='content' for ref in graph_revision['refs'])
        with pytest.raises(SyncStorageError,match='artifact_fact_reference_missing'):
            ar.receiver._learning_references(graph_body,graph_revision|dict(refs=[ref|dict(revision_id=aid) if ref['revision_id']==bid else ref for ref in graph_revision['refs']]),{},ai['id'])
        stored=ar.databases['learning'].fetchone('SELECT content_json FROM learning_graph_private WHERE object_id=?',(relation['id'],))
        assert parse(stored[0].encode())['source_refs'][0]['fact_event_id']==b_event['event_id']
        send_new(ar,br,seen_a)
        received=br.databases['learning'].fetchone('SELECT content_json FROM learning_graph_private WHERE object_id=?',(relation['id'],))
        assert received[0]==stored[0]
        shown=preview(ar,ai,'learning_stream',object_id)
        assert {item['revision_id'] for item in shown['versions']}=={aid,bid}
        result=resolve(ar,ai,'learning_stream',object_id,shown['heads'],bid)
        assert ac.artifact(ap,artifact)['content']=='B离线修订'
        assert ar.databases['learning'].fetchone('SELECT COUNT(*) FROM learning_event WHERE aggregate_id=? AND aggregate_version=5',(setup['action'],))[0]==2
        resolve_group=records(ar,'learning','learning_stream')[-1]['group_id']
        deliver(br,ar.receiver.export_group('B',resolve_group))
        assert bc.artifact(bp,artifact)['content']=='B离线修订'
        assert br.stores['learning'].heads('learning_stream',object_id)=={result['revision_id']}
        ac.execute(ap,CorrectArtifact(artifact_id=artifact,content='选择后的第三版',expected_version=5),'after-choice')
        later=records(ar,'learning','learning_stream')[-1]['group_id']
        deliver(br,ar.receiver.export_group('B',later))
        assert bc.artifact(bp,artifact)['content']=='选择后的第三版'
        assert bc.artifact(bp,artifact)['content_version']==3
        assert len(br.databases['learning'].fetchall('SELECT * FROM learning_raw_artifact WHERE artifact_id=?',(artifact,)))==4
        assert br.databases['learning'].fetchone('PRAGMA foreign_key_check') is None


def test_offline_sessions_retain_actual_endings_without_ending_local_session(tmp_path):
    with ExitStack() as stack:
        a,ar,ai,_=stack.enter_context(peer(tmp_path/'a','A'))
        b,br,bi,_=stack.enter_context(peer(tmp_path/'b','B'))
        setup=chain(ar.databases['learning'],ai['id'],'session-fork')
        ac,ap=setup['core'],setup['principal']
        seen_a=set();send_new(ar,br,seen_a)
        bc=b.app.state.learning.core;bp=b.app.state.learning.principal(bi)
        sa=ac.execute(ap,StartSession(delegation_id=setup['delegation'],expected_version=2),'a-start')['id']
        sb=bc.execute(bp,StartSession(delegation_id=setup['delegation'],expected_version=2),'b-start')['id']
        seen_b=set();send_new(br,ar,seen_b)
        artifact=bc.execute(bp,SaveTextArtifact(session_id=sb,content='B第一稿',expected_version=3),'b-artifact')['id']
        send_new(br,ar,seen_b)
        bc.execute(bp,CorrectArtifact(artifact_id=artifact,content='B实际修订',expected_version=4),'b-correct')
        send_new(br,ar,seen_b)
        bc.execute(bp,EndSession(session_id=sb,disposition='ended',expected_version=5),'b-end')
        send_new(br,ar,seen_b)
        adb=ar.databases['learning']
        assert adb.fetchone('SELECT status FROM learning_session WHERE id=?',(sa,))[0]=='running'
        assert dict(adb.fetchone('SELECT status,ended_at FROM learning_session WHERE id=?',(sb,)))==dict(
            br.databases['learning'].fetchone('SELECT status,ended_at FROM learning_session WHERE id=?',(sb,)))
        assert ac.artifact(ap,artifact)['content']=='B实际修订'
        historical_ref,_=ar.logical_reference('learning_artifact',artifact,'content',ai['id'])
        assert historical_ref['revision_id'] in {item['revision_id'] for item in records(br,'learning','learning_stream')}
        object_id=stream_id('action',setup['action'])
        shown=preview(ar,ai,'learning_stream',object_id)
        resolve(ar,ai,'learning_stream',object_id,shown['heads'],shown['selected'])
        ac.execute(ap,EndSession(session_id=sa,disposition='interrupted',expected_version=3),'a-end')
        send_new(ar,br,seen_a)
        for runtime in (ar,br):
            assert {tuple(row) for row in runtime.databases['learning'].fetchall(
                'SELECT id,status FROM learning_session')}=={(sa,'interrupted'),(sb,'ended')}
        ac.replay(ap)
        assert {tuple(row) for row in adb.fetchall('SELECT id,status FROM learning_session')}=={(sa,'interrupted'),(sb,'ended')}
        assert adb.fetchone('PRAGMA foreign_key_check') is None

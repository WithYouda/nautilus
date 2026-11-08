"""First-import snapshots and staged upgrade backups cannot carry executor bodies."""
from contextlib import closing
import json
import sqlite3

import pytest

from app import harness_journal
from app.initial_import_snapshot import create_initial_import_snapshot, inspect_initial_import_snapshot
from app.initial_import_stage import prepare_initial_import
from test_initial_import_snapshot import source_pair, STAMP


def discussion_history(connection, policy_marker, attempt_marker):
    connection.execute("""INSERT INTO learning_action
        (id,owner_id,title,context_key,status,version,created_at)
        VALUES ('action','owner','Synthetic action','context','open',1,?)""", (STAMP,))
    connection.execute("""INSERT INTO learning_outcome
        (id,owner_id,object_description,behavior,context_key,source,created_at)
        VALUES ('outcome','owner','Synthetic task','Explain','context','user',?)""", (STAMP,))
    connection.execute("""INSERT INTO learning_delegation
        (id,owner_id,action_id,outcome_id,contract_version,status,version,created_at)
        VALUES ('delegation','owner','action','outcome',1,'ready',1,?)""", (STAMP,))
    connection.execute("""INSERT INTO learning_verification
        (id,owner_id,action_id,delegation_id,mode,request_key,request_fingerprint,status,
         challenge_json,answer_key_json,latest_submission_id,created_at)
        VALUES ('verification','owner','action','delegation','ai_challenge','verification','hash','submitted',
                '{"questions":[{"id":"q1","prompt":"Synthetic question"}]}','{}','submission',?)""", (STAMP,))
    connection.execute("""INSERT INTO learning_verification_submission
        (id,owner_id,verification_id,request_key,request_fingerprint,content_json,created_at)
        VALUES ('submission','owner','verification','submission','hash','{"responses":{"q1":"Retained answer"}}',?)""", (STAMP,))
    connection.execute("""INSERT INTO learning_question_discussion
        (id,owner_id,verification_id,submission_id,question_id,request_key,created_at)
        VALUES ('discussion','owner','verification','submission','q1','discussion',?)""", (STAMP,))
    for identifier, status, reason in (('legacy', 'succeeded', None), ('complete', 'succeeded', None),
                                       ('interrupted', 'failed', 'interrupted')):
        snapshot = dict(model='portable-model', discussion_prompt_schema_version=1,
                        attempt_id=attempt_marker + identifier,
                        reply=dict(schema_version=1, question_id=identifier, question_version_id=identifier,
                                   parent_turn_id=None if identifier == 'legacy' else 'legacy', history_turn_ids=[]))
        if identifier != 'legacy':
            snapshot['executor'] = dict(kind='deepseek_core', version=1, policy_time=policy_marker, policy_query=policy_marker)
        if identifier == 'interrupted':
            snapshot.update(source_digest='a' * 64, current_state_revision=8,
                preparation={'version':1,'history_selection_completed':True,'sources_registered':True,
                             'presentation_decision_completed':True,'response_ready':True})
        connection.execute("""INSERT INTO learning_discussion_turn
            (id,discussion_id,request_key,user_content,assistant_content,reasoning_content,status,reason,
             provider_snapshot_json,created_at,finished_at)
            VALUES (?,'discussion',?,'Retained question','Retained reply','Retained reasoning',?,?,?,?,?)""",
                           (identifier, identifier, status, reason, json.dumps(snapshot), STAMP, STAMP))


def turns(connection):
    connection.row_factory = sqlite3.Row
    return [dict(row) for row in connection.execute('SELECT * FROM learning_discussion_turn ORDER BY id')]


@pytest.mark.parametrize('older_sender', [False, True])
@pytest.mark.parametrize('journal', ['absent', 'empty', 'populated'])
def test_executor_is_removed_from_transfer_and_stage_before_upgrade_backups(tmp_path, monkeypatch, older_sender, journal):
    marker = 'fixture-executor-body-must-not-transfer'
    policy_marker = 'fixture-discussion-policy-must-not-transfer'
    attempt_marker = 'fixture-discussion-attempt-must-not-transfer'
    source = tmp_path / 'snapshot'
    with source_pair(tmp_path, learning_version=50 if journal == 'absent' else 58) as (main, learning):
        with learning.transaction() as connection:
            discussion_history(connection, policy_marker, attempt_marker)
            if journal == 'populated':
                connection.execute('''INSERT INTO learning_harness_run
                    (owner_id,id,scope_kind,scope_id,configuration_hash,source_refs_json,host_state_json,created_at,updated_at)
                    VALUES ('owner','run','conversation','chat','hash','[]',?,?,?)''', (marker, STAMP, STAMP))
                connection.execute("INSERT INTO learning_harness_event VALUES ('owner','run','core',0,?,'hash')", (marker,))
                connection.execute("INSERT INTO learning_harness_effect VALUES ('owner','run','key','write','hash','applied',?,?,?)",
                                   (marker, STAMP, STAMP))
        original_turns = turns(learning.connection)
        source_before = tuple(learning.connection.iterdump())
        portable_turns = []
        for row in original_turns:
            snapshot = json.loads(row['provider_snapshot_json'])
            portable_turns.append(row | {'provider_snapshot_json': {key: value for key, value in snapshot.items()
                                                                   if key not in ('executor', 'attempt_id', 'source_digest',
                                                                       'current_state_revision', 'preparation')}})
        with monkeypatch.context() as old:
            if older_sender:
                old.setattr(harness_journal, 'discard_imported_execution', lambda connection: None)
            create_initial_import_snapshot(main.database_path, learning.database_path, source)
        assert turns(learning.connection) == original_turns
        assert tuple(learning.connection.iterdump()) == source_before
        if journal == 'populated':
            assert learning.fetchone('SELECT host_state_json FROM learning_harness_run')[0] == marker
            assert learning.fetchone('SELECT COUNT(*) FROM learning_harness_event')[0] == 1
    before = inspect_initial_import_snapshot(source)
    if not older_sender:
        raw = (source / 'learning.sqlite3').read_bytes()
        assert all(private.encode() not in raw for private in (marker, policy_marker, attempt_marker))
        with closing(sqlite3.connect(source / 'learning.sqlite3')) as database:
            assert [row | {'provider_snapshot_json': json.loads(row['provider_snapshot_json'])} for row in turns(database)] == portable_turns
    stage = tmp_path / 'stage'
    prepare_initial_import(source, stage, device_id='new-device')
    backups = list((stage / 'backups').rglob('*.sqlite3'))
    if journal == 'absent':
        assert backups  # Migration 50 must exercise real upgrade backups.
    for path in [stage / 'learning.sqlite3', *backups]:
        if not path.is_file():
            continue
        assert all(private.encode() not in path.read_bytes() for private in (marker, policy_marker, attempt_marker))
        with closing(sqlite3.connect(path)) as database:
            for table in ('learning_harness_run', 'learning_harness_event', 'learning_harness_effect'):
                if database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    assert database.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
            assert [row | {'provider_snapshot_json': json.loads(row['provider_snapshot_json'])} for row in turns(database)] == portable_turns
            assert database.execute('SELECT content FROM learning_material_original').fetchone()[0] == b'synthetic-original-bytes'
            assert database.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert database.execute('PRAGMA foreign_key_check').fetchone() is None
    assert inspect_initial_import_snapshot(source) == before

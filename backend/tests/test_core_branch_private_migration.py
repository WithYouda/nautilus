"""Explicit 055 -> 056 upgrade fixtures, independent of current Core writers."""

import hashlib
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest

from app.core.events import canonical, event_digest
from app.db import Database


MIGRATIONS = Path(__file__).parents[1] / 'app' / 'migrations'
STAMP = '2026-10-27T00:00:00Z'
OWNER = 'synthetic-owner'
PRIVATE_TABLES = ('learning_plan_private', 'learning_path_private', 'learning_commitment_private',
                  'learning_coach_private', 'learning_graph_private')


def body_hash(body):
    return hashlib.sha256(canonical(body).encode()).hexdigest()


def add_event(db, event_type, aggregate_type, aggregate_id, version, payload):
    event_id = str(uuid4())
    command_id = str(uuid4())
    prior = db.fetchone('''SELECT event_hash FROM learning_event WHERE owner_id=? AND aggregate_type=?
        AND aggregate_id=? AND aggregate_version=?''', (OWNER, aggregate_type, aggregate_id, version-1))
    event = dict(event_id=event_id, owner_id=OWNER, aggregate_type=aggregate_type, aggregate_id=aggregate_id,
                 aggregate_version=version, event_type=event_type, event_version=1, command_id=command_id,
                 idempotency_key=command_id, actor_id=OWNER, actor_kind='user', occurred_at=STAMP,
                 recorded_at=STAMP, payload_json=canonical(payload), metadata_json='{}', projection_version=1,
                 privacy='private', previous_hash=prior[0] if prior else None)
    event['event_hash'] = event_digest(event)
    with db.transaction() as c:
        c.execute('INSERT INTO learning_command VALUES (?,?,?,?,?,?,?,?)',
                  (command_id, OWNER, OWNER, command_id, event_type, body_hash(payload), '{}', STAMP))
        c.execute(f"INSERT INTO learning_event ({','.join(event)}) VALUES ({','.join('?' for _ in event)})", tuple(event.values()))
    return event_id


@pytest.fixture
def old_database(tmp_path):
    db = Database(tmp_path / 'learning-055.sqlite3', MIGRATIONS, migration_floor=11, migration_ceiling=55)
    with db.transaction() as c:
        c.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)', (OWNER, 'synthetic-device', 'Synthetic learner', 'UTC', STAMP, STAMP))
        c.execute('''INSERT INTO learning_plan VALUES ('plan',?,NULL,'Synthetic plan','','active',1,?,?)''', (OWNER, STAMP, STAMP))
    plan_body = dict(title='Private plan', description='Line one\nLine two 测试')
    plan_event = add_event(db, 'organization.initialized', 'plan_organization', 'plan', 1, dict(
        id='plan', cutoff_position=0, modules=[], tasks=[], children=[], new_plan=dict(goal_id=None, status='active'),
        private_refs=[dict(kind='plan', id='plan', revision=1, hash=body_hash(plan_body))],
        content_hash=body_hash({'plan:plan': plan_body})))
    path_body = dict(title='Private route', nodes=[], edges=[], entry_node_id='entry')
    path_event = add_event(db, 'path.draft_saved', 'path', 'plan', 1, dict(
        id='path-draft', plan_id='plan', intent='create', base_version_id=None, base_node_id=None,
        organization_revision=1, reference_hash='a'*64, data=dict(nodes=[], edges=[]), content_hash=body_hash(path_body)))
    commitment_body = dict(items=[], source_refs=[dict(kind='path_version', id='path-version', revision=1)])
    commitment_event = add_event(db, 'commitment.draft_saved', 'commitment', 'plan', 1, dict(
        id='commitment-draft', private=dict(kind='draft', id='commitment-draft', revision=1),
        route_version_id='path-version', source='manual', data=[], content_hash=body_hash(commitment_body)))
    coach_body = dict(inputs=dict(refs=[], context='Private coach input'))
    coach_event = add_event(db, 'coach.run_claimed', 'coach_run', 'coach-run', 1, dict(
        run_id='coach-run', scope='global', plan_id=None, trigger='manual', automatic=False,
        provider_snapshot={}, refs=[], content_hash=body_hash(coach_body)))
    feedback_body = dict(effort_minutes=20, note='Private feedback')
    feedback_event = add_event(db, 'feedback.recorded', 'feedback', 'session', 1, dict(
        id='session', private=dict(kind='feedback', id='session', revision=1), content_hash=body_hash(feedback_body)))
    with db.transaction() as c:
        c.execute('INSERT INTO learning_plan_private VALUES (?,?,?,?,?,?,?,NULL)',
                  (OWNER, 'plan', 'plan', 1, plan_event, canonical(plan_body), body_hash(plan_body)))
        c.execute('INSERT INTO learning_plan_private VALUES (?,?,?,?,?,NULL,NULL,?)',
                  (OWNER, 'module', 'purged-module', 1, plan_event, STAMP))
        c.execute('INSERT INTO learning_path_private VALUES (?,?,?,?,?,?,NULL)',
                  (OWNER, 'path-draft', 1, path_event, canonical(path_body), body_hash(path_body)))
        c.execute('''INSERT INTO learning_path_version VALUES ('path-version',?,'plan','route',NULL,NULL,NULL,'{}','path-draft',1,?,NULL)''', (OWNER, STAMP))
        c.execute('INSERT INTO learning_commitment_private VALUES (?,?,?,?,?,?,?,NULL)',
                  (OWNER, 'draft', 'commitment-draft', 1, commitment_event, canonical(commitment_body), body_hash(commitment_body)))
        c.execute('INSERT INTO learning_commitment_source VALUES (?,?,?,?,?,?,?)',
                  (OWNER, 'draft', 'commitment-draft', 1, 'path_version', 'path-version', 1))
        c.execute('INSERT INTO learning_coach_private VALUES (?,?,?,?,?,?,NULL)',
                  (OWNER, 'coach-run', 1, coach_event, canonical(coach_body), body_hash(coach_body)))
        c.execute('INSERT INTO learning_session_feedback_history VALUES (?,?,?,?,?,?)',
                  (OWNER, 'session', 1, canonical(feedback_body), feedback_event, STAMP))

    for revision in (1, 2):
        private = dict(context_key='synthetic-context', rationale=f'Private relation {revision}', uncertainty='',
                       source_refs=[dict(kind='outcome', id='outcome-a', version=1)])
        event = add_event(db, 'graph.relation_created' if revision == 1 else 'graph.relation_revised',
                          'outcome_relation', 'relation', revision, dict(
            id='relation', source_outcome_id='outcome-a', target_outcome_id='outcome-b', relation_type='overlap',
            source_kind='manual', candidate_id=None, content_hash=body_hash(private)))
        with db.transaction() as c:
            c.execute('INSERT INTO learning_graph_private VALUES (?,?,?,?,?,?,NULL)',
                      (OWNER, 'relation', 'relation', revision, canonical(private), body_hash(private)))
            c.execute('INSERT INTO learning_graph_source VALUES (?,?,?,?,?,?,?)',
                      (OWNER, 'relation', 'relation', revision, 'outcome', 'outcome-a', 1))
            c.execute('INSERT INTO learning_outcome_relation_history VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                      (OWNER, 'relation', revision, 'outcome-a', 'outcome-b', 'overlap', 'manual', None, 'active', STAMP, event))
    run_body = dict(inputs=[dict(id='outcome-a'), dict(id='outcome-b')])
    run_event = add_event(db, 'graph.run_started', 'graph_run', 'graph-run', 1, dict(
        id='graph-run', outcome_ids=['outcome-a', 'outcome-b'], provider_snapshot=dict(model='synthetic'), content_hash=body_hash(run_body)))
    candidate_body = dict(context_key='synthetic-context', rationale='Private candidate', uncertainty='', source_refs=[])
    candidate_payloads = [dict(id=value, source_outcome_id='outcome-a', target_outcome_id='outcome-b',
                              relation_type='overlap', private_hash=body_hash(candidate_body)) for value in ('candidate', 'purged-candidate')]
    finish_event = add_event(db, 'graph.run_finished', 'graph_run', 'graph-run', 2, dict(
        id='graph-run', status='succeeded', reason=None, candidates=candidate_payloads,
        content_hash=body_hash({value['id']: candidate_body for value in candidate_payloads})))
    with db.transaction() as c:
        c.execute('INSERT INTO learning_graph_private VALUES (?,?,?,?,?,?,NULL)',
                  (OWNER, 'run', 'graph-run', 1, canonical(run_body), body_hash(run_body)))
        c.execute('INSERT INTO learning_graph_private VALUES (?,?,?,?,?,?,NULL)',
                  (OWNER, 'candidate', 'candidate', 1, canonical(candidate_body), body_hash(candidate_body)))
        c.execute('INSERT INTO learning_graph_private VALUES (?,?,?,?,NULL,NULL,?)', (OWNER, 'candidate', 'purged-candidate', 1, STAMP))
        c.execute('INSERT INTO learning_graph_source VALUES (?,?,?,?,?,?,?)',
                  (OWNER, 'run', 'graph-run', 1, 'outcome', 'outcome-a', 1))
    assert db.fetchall('PRAGMA foreign_key_check') == []
    yield db
    db.close()


def snapshot(db):
    result = {}
    for table, in db.connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        columns = [r['name'] for r in db.fetchall(f'PRAGMA table_info({table})')]
        result[table] = (columns, sorted([tuple(r) for r in db.fetchall(f"SELECT {','.join(columns)} FROM {table}")], key=repr))
    return result


def upgrade(db):
    db.migration_ceiling = 56
    db._migrate(MIGRATIONS)


def test_055_to_056_preserves_rows_hashes_and_binds_actual_source_events(old_database):
    db = old_database
    before = snapshot(db)
    upgrade(db)
    for table, (columns, rows) in before.items():
        actual = sorted([tuple(r) for r in db.fetchall(f"SELECT {','.join(columns)} FROM {table}")], key=repr)
        if table == 'schema_migrations':
            actual = [r for r in actual if r[0] != '056_core_branch_private']
        assert actual == rows
    selected = [tuple(r) for r in db.fetchall('SELECT * FROM learning_event_selection ORDER BY event_id')]
    facts = [tuple(r) for r in db.fetchall('SELECT owner_id,aggregate_type,aggregate_id,aggregate_version,event_id FROM learning_event ORDER BY event_id')]
    assert selected == facts
    for private in db.fetchall('SELECT * FROM learning_graph_private'):
        event = db.fetchone('SELECT * FROM learning_event WHERE event_id=?', (private['event_id'],))
        payload = json.loads(event['payload_json'])
        if private['kind'] == 'candidate':
            assert event['event_type'] == 'graph.run_finished'
            assert private['object_id'] in {item['id'] for item in payload['candidates']}
        else:
            assert payload['id'] == private['object_id']
            assert event['aggregate_version'] == private['revision']
    for table in PRIVATE_TABLES:
        for row in db.fetchall(f'SELECT content_json,content_hash FROM {table} WHERE purged_at IS NULL'):
            assert hashlib.sha256(row['content_json'].encode()).hexdigest() == row['content_hash']
    for source_table, private_table in [('learning_graph_source', 'learning_graph_private'), ('learning_commitment_source', 'learning_commitment_private')]:
        assert db.fetchone(f'''SELECT COUNT(*) FROM {source_table} AS source JOIN {private_table} AS private
            ON private.owner_id=source.owner_id AND private.kind=source.kind AND private.object_id=source.object_id
            AND private.revision=source.revision AND private.event_id=source.private_event_id''')[0] == db.fetchone(f'SELECT COUNT(*) FROM {source_table}')[0]
    path = db.fetchone('SELECT * FROM learning_path_version')
    assert path['private_event_id'] == db.fetchone('SELECT event_id FROM learning_path_private')[0]
    assert db.fetchall('PRAGMA foreign_key_check') == []
    assert db.fetchone('PRAGMA foreign_keys')[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        db.connection.execute("UPDATE learning_event_selection SET aggregate_id='wrong-aggregate'")


def test_private_and_history_keys_accept_parallel_events_with_exact_source_binding(old_database):
    db = old_database
    upgrade(db)
    branch_ids = {}
    branch_rows = {}
    for table in PRIVATE_TABLES:
        row = dict(db.fetchone(f'SELECT * FROM {table} WHERE purged_at IS NULL'))
        event = dict(db.fetchone('SELECT * FROM learning_event WHERE event_id=?', (row['event_id'],)))
        payload = json.loads(event['payload_json'])
        branch_body = dict(text='Parallel immutable private body')
        payload['content_hash'] = body_hash(branch_body)
        branch = add_event(db, event['event_type'], event['aggregate_type'], event['aggregate_id'], event['aggregate_version'], payload)
        row.update(event_id=branch, content_json=canonical(branch_body), content_hash=body_hash(branch_body))
        with db.transaction() as c:
            c.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", tuple(row.values()))
        branch_ids[table] = branch
        branch_rows[table] = row
    for table, private in [('learning_graph_source', 'learning_graph_private'), ('learning_commitment_source', 'learning_commitment_private')]:
        bound = branch_rows[private]
        row = dict(db.fetchone(f'SELECT * FROM {table} WHERE kind=? AND object_id=? AND revision=?',
                              (bound['kind'], bound['object_id'], bound['revision'])))
        row['private_event_id'] = branch_ids[private]
        with db.transaction() as c:
            c.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", tuple(row.values()))
        with pytest.raises(sqlite3.IntegrityError):
            db.connection.execute(f'UPDATE {table} SET private_event_id=?', ('missing-private-event',))
    version = dict(db.fetchone('SELECT * FROM learning_path_version'))
    version.update(id='parallel-path-version', private_event_id=branch_ids['learning_path_private'])
    db.connection.execute(f"INSERT INTO learning_path_version ({','.join(version)}) VALUES ({','.join('?' for _ in version)})", tuple(version.values()))
    for table in ('learning_outcome_relation_history', 'learning_session_feedback_history'):
        history = dict(db.fetchone(f'SELECT * FROM {table} ORDER BY revision LIMIT 1'))
        event = dict(db.fetchone('SELECT * FROM learning_event WHERE event_id=?', (history['event_id'],)))
        history['event_id'] = add_event(db, event['event_type'], event['aggregate_type'], event['aggregate_id'], event['aggregate_version'], json.loads(event['payload_json']))
        db.connection.execute(f"INSERT INTO {table} ({','.join(history)}) VALUES ({','.join('?' for _ in history)})", tuple(history.values()))
    assert db.fetchall('PRAGMA foreign_key_check') == []


@pytest.mark.parametrize('missing_kind', ['relation', 'run', 'candidate'])
def test_missing_graph_provenance_rolls_back_entire_rebuild(old_database, missing_kind):
    db = old_database
    db.connection.execute('INSERT INTO learning_graph_private VALUES (?,?,?,?,?,?,NULL)',
                          (OWNER, missing_kind, 'orphan-private', 1, '{}', body_hash({})))
    assert_failed_upgrade_is_atomic(db)


def test_ambiguous_candidate_provenance_does_not_pick_a_run_or_rewrite_json(old_database):
    db = old_database
    original = json.loads(db.fetchone("SELECT payload_json FROM learning_event WHERE event_type='graph.run_finished'")[0])
    proposal = next(value for value in original['candidates'] if value['id'] == 'candidate')
    candidate_body = json.loads(db.fetchone("SELECT content_json FROM learning_graph_private WHERE kind='candidate' AND object_id='candidate'")[0])
    add_event(db, 'graph.run_started', 'graph_run', 'other-graph-run', 1, dict(id='other-graph-run', outcome_ids=[], provider_snapshot={}, content_hash=body_hash(dict(inputs=[]))))
    add_event(db, 'graph.run_finished', 'graph_run', 'other-graph-run', 2, dict(
        id='other-graph-run', status='succeeded', reason=None, candidates=[proposal], content_hash=body_hash({'candidate': candidate_body})))
    assert_failed_upgrade_is_atomic(db)


def test_conflicting_legacy_aggregate_version_cannot_be_auto_selected(old_database):
    db = old_database
    original = db.fetchone("SELECT * FROM learning_event WHERE event_type='graph.relation_created'")
    add_event(db, original['event_type'], original['aggregate_type'], original['aggregate_id'], original['aggregate_version'], json.loads(original['payload_json']))
    assert_failed_upgrade_is_atomic(db)


def assert_failed_upgrade_is_atomic(db):
    before = snapshot(db)
    schema_before = [tuple(r) for r in db.fetchall('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name')]
    with pytest.raises(sqlite3.IntegrityError):
        upgrade(db)
    assert snapshot(db) == before
    assert [tuple(r) for r in db.fetchall('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name')] == schema_before
    assert db.fetchone('PRAGMA foreign_keys')[0] == 1
    assert db.fetchall('PRAGMA foreign_key_check') == []

"""Actual reminder/continuity services across independent mapped owners."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import sqlite3

import pytest

from app.coach_reminders import CoachReminders, ReminderSettings
from app.completion import CompletionRequest, CompletionService
from app.continuity import ContinuityService
from app.core.commands import CreateDelegation, CreateLearningAction, CreateOutcome, EndSession, StartSession
from app.core.events import digest
from app.core.learning import LearningCore
from app.learning_domain import DomainError, Principal
from app.learning_service import LearningService
from app.learning_setup import LearningSetupService
from app.learning_storage import open_learning_database
from app.measurements import MeasurementService
from app.sync_activity_history import (dependencies, project, represented_objects, required_blobs,
                                       snapshot, validate_payload)
from app.sync_canonical import encode
from app.sync_storage import SyncStorageError, install_sync_schema
from test_learning_setup import FakeConversations, setup_command
from test_learning_verifications import IDENTITY, create_context, verification_service
from test_sync_assessment import seed_dependencies
from test_coach_reminders import reminder, settings as reminder_settings, state as reminder_state
from test_commitments import arranged


PORTABLE = 'portable-owner'
TARGET = 'receiver-owner'
NOW = '2027-03-17T08:59:00Z'


@pytest.fixture
def worlds(tmp_path):
    source = open_learning_database(tmp_path / 'source.sqlite3')
    target = open_learning_database(tmp_path / 'target.sqlite3')
    for db, owner, device in ((source, IDENTITY['id'], 'device-A'), (target, TARGET, 'device-B')):
        install_sync_schema(db)
        with db.transaction() as c:
            for identifier in (owner, 'unrelated-owner'):
                c.execute('INSERT INTO local_identity VALUES (?,?,?,?,?,?)', (identifier, identifier + '-device', 'Synthetic', 'UTC', NOW, NOW))
            c.execute('INSERT INTO sync_owner_map VALUES (?,?)', (owner, PORTABLE))
            c.execute('INSERT INTO sync_identity VALUES (1,?,?,?,?,1)', ('workspace', 'actor-' + device, device, 'learning'))
    yield source, target
    source.close(); target.close()


def packet(kind, body):
    raw = encode(body)
    return dict(workspace_id='workspace', kind=kind, object_id=body['id'], schema_version=1,
                parents=[], operation='put', payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json'),
                refs=[], lineage=[], origin_device_id=body.get('source_device_id', 'device-A'), created_at=NOW)


def capture(db, kind, identifier):
    with db.transaction() as c:
        body = snapshot(c, kind, identifier, PORTABLE)
    assert body is not None
    return packet(kind, body), body


def apply(db, kind, body, owner=TARGET):
    revision = packet(kind, body)
    with db.transaction() as c:
        project(c, revision, body, owner, lambda _: pytest.fail('No raw blobs in history'))


def reminder_service(db, owner, clock):
    service = CoachReminders(LearningService(db), clock=lambda: clock[0].isoformat().replace('+00:00', 'Z'))
    identity = {**IDENTITY, 'id': owner}
    settings = ReminderSettings(enabled=True, quiet_enabled=False, followup_enabled=False,
                                study_times=[dict(id='morning', time='09:00', weekdays=[1, 2, 3, 4, 5, 6, 7])]).model_dump(mode='json')
    service.save(identity, settings, 0, 'local-settings')
    return service, identity


def reminders(db):
    return {row['id']: dict(row) for row in db.fetchall('SELECT * FROM learning_coach_reminder')}


def test_two_device_pending_and_dispatched_history_never_dispatches_or_spends_target_budget(worlds, monkeypatch):
    source, target = worlds
    clock = [datetime.fromisoformat(NOW.replace('Z', '+00:00'))]
    first, identity = reminder_service(source, IDENTITY['id'], clock)
    second, target_identity = reminder_service(target, TARGET, clock)
    clock[0] += timedelta(minutes=1)
    due = first.view(identity)['due'][0]
    assert first.dispatch(identity, due['id'], due['revision'], 'source-dispatch')['claimed']
    packets = [capture(source, 'coach_reminder', identifier) for identifier in reminders(source)]
    assert {body['state']['status'] for _, body in packets} == {'pending', 'dispatched'}
    original = deepcopy(packets)
    with monkeypatch.context() as patch:
        patch.setattr(CoachReminders, '_sync', lambda *_: pytest.fail('Projection cannot schedule'))
        patch.setattr('app.providers.build_provider', lambda *_a, **_k: pytest.fail('Projection cannot run a model'))
        for revision, body in packets:
            validate_payload(revision, body)
            assert required_blobs(revision, body) == []
            apply(target, 'coach_reminder', body)
            apply(target, 'coach_reminder', body)
            assert capture(target, 'coach_reminder', body['id'])[1] == body
    assert packets == original
    remote = reminders(target)
    assert {row['execution_device_id'] for row in remote.values()} == {'device-A'}
    view = second.view(target_identity)
    assert view['budget']['used_today'] == 0
    assert view['due'] and view['due'][0]['id'] not in remote
    assert view['recent'][0]['id'] == due['id']
    assert second.history(target_identity)['items'][0]['id'] == due['id']
    for row in remote.values():
        with pytest.raises(DomainError, match='not_found'):
            second.dispatch(target_identity, row['id'], row['revision'], 'remote-dispatch-' + row['id'])
        with pytest.raises(DomainError, match='not_found'):
            second.resolve(target_identity, row['id'], row['source_revision'])
    local = view['due'][0]
    assert second.dispatch(target_identity, local['id'], local['revision'], 'target-dispatch')['claimed']
    with target.transaction() as c:
        c.execute('DELETE FROM learning_coach_reminder_budget')
    assert second.view(target_identity)['budget']['used_today'] == 1
    disabled = ReminderSettings().model_dump(mode='json')
    second.save(target_identity, disabled, 1, 'disable')
    assert not second.view(target_identity)['due']
    assert {key: reminders(target)[key] for key in remote} == remote
    assert target.fetchone('PRAGMA foreign_key_check') is None


def test_host_selected_reminder_body_is_not_chosen_by_remote_revision_number(worlds):
    source, target = worlds
    clock = [datetime.fromisoformat(NOW.replace('Z', '+00:00'))]
    service, identity = reminder_service(source, IDENTITY['id'], clock)
    clock[0] += timedelta(minutes=1)
    due = service.view(identity)['due'][0]
    _, body = capture(source, 'coach_reminder', due['id'])
    apply(target, 'coach_reminder', body)
    selected = deepcopy(body)
    selected['state'].update(status='suppressed', reason='merged')
    apply(target, 'coach_reminder', selected)
    assert capture(target, 'coach_reminder', due['id'])[1] == selected
    apply(target, 'coach_reminder', body)
    assert capture(target, 'coach_reminder', due['id'])[1] == body
    for field, value in (('occurrence_key', 'another-slot'), ('created_at', 'another-time')):
        changed = deepcopy(body); changed['state'][field] = value
        with pytest.raises(SyncStorageError, match='immutable_content'):
            apply(target, 'coach_reminder', changed)
    apply(source, 'coach_reminder', body, IDENTITY['id'])
    with pytest.raises(SyncStorageError, match='local_execution_conflict'):
        apply(source, 'coach_reminder', selected, IDENTITY['id'])


def test_reminder_json_whitelist_rejects_private_unknown_fields_and_false_source_hash(worlds):
    source, target = worlds
    clock = [datetime.fromisoformat(NOW.replace('Z', '+00:00'))]
    service, identity = reminder_service(source, IDENTITY['id'], clock)
    clock[0] += timedelta(minutes=1)
    _, body = capture(source, 'coach_reminder', service.view(identity)['due'][0]['id'])
    for change in ('source', 'envelope', 'source_hash', 'dispatch'):
        bad = deepcopy(body)
        if change == 'source': bad['state']['source']['credential'] = 'synthetic-rejected-value'
        if change == 'envelope': bad['execution_device_id'] = ''
        if change == 'source_hash': bad['state']['source_revision'] = '0' * 64
        if change == 'dispatch': bad['state'].update(status='dispatched', dispatched_at=None)
        with pytest.raises(SyncStorageError):
            apply(target, 'coach_reminder', bad)
    assert not reminders(target)
    bad = deepcopy(body['state']['source']); bad['unknown'] = True
    with source.transaction() as c:
        c.execute('UPDATE learning_coach_reminder SET source_json=? WHERE id=?', (encode(bad).decode(), body['id']))
        with pytest.raises(SyncStorageError, match='fields'):
            snapshot(c, 'coach_reminder', body['id'], PORTABLE)


def continuity_history(db):
    context = create_context(db, start=True)
    learning = LearningService(db)
    learning.core.execute(Principal.user(IDENTITY['id']), EndSession(session_id=context['session_id'], disposition='interrupted', expected_version=3), 'history-interrupt')
    service = ContinuityService(learning)
    card = service.get(IDENTITY)
    service.decide(IDENTITY, card['id'], 'review_card_shown', 'history-shown')
    resumed = service.decide(IDENTITY, card['id'], 'continue', 'history-continue')
    service.decide(IDENTITY, card['id'], 'entered', 'history-entered', session_id=resumed['session_id'])
    return card


def test_actual_return_review_and_usage_remap_owners_keep_ids_and_measurement_links_without_execution(worlds, monkeypatch):
    source, target = worlds
    card = continuity_history(source)
    packets = [capture(source, 'learning_return_review', card['id'])]
    packets += [capture(source, 'learning_usage_event', row[0]) for row in source.fetchall('SELECT id FROM learning_usage_event ORDER BY rowid')]
    seed_dependencies(source, target)
    before = [tuple(row) for row in target.fetchall('SELECT * FROM learning_event')]
    monkeypatch.setattr(LearningCore, 'execute', lambda *_a, **_k: pytest.fail('No history commands'))
    monkeypatch.setattr(LearningCore, 'execute_in_transaction', lambda *_a, **_k: pytest.fail('No history commands'))
    monkeypatch.setattr('app.providers.build_provider', lambda *_a, **_k: pytest.fail('No history model'))
    monkeypatch.setattr(CoachReminders, '_sync', lambda *_: pytest.fail('No history scheduling'))
    for revision, body in packets:
        apply(target, revision['kind'], body)
        apply(target, revision['kind'], body)
        assert capture(target, revision['kind'], body['id'])[1] == body
    assert [tuple(row) for row in target.fetchall('SELECT * FROM learning_event')] == before
    assert target.fetchone('PRAGMA foreign_key_check') is None
    events = list(MeasurementService(LearningService(target))._review_events(TARGET))
    assert events[0][0]['id'] == card['id'] and events[0][0]['owner_id'] == TARGET
    assert {row['request_key'] for row in events[0][1]} == {body['state']['request_key'] for revision, body in packets if revision['kind'] == 'learning_usage_event'}
    assert MeasurementService(LearningService(target))._interrupted_delegation_recovery(TARGET).value == 1
    assert ('learning_return_review', card['id']) in represented_objects('learning_return_review', packets[0][1])
    assert any(logical == 'learning_session' for logical, _, _ in dependencies('learning_return_review', packets[0][1]))


def test_usage_and_review_immutable_keys_cannot_be_renumbered_or_overwritten(worlds):
    source, target = worlds
    card = continuity_history(source)
    seed_dependencies(source, target)
    _, review = capture(source, 'learning_return_review', card['id'])
    _, usage = capture(source, 'learning_usage_event', source.fetchone('SELECT id FROM learning_usage_event')[0])
    for kind, body, field in (('learning_return_review', review, 'context_key'), ('learning_usage_event', usage, 'request_key')):
        apply(target, kind, body)
        changed = deepcopy(body); changed['state'][field] = 'changed-key'
        with pytest.raises(SyncStorageError, match='immutable_content'):
            apply(target, kind, changed)
        duplicate = deepcopy(body); duplicate['id'] = 'renumbered-history'
        with pytest.raises(SyncStorageError, match='key_collision'):
            apply(target, kind, duplicate)
        assert capture(target, kind, body['id'])[1] == body


def test_missing_or_foreign_references_and_owner_mapping_do_not_create_history(worlds):
    source, target = worlds
    card = continuity_history(source)
    _, review = capture(source, 'learning_return_review', card['id'])
    with pytest.raises(SyncStorageError, match='dependency_missing'):
        apply(target, 'learning_return_review', review)
    _, usage = capture(source, 'learning_usage_event', source.fetchone('SELECT id FROM learning_usage_event')[0])
    with pytest.raises(SyncStorageError, match='dependency_missing'):
        apply(target, 'learning_usage_event', usage)
    with pytest.raises(SyncStorageError, match='owner_mismatch'):
        apply(target, 'learning_return_review', review, 'unrelated-owner')
    seed_dependencies(source, target)
    with pytest.raises(SyncStorageError, match='dependency_missing'):
        apply(target, 'learning_usage_event', usage)
    local_core = LearningCore(target)
    unrelated = local_core.execute(Principal.user(TARGET), CreateLearningAction(title='Other synthetic action', context_key='other'), 'other-action')
    mismatch = deepcopy(review); mismatch['state']['action_id'] = unrelated['id']
    with pytest.raises(SyncStorageError, match='relationship'):
        apply(target, 'learning_return_review', mismatch)
    core = LearningCore(target)
    foreign = Principal.user('unrelated-owner')
    action = core.execute(foreign, CreateLearningAction(title='Foreign synthetic action', context_key='foreign'), 'foreign-action')
    outcome = core.execute(foreign, CreateOutcome(object_description='Foreign object', behavior='Foreign behavior', context_key='foreign'), 'foreign-outcome')
    delegation = core.execute(foreign, CreateDelegation(action_id=action['id'], outcome_id=outcome['id'], criterion_id=None,
        boundaries='', stop_conditions='Stop', expected_version=1), 'foreign-delegation')
    session = core.execute(foreign, StartSession(delegation_id=delegation['id'], expected_version=2), 'foreign-session')
    review['state']['position_session_id'] = session['id']
    with pytest.raises(SyncStorageError, match='owner_mismatch'):
        apply(target, 'learning_return_review', review)
    assert target.fetchone('SELECT count(*) FROM learning_return_review')[0] == 0


def test_choose_next_review_allows_only_actual_confirmed_first_action_binding(worlds):
    source, target = worlds
    context = create_context(source, start=False)
    verification = verification_service(source, [])
    CompletionService(verification).create(IDENTITY, context['delegation_id'], CompletionRequest(request_key='complete', verification_kind='unverified'))
    continuity = ContinuityService(verification.learning)
    card = continuity.get(IDENTITY)
    assert card['recommendation']['kind'] == 'choose_next'
    _, empty = capture(source, 'learning_return_review', card['id'])
    assert empty['state']['action_id'] is None and empty['state']['delegation_id'] is None
    continuity.decide(IDENTITY, card['id'], 'continue', 'setup-continue')
    setup = LearningSetupService(verification.learning, FakeConversations())
    confirmed = setup.confirm(IDENTITY, {**setup_command().model_dump(), 'review_id': card['id']}, 'next-setup')
    _, bound = capture(source, 'learning_return_review', card['id'])
    assert bound['state']['action_id'] == confirmed['action_id']
    seed_dependencies(source, target)
    apply(target, 'learning_return_review', empty)
    apply(target, 'learning_return_review', bound)
    apply(target, 'learning_return_review', bound)
    with pytest.raises(SyncStorageError, match='immutable_content'):
        apply(target, 'learning_return_review', empty)
    changed = deepcopy(bound)
    changed['state'].update(action_id=context['action_id'], delegation_id=context['delegation_id'])
    with pytest.raises(SyncStorageError, match='immutable_content'):
        apply(target, 'learning_return_review', changed)


def test_052_preserves_legacy_rows_cursors_and_separates_device_slot_uniqueness():
    migrations = Path(__file__).resolve().parents[1] / 'app' / 'migrations'
    with sqlite3.connect(':memory:') as c:
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('CREATE TABLE local_identity(id TEXT PRIMARY KEY)')
        c.execute("INSERT INTO local_identity VALUES ('owner')")
        c.executescript((migrations / '049_coach_conversation_reminders.sql').read_text())
        source = dict(kind='coach', fixed=True)
        original = ('legacy', 'owner', 'same-slot', 'initial', 2, 'dispatched', NOW, NOW, encode(source).decode(), digest(source), 1, None, NOW)
        c.execute('INSERT INTO learning_coach_reminder(rowid,id,owner_id,occurrence_key,stage,revision,status,scheduled_at,dispatched_at,source_json,source_revision,settings_revision,reason,created_at) VALUES (47,?,?,?,?,?,?,?,?,?,?,?,?,?)', original)
        c.executescript((migrations / '052_reminder_execution_device.sql').read_text())
        assert c.execute('SELECT rowid,* FROM learning_coach_reminder').fetchone() == (47, *original, '')
        remote = ('remote', *original[1:], 'device-A')
        c.execute('INSERT INTO learning_coach_reminder VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', remote)
        with pytest.raises(sqlite3.IntegrityError):
            c.execute('INSERT INTO learning_coach_reminder VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', ('collision', *remote[1:]))
        assert c.execute('PRAGMA foreign_key_check').fetchone() is None


def test_v3_generation_makes_new_slots_distinct_and_keeps_legacy_local_notifications(worlds):
    source, target = worlds
    clock = [datetime.fromisoformat(NOW.replace('Z', '+00:00'))]
    first, identity = reminder_service(source, IDENTITY['id'], clock)
    second, other = reminder_service(target, TARGET, clock)
    clock[0] += timedelta(minutes=1)
    a, b = first.view(identity)['due'][0], second.view(other)['due'][0]
    assert a['id'] != b['id'] and a['occurrence_key'] != b['occurrence_key']
    with source.transaction() as c:
        c.execute("UPDATE sync_identity SET actor_id='restored-actor'")
    assert first.view(identity)['due'][0]['id'] == a['id']
    with source.transaction() as c:
        c.execute('DELETE FROM learning_coach_reminder')
        c.execute('DELETE FROM sync_identity')
    legacy = first.view(identity)['due'][0]
    assert first.dispatch(identity, legacy['id'], legacy['revision'], 'legacy-dispatch')['claimed']
    with source.transaction() as c:
        c.execute('INSERT INTO sync_identity VALUES (1,?,?,?,?,1)', ('workspace', 'new-actor', 'device-A', 'learning'))
    state = first.view(identity)
    assert not state['due'] and state['budget']['used_today'] == 1
    assert legacy['id'] == state['recent'][0]['id']
    assert source.fetchone("SELECT count(*) FROM learning_coach_reminder WHERE scheduled_at=? AND execution_device_id=''", (legacy['scheduled_at'],))[0] == 1


def test_actual_commitment_reminder_has_only_typed_item_source_and_explicit_dependency(reminder):
    ctx = reminder
    reminder_settings(ctx, enabled=True, quiet_enabled=False)
    ctx['now'] += timedelta(minutes=1)
    due = reminder_state(ctx)['due'][0]
    install_sync_schema(ctx['db'])
    with ctx['db'].transaction() as c:
        c.execute('INSERT INTO sync_owner_map VALUES (?,?)', (ctx['identity']['id'], PORTABLE))
        body = snapshot(c, 'coach_reminder', due['id'], PORTABLE, source_device_id='device-A')
    validate_payload(packet('coach_reminder', body), body)
    assert body['state']['source']['kind'] == 'item'
    assert body['state']['source']['id'] == ctx['item_id']
    assert dependencies('coach_reminder', body) == {('learning_commitment_item', ctx['item_id'], 'organization')}
    assert set(body['state']['source']) == {'kind', 'id', 'due_at', 'fixed', 'mode', 'revision'}

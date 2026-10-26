"""Fence-authorized history survives erasure without carrying erased bodies."""
import copy
import hashlib

import pytest

from app.core.commands import CompleteLearningAction, EndSession, SaveTextArtifact, StartSession
from app.core.learning import LearningCore
from app.learning_domain import Principal
from app.purge_content import erase
from app.sync_canonical import encode, revision_id
from app.sync_history_redaction import (archived_event, endpoint, index_replacement, prepare,
    project, validate_replacement)
from app.sync_learning_stream import _resolve, portable_event_digest, project as ordinary_project, validate_payload
from app.sync_storage import SyncStorageError
from test_sync_learning_stream import worlds, SOURCE, TARGET, NOW, capture, chain  # noqa: F401
from test_sync_learning_stream_ext import receive


def configure(database, runtime, *, version=2):
    runtime.learning_history_version = version
    runtime.history_fences = []
    runtime.history_private_scope = lambda _: []
    def reference(kind, identifier, role, owner, *, skip=None):
        resolved = _resolve(database.connection, owner, kind, identifier)
        if resolved == skip:
            return None, []
        return runtime._reference('learning', *resolved, role, owner)
    runtime.logical_reference = reference


def fence(runtime, artifact, suffix='a', kind='learning_artifact'):
    return dict(purge_id='purge-' + suffix, workspace_id=runtime.workspace, initiator_device_id=runtime.device,
        target_roots=[dict(kind=kind, object_id=artifact)], closure_rule_version=1,
        confirmed_scope_digest=hashlib.sha256(encode([kind, artifact])).hexdigest(),
        target_devices=['source-device', 'target-device'], created_at=NOW)


def proof(packet, purge, safe):
    revision, _ = packet
    original = revision_id(revision)
    return dict(workspace_id=revision['workspace_id'],
        position=dict(stream=dict(actor_id='source-device-actor', partition='learning'), seq=3),
        group_id='artifact-group', revision_id=original,
        object=dict(kind=revision['kind'], object_id=revision['object_id']), purge_id=purge['purge_id'],
        lineage_path=[purge['target_roots'][0], dict(kind=revision['kind'], object_id=revision['object_id'])],
        group_member_index=0, proof_version=2,
        replacement=dict(source_revision_id=original, revision=safe))


def store_view(database, runtime, packet):
    revision, body = packet
    store = runtime.stores['learning']
    database.connection.execute('INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)',
        (revision_id(revision), revision['kind'], revision['object_id'], store.cipher.seal(encode(revision))))
    database.connection.execute('INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)',
        (revision['payload']['sha256'], len(encode(body)), 'json', store.cipher.seal(encode(body))))


def replace_head(database, original, safe):
    database.connection.execute('DELETE FROM sync_head WHERE revision_id=?', (revision_id(original),))
    database.connection.execute('INSERT OR IGNORE INTO sync_head VALUES (?,?,?)',
        (safe['kind'], safe['object_id'], revision_id(safe)))


def history(worlds, *, complete=False, version=2):
    (source, runtime), (target, target_runtime) = worlds
    configure(source, runtime, version=version)
    configure(target, target_runtime)
    created = chain(source, SOURCE, 'redaction')
    first = [capture(source, runtime, 'outcome', created['outcome']),
        capture(source, runtime, 'action', created['action'])]
    for packet in first:
        receive(target, target_runtime, packet)
    core, principal = created['core'], created['principal']
    session = core.execute(principal, StartSession(delegation_id=created['delegation'], expected_version=2), 'start')
    artifacts = []
    for number in (3, 4):
        artifacts.append(core.execute(principal, SaveTextArtifact(session_id=session['id'],
            expected_version=number, content='private-canary-' + str(number)), 'artifact-' + str(number))['id'])
    core.execute(principal, EndSession(session_id=session['id'], disposition='ended', expected_version=5), 'end')
    if complete:
        core.execute(principal, CompleteLearningAction(action_id=created['action'],
            delegation_id=created['delegation'], expected_version=6), 'complete')
    packet = capture(source, runtime, 'action', created['action'])
    return created, packet, session['id'], artifacts


def erased_view(worlds, *, complete=False, version=2):
    created, packet, session, artifacts = history(worlds, complete=complete, version=version)
    (source, runtime), _ = worlds
    purge = fence(runtime, artifacts[0])
    runtime.history_fences.append(purge)
    with source.transaction() as c:
        erase(c, SOURCE, 'artifact', artifacts[0], NOW)
    safe = prepare(runtime, purge, *packet)
    authority = proof(packet, purge, safe[0])
    return created, packet, safe, authority, session, artifacts


def test_first_receiver_keeps_ended_and_completed_facts_without_erased_body(worlds, monkeypatch):
    created, original, safe, authority, session, artifacts = erased_view(worlds, complete=True)
    (source, runtime), (target, target_runtime) = worlds
    target_runtime.history_fences = runtime.history_fences[:]
    validate_replacement(*safe, authority, runtime.history_fences,
        original_revision=original[0], original_body=original[1])
    assert safe[1]['events'] == original[1]['events']
    assert safe[1]['commands'] == original[1]['commands']
    assert 'private-canary-3' not in encode(safe[1]).decode()
    assert 'private-canary-4' in encode(safe[1]).decode()
    assert len(safe[1]['private_dispositions']) == 1
    assert safe[0]['parents'] == [revision_id(original[0])]
    assert dict(kind='learning_artifact', object_id=artifacts[0]) not in safe[0]['lineage']
    with pytest.raises(SyncStorageError, match='replacement_authority_required'):
        with target.transaction() as c:
            ordinary_project(c, *safe, TARGET, lambda _: pytest.fail('No blob'))
    monkeypatch.setattr(LearningCore, 'execute', lambda *_: pytest.fail('History projection executes no commands'))
    with target.transaction() as c:
        store_view(target, target_runtime, safe)
        project(target_runtime, c, *safe, TARGET, authority, runtime.history_fences)
        index_replacement(target_runtime, c, *safe, authority, runtime.history_fences)
        project(target_runtime, c, *safe, TARGET, authority, runtime.history_fences)
    assert target.fetchone('SELECT status FROM learning_session WHERE id=?', (session,))[0] == 'ended'
    assert target.fetchone('SELECT status FROM learning_action WHERE id=?', (created['action'],))[0] == 'completed'
    assert target.fetchone('SELECT content,content_hash,purged_at FROM learning_raw_artifact WHERE artifact_id=?', (artifacts[0],))[:] == (None, None, NOW)
    assert target.fetchone('SELECT content FROM learning_raw_artifact WHERE artifact_id=?', (artifacts[1],))[0] == 'private-canary-4'
    replay = LearningCore(target).replay(Principal.user(TARGET), sync_runtime=target_runtime)
    assert replay['comparison']['matched'] is True


def test_after_artifact_erasure_same_action_can_start_new_session_and_artifact(worlds):
    created, original, safe, authority, _, artifacts = erased_view(worlds)
    (source, runtime), _ = worlds
    with source.transaction() as c:
        store_view(source, runtime, safe)
        index_replacement(runtime, c, *safe, authority, runtime.history_fences)
        replace_head(source, original[0], safe[0])
        c.execute('DELETE FROM sync_payload_use WHERE revision_id=?', (revision_id(original[0]),))
        c.execute('DELETE FROM sync_revision WHERE revision_id=?', (revision_id(original[0]),))
        c.execute('DELETE FROM sync_payload WHERE sha256=?', (original[0]['payload']['sha256'],))
    prior = original[1]['events'][1]
    assert archived_event(runtime, source.connection, prior['event']['event_id'])[0] == prior
    session = created['core'].execute(created['principal'], StartSession(delegation_id=created['delegation'], expected_version=6), 'new-start')
    fresh = created['core'].execute(created['principal'], SaveTextArtifact(session_id=session['id'], expected_version=7,
        content='fresh-private-body'), 'new-artifact')
    suffix = capture(source, runtime, 'action', created['action'])
    assert suffix[0]['schema_version'] == 2
    assert suffix[0]['parents'] == [revision_id(safe[0])]
    assert dict(kind='learning_artifact', object_id=artifacts[0]) not in suffix[0]['lineage']
    assert dict(kind='learning_artifact', object_id=fresh['id']) in suffix[0]['lineage']
    assert len(suffix[1]['events']) == 2 and 'private-canary-3' not in encode(suffix[1]).decode()


def test_repeated_clear_is_cumulative_and_stale_safe_archive_cannot_resurrect_body(worlds):
    _, original, safe_a, authority_a, _, artifacts = erased_view(worlds)
    (source, runtime), (target, target_runtime) = worlds
    with source.transaction() as c:
        store_view(source, runtime, safe_a)
        index_replacement(runtime, c, *safe_a, authority_a, runtime.history_fences)
    purge_b = fence(runtime, artifacts[1], 'b')
    runtime.history_fences.append(purge_b)
    with source.transaction() as c:
        erase(c, SOURCE, 'artifact', artifacts[1], NOW)
    safe_b = prepare(runtime, purge_b, *safe_a)
    authority_b = proof(original, purge_b, safe_b[0])
    assert safe_b[0]['parents'] == [revision_id(original[0])]
    assert safe_b[1]['events'] == original[1]['events']
    assert safe_b[1]['replaces']['purge_ids'] == ['purge-a', 'purge-b']
    assert safe_b[1]['private_content'] == [] and len(safe_b[1]['private_dispositions']) == 2
    with source.transaction() as c:
        with pytest.raises(SyncStorageError, match='residual_body_fenced'):
            index_replacement(runtime, c, *safe_a, authority_a, runtime.history_fences)
        store_view(source, runtime, safe_b)
        index_replacement(runtime, c, *safe_b, authority_b, runtime.history_fences)
    # A receiver first sees the final cumulative proof; it needs no previous view.
    target_runtime.history_fences = runtime.history_fences[:]
    with target.transaction() as c:
        store_view(target, target_runtime, safe_b)
        project(target_runtime, c, *safe_b, TARGET, authority_b, runtime.history_fences)
        index_replacement(target_runtime, c, *safe_b, authority_b, runtime.history_fences)
    assert target.fetchone('SELECT COUNT(*) FROM learning_raw_artifact WHERE content IS NOT NULL')[0] == 0
    assert archived_event(runtime, source.connection, original[1]['events'][0]['event']['event_id'])[2] == 3


def test_v1_view_conversion_keeps_original_hash_and_fixed_source_device(worlds):
    _, original, safe, authority, _, _ = erased_view(worlds, version=1)
    assert original[0]['schema_version'] == 1
    for raw, envelope in zip(original[1]['events'], safe[1]['events']):
        assert envelope['source_event_hash'] == raw['event_hash']
        assert envelope['source_device_id'] == original[0]['origin_device_id']
        assert envelope['portable_event_digest'] == portable_event_digest(envelope)
    validate_replacement(*safe, authority, worlds[0][1].history_fences,
        original_revision=original[0], original_body=original[1])


def rehash(packet, body):
    raw = encode(body)
    return packet[0] | dict(payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json')), body


@pytest.mark.parametrize('mutation', ['secret', 'event', 'foreign_path', 'missing_disposition'])
def test_replacement_rejects_untyped_or_unbound_dispositions(worlds, mutation):
    _, original, safe, authority, _, _ = erased_view(worlds)
    body = copy.deepcopy(safe[1])
    item = body['private_dispositions'][0]
    if mutation == 'secret':
        item['api_key'] = 'synthetic-secret-canary'
    elif mutation == 'event':
        item['source_event_id'] = 'unrelated-event'
    elif mutation == 'foreign_path':
        item['lineage_path'][-1] = endpoint('learning_raw_artifact', dict(artifact_id='other', content_version=1, fact_event_id=item['source_event_id']))
    else:
        body['private_dispositions'] = []
    bad = rehash(safe, body)
    authority = copy.deepcopy(authority)
    authority['replacement']['revision'] = bad[0]
    with pytest.raises(SyncStorageError):
        validate_replacement(*bad, authority, worlds[0][1].history_fences,
            original_revision=original[0], original_body=original[1])


@pytest.mark.parametrize('family', ['plan', 'graph', 'coach'])
def test_real_private_family_projection_and_replay_keep_clearance(worlds, family):
    from app.core.organization_commands import CreatePlan
    from app.core.commands import CreateOutcome
    from app.core.graph_commands import CreateRelation
    from test_sync_learning_stream_ext import claim
    (source, runtime), (target, target_runtime) = worlds
    configure(source, runtime)
    configure(target, target_runtime)
    core, principal = LearningCore(source), Principal.user(SOURCE)
    if family == 'plan':
        identifier = core.execute(principal, CreatePlan(title='private-plan-title', description='private-plan-body'), 'plan')['plan_id']
        aggregate, root, sql_table = 'plan_organization', 'plan_content', 'learning_plan_private'
    elif family == 'graph':
        outcomes = [core.execute(principal, CreateOutcome(object_description='对象' + str(i), behavior='能解释',
            context_key='context'), 'outcome' + str(i))['id'] for i in range(2)]
        for outcome in outcomes:
            receive(target, target_runtime, capture(source, runtime, 'outcome', outcome))
        identifier = core.execute(principal, CreateRelation(source_outcome_id=outcomes[0], target_outcome_id=outcomes[1],
            relation_type='overlap', context_key='context', rationale='private-graph-body'), 'relation')['id']
        aggregate, root, sql_table = 'outcome_relation', 'graph_relation', 'learning_graph_private'
    else:
        identifier = 'historical-coach'
        task = claim(core, source, SOURCE, identifier)
        for aggregate, identity in (('outcome', task['outcome']), ('action', task['action'])):
            receive(target, target_runtime, capture(source, runtime, aggregate, identity))
        aggregate, root, sql_table = 'coach_run', 'coach_run', 'learning_coach_private'
    original = capture(source, runtime, aggregate, identifier)
    assert dict(kind=root, object_id=identifier) in original[0]['lineage']
    purge = fence(runtime, identifier, family, root)
    runtime.history_fences = target_runtime.history_fences = [purge]
    with source.transaction() as c:
        erase(c, SOURCE, root, identifier, NOW)
    safe = prepare(runtime, purge, *original)
    authority = proof(original, purge, safe[0])
    assert safe[1]['private_content'] == []
    with target.transaction() as c:
        store_view(target, target_runtime, safe)
        project(target_runtime, c, *safe, TARGET, authority, [purge])
        index_replacement(target_runtime, c, *safe, authority, [purge])
    assert target.fetchone('SELECT content_json,content_hash,purged_at FROM ' + sql_table + ' WHERE owner_id=?', (TARGET,))[:] == (None, None, NOW)
    if family == 'plan':
        assert target.fetchone('SELECT title,description FROM learning_plan WHERE id=?', (identifier,))[:] == ('内容已清除', '')
    else:
        projection = 'learning_outcome_relation' if family == 'graph' else 'learning_coach_run'
        assert target.fetchone('SELECT status,purged_at FROM ' + projection + ' WHERE id=?', (identifier,))[:] == ('purged', NOW)
    assert LearningCore(target).replay(Principal.user(TARGET), sync_runtime=target_runtime)['comparison']['matched'] is True


def test_concurrent_original_heads_are_replaced_independently_without_merging(worlds):
    _, original, safe, authority, _, _ = erased_view(worlds)
    (source, runtime), _ = worlds
    # Two authenticated original members may have the same event suffix but
    # different source metadata/parent branches. Neither safe view merges them.
    sibling = copy.deepcopy(original)
    sibling[0]['origin_device_id'] = 'other-source-device'
    sibling[0]['created_at'] = '2026-10-25T08:01:00Z'
    other = prepare(runtime, runtime.history_fences[0], *sibling)
    assert revision_id(safe[0]) != revision_id(other[0])
    assert safe[0]['parents'] == [revision_id(original[0])]
    assert other[0]['parents'] == [revision_id(sibling[0])]
    with source.transaction() as c:
        store_view(source, runtime, sibling)
        c.execute('INSERT INTO sync_head VALUES (?,?,?)', (sibling[0]['kind'], sibling[0]['object_id'], revision_id(sibling[0])))
        before = source.fetchone('SELECT COUNT(*) FROM sync_head WHERE kind=? AND object_id=?',
            (original[0]['kind'], original[0]['object_id']))[0]
        for old, view in ((original, safe), (sibling, other)):
            store_view(source, runtime, view)
            index_replacement(runtime, c, *view, proof(old, runtime.history_fences[0], view[0]), runtime.history_fences)
            replace_head(source, old[0], view[0])
        assert source.fetchone('SELECT COUNT(*) FROM sync_head WHERE kind=? AND object_id=?',
            (original[0]['kind'], original[0]['object_id']))[0] == before == 2


def test_path_version_scope_disposes_only_bound_draft_and_derived_commitment(worlds):
    from app.core.organization_commands import CreatePlan
    from app.core.path_commands import SavePathDraft, ConfirmPathDecision
    from app.core.learning_paths import review
    from app.core.commitment_commands import SaveCommitmentDraft
    (source, runtime), (target, target_runtime) = worlds
    configure(source, runtime)
    configure(target, target_runtime)
    core, principal = LearningCore(source), Principal.user(SOURCE)
    plan = core.execute(principal, CreatePlan(title='retained-plan'), 'plan')['plan_id']
    receive(target, target_runtime, capture(source, runtime, 'plan_organization', plan))
    draft = core.execute(principal, SavePathDraft(plan_id=plan, expected_revision=0, expected_organization_revision=1,
        title='private-path-title', nodes=[dict(id='n', title='private-node-title')],
        entry_node_id='n', current_node_id='n'), 'draft')['draft_id']
    with source.transaction() as c:
        reviewed = review(c, SOURCE, plan, draft)
    route = core.execute(principal, ConfirmPathDecision(plan_id=plan, draft_id=draft,
        expected_draft_revision=reviewed['draft_revision'], expected_revision=reviewed['revision'],
        review_key=reviewed['review_key']), 'confirm')['version_id']
    path = capture(source, runtime, 'path', plan)
    assert dict(kind='path_content', object_id=route) in path[0]['lineage']
    promise = core.execute(principal, SaveCommitmentDraft(plan_id=plan, expected_revision=0,
        route_version_id=route, items=[], reason='private-commitment-reason'), 'promise')['draft_id']
    commitment = capture(source, runtime, 'commitment', plan)
    purge = fence(runtime, route, 'path', 'path_content')
    runtime.history_fences = target_runtime.history_fences = [purge]
    keys = [('learning_path_private', dict(object_id=draft, revision=1, event_id=source.fetchone('SELECT event_id FROM learning_path_private WHERE object_id=?',(draft,))[0])),
        ('learning_commitment_private', dict(kind='draft', object_id=promise, revision=1, event_id=source.fetchone('SELECT event_id FROM learning_commitment_private WHERE object_id=?',(promise,))[0]))]
    scoped = [dict(source_table=table, key=key, lineage_path=[purge['target_roots'][0], endpoint(table, key)]) for table, key in keys]
    runtime.history_private_scope = target_runtime.history_private_scope = lambda _: scoped
    with source.transaction() as c:
        erase(c, SOURCE, 'path_content', route, NOW)
    for original in (path, commitment):
        safe = prepare(runtime, purge, *original)
        authority = proof(original, purge, safe[0])
        assert safe[1]['private_content'] == []
        with target.transaction() as c:
            store_view(target, target_runtime, safe)
            project(target_runtime, c, *safe, TARGET, authority, [purge])
            index_replacement(target_runtime, c, *safe, authority, [purge])
    assert target.fetchone('SELECT purged_at FROM learning_path_version WHERE id=?', (route,))[0] == NOW
    assert target.fetchone('SELECT status FROM learning_commitment_draft WHERE id=?', (promise,))[0] == 'purged'
    assert target.fetchone('SELECT title FROM learning_plan WHERE id=?', (plan,))[0] == 'retained-plan'
    assert LearningCore(target).replay(Principal.user(TARGET), sync_runtime=target_runtime)['comparison']['matched'] is True


def test_legacy_inline_plan_wording_has_an_exact_safe_view(worlds):
    from test_learning_setup import setup_command
    (source, runtime), _ = worlds
    configure(source, runtime)
    core, principal = LearningCore(source), Principal.user(SOURCE)
    result = core.execute(principal, setup_command(), 'setup')
    for aggregate in ('outcome', 'action'):
        capture(source, runtime, aggregate, result[aggregate + '_id'])
    packet = capture(source, runtime, 'setup', result['setup_id'])
    purge = fence(runtime, result['plan_id'], 'legacy-plan', 'plan_content')
    runtime.history_fences = [purge]
    safe = prepare(runtime, purge, *packet)
    from app.sync_canonical import parse
    from app.core.plan_organization import CLEARED_TITLE
    payload = parse(safe[1]['events'][0]['event']['payload_json'].encode())
    assert payload['plan'] == dict(id=result['plan_id'], title=CLEARED_TITLE, description='')
    assert safe[1]['events'][0]['source_event_hash'] == packet[1]['events'][0]['source_event_hash']
    validate_replacement(*safe, proof(packet, purge, safe[0]), [purge], original_revision=packet[0], original_body=packet[1])


def test_event_index_rejects_changed_source_fingerprint(worlds):
    _, original, safe, authority, _, _ = erased_view(worlds)
    (source, runtime), _ = worlds
    with source.transaction() as c:
        store_view(source, runtime, safe)
        index_replacement(runtime, c, *safe, authority, runtime.history_fences)
        body = copy.deepcopy(safe[1])
        body['events'][0]['source_event_hash'] = 'a' * 64
        body['events'][0]['portable_event_digest'] = portable_event_digest(body['events'][0])
        changed = rehash(safe, body)
        changed_authority = proof(original, runtime.history_fences[0], changed[0])
        store_view(source, runtime, changed)
        with pytest.raises(SyncStorageError, match='event_collision'):
            index_replacement(runtime, c, *changed, changed_authority, runtime.history_fences)

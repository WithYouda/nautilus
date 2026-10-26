"""Actual evidence/review facts, scoped erasure, and honest safe provenance."""
import copy
import hashlib
import json
from types import MethodType, SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app.core.commands import EndSession, SaveTextArtifact, StartSession
from app.core.learning import LearningCore
from app.evidence import EvidenceService, ModelObservationDraft
from app.evidence_events import EvidenceEventService, _event_hash
from app.learning_domain import Principal
from app.learning_service import LearningService
from app.purge_content import erase
from app.review import ReviewService
from app.state_derivation import StateDerivationService
from app.sync_canonical import encode, parse, revision_id
from app.sync_evidence import snapshot, validate_payload, project as ordinary_project, portable_event_digest
from app.sync_evidence_redaction import (archived_event, endpoint, event_digest, index_replacement,
    index_continuation, prepare, project, project_continuation, validate_continuation, validate_replacement)
from app.sync_storage import PayloadCipher, SyncStorageError, SyncStore
from test_learning_verifications import IDENTITY
from test_sync_assessment import NOW, PORTABLE, TARGET, packet, worlds  # noqa: F401
from test_sync_evidence import base, seed_base, capture, stream_keys, apply


def host(db, owner, device):
    store = SyncStore(db, PayloadCipher(Fernet.generate_key()), workspace_id='synthetic-workspace',
        actor_id=device + '-actor', device_id=device, partition='learning')
    runtime = SimpleNamespace(stores={'learning': store}, workspace='synthetic-workspace', device=device,
        owner_mapping={owner: PORTABLE}, history_fences=[], evidence_scopes={})
    runtime.logical_reference = lambda *_args, **_kwargs: (None, [])
    runtime.history_evidence_scope = lambda fence: runtime.evidence_scopes.get(fence['purge_id'],
        dict(claim_ids=[], event_ids=[], private_event_ids=[], paths=[]))
    def read_archive(self, identifier):
        from app.sync_evidence_redaction import _load
        return _load(self, db.connection, identifier)[1]
    runtime.read_archive = MethodType(read_archive, runtime)
    return runtime


def store(db, runtime, pair):
    revision, body = pair
    cipher = runtime.stores['learning'].cipher
    db.connection.execute('INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)',
        (revision_id(revision), revision['kind'], revision['object_id'], cipher.seal(encode(revision))))
    db.connection.execute('INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)',
        (revision['payload']['sha256'], len(encode(body)), 'json', cipher.seal(encode(body))))


def proof(original, purge, safe):
    revision = original[0]
    return dict(workspace_id=revision['workspace_id'],
        position=dict(stream=dict(actor_id='source-actor', partition='learning'), seq=1),
        group_id='evidence-group', revision_id=revision_id(revision),
        object=dict(kind=revision['kind'], object_id=revision['object_id']), purge_id=purge['purge_id'],
        lineage_path=[purge['target_roots'][0], dict(kind=revision['kind'], object_id=revision['object_id'])],
        group_member_index=0, proof_version=2,
        replacement=dict(source_revision_id=revision_id(revision), source_revision=copy.deepcopy(revision), revision=safe))


def rehash(pair, body):
    raw = encode(body)
    return pair[0] | dict(payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json')), body


async def histories(worlds):
    source, target = worlds
    owner = IDENTITY['id']
    created = base(source)
    core = LearningCore(source)
    session = core.execute(Principal.user(owner), StartSession(delegation_id=created['delegation'], expected_version=5), 'second-start')
    artifact = core.execute(Principal.user(owner), SaveTextArtifact(session_id=session['id'], expected_version=6,
        content='regex: ^Nautilus[0-9]+$\nsample: Nautilus43'), 'second-artifact')
    core.execute(Principal.user(owner), EndSession(session_id=session['id'], expected_version=7, disposition='ended'), 'second-end')
    learning, events = LearningService(source), EvidenceEventService(source)
    evidence = EvidenceService(learning, semantic_analyzer=lambda _: [ModelObservationDraft(dimension_id='syntax_semantics',
        stance='supports', statement='private-claim-canary', scope='artifact')], evidence_events=events)
    analyses = [await evidence.analyze(IDENTITY, identifier, 'analysis-' + str(i))
        for i, identifier in enumerate((created['artifact'], artifact['id']))]
    claims = [next(item for item in result['claims'] if item['dimension_id'] == 'application') for result in analyses]
    evidence.request_human_review(IDENTITY, claims[0]['id'], 'follow-a', 'private-follow-note')
    reviews = ReviewService(learning, StateDerivationService(learning, events), events)
    batch = reviews.batch_review(IDENTITY, [item['id'] for item in claims], 'adopt', 'private-shared-review', 'shared-review')
    source_runtime, target_runtime = host(source, owner, 'source'), host(target, TARGET, 'target')
    originals = [capture(source, 'learning_evidence_stream', identifier) for identifier in stream_keys(source)]
    claim_artifacts = {row['id']: row['artifact_id'] for row in source.fetchall('SELECT id,artifact_id FROM learning_evidence_claim')}
    for revision, body in originals:
        roots = set()
        for envelope in body['events']:
            payload = json.loads(envelope['event']['payload_json'])
            if payload.get('artifact_id'):
                roots.add(payload['artifact_id'])
            referenced = set(payload.get('claim_ids', [])) | set(payload.get('participating_claim_ids', [])) | set(payload.get('excluded_claim_ids', []))
            referenced.update(payload[key] for key in ('claim_id', 'superseded_claim_id', 'replacement_claim_id') if payload.get(key))
            roots.update(claim_artifacts[item] for item in referenced)
        for private in body['private_content']:
            roots.update(claim_artifacts[item] for item in private['claim_ids'])
        revision['lineage'] = [dict(kind='learning_artifact', object_id=identifier) for identifier in sorted(roots)]
    for original in originals:
        store(source, source_runtime, original)
    seed_base(source, target)
    runs = [capture(source, 'learning_analysis_run', result['run']['id']) for result in analyses]
    return dict(source=source, target=target, source_runtime=source_runtime, target_runtime=target_runtime,
        artifacts=[created['artifact'], artifact['id']], analyses=analyses, claims=claims,
        originals=originals, runs=runs, reviews=reviews, batch=batch, evidence=evidence, delegation=created['delegation'])


def purge(world, number):
    source, target = world['source'], world['target']
    artifact = world['artifacts'][number]
    owner = IDENTITY['id']
    claims = sorted(row[0] for row in source.fetchall('SELECT id FROM learning_evidence_claim WHERE owner_id=? AND artifact_id=?', (owner, artifact)))
    before_events = {row['id']: dict(row) for row in source.fetchall('SELECT * FROM learning_evidence_event WHERE owner_id=?', (owner,))}
    before_private = {row['event_id']: dict(row) for row in source.fetchall('SELECT * FROM learning_evidence_private_content WHERE owner_id=?', (owner,))}
    with source.transaction() as c:
        erase(c, owner, 'artifact', artifact, NOW)
    event_ids = sorted(row['id'] for row in source.fetchall('SELECT * FROM learning_evidence_event WHERE owner_id=?', (owner,))
        if before_events[row['id']]['payload_json'] != row['payload_json'])
    private_ids = sorted(row['event_id'] for row in source.fetchall('SELECT * FROM learning_evidence_private_content WHERE owner_id=?', (owner,))
        if before_private[row['event_id']]['purged_at'] is None and row['purged_at'] is not None)
    fence = dict(purge_id='purge-' + str(number), workspace_id='synthetic-workspace', initiator_device_id='source',
        target_roots=[dict(kind='learning_artifact', object_id=artifact)], closure_rule_version=1,
        confirmed_scope_digest=hashlib.sha256(encode([claims, event_ids, private_ids])).hexdigest(),
        target_devices=['source', 'target'], created_at=NOW)
    paths = [dict(kind=kind, object_id=identifier, lineage_path=[fence['target_roots'][0], endpoint(kind, identifier)])
        for kind, identifiers in (('claim', claims), ('event', event_ids)) for identifier in identifiers]
    value = dict(claim_ids=claims, event_ids=event_ids, private_event_ids=private_ids, paths=paths)
    for runtime in (world['source_runtime'], world['target_runtime']):
        runtime.history_fences.append(fence)
        runtime.evidence_scopes[fence['purge_id']] = value
    with target.transaction() as c:
        erase(c, TARGET, 'artifact', artifact, NOW)
    return fence


def transfer_safe(world, original, safe, fence):
    authority = proof(original, fence, safe[0])
    target, runtime = world['target'], world['target_runtime']
    with target.transaction() as c:
        store(target, runtime, safe)
        project(runtime, c, *safe, TARGET, authority, runtime.history_fences)
        index_replacement(runtime, c, *safe, authority, runtime.history_fences)
    return authority


def affected(pair, fence):
    return any(root in pair[0]['lineage'] for root in fence['target_roots'])


@pytest.mark.asyncio
async def test_first_receiver_preserves_other_claim_and_review_state_facts(worlds, monkeypatch):
    world = await histories(worlds)
    fence = purge(world, 0)
    for run in world['runs']:
        apply(world['target'], *run)
    before_core = world['target'].fetchone('SELECT COUNT(*) FROM learning_event')[0]
    monkeypatch.setattr(EvidenceService, 'analyze', lambda *_: pytest.fail('No model/analysis during projection'))
    monkeypatch.setattr(StateDerivationService, 'derive', lambda *_args, **_kwargs: pytest.fail('No state re-derivation'))
    safe_pairs = []
    for original in world['originals']:
        if not affected(original, fence):
            apply(world['target'], *original)
            safe_pairs.append(original)
            continue
        safe = prepare(world['source_runtime'], fence, *original)
        validate_replacement(*safe, proof(original, fence, safe[0]), [fence], original_revision=original[0], original_body=original[1])
        transfer_safe(world, original, safe, fence)
        safe_pairs.append(safe)
    target = world['target']
    first, second = [row['id'] for row in world['claims']]
    assert target.fetchone('SELECT statement,status FROM learning_evidence_claim WHERE id=?', (first,))[:] == ('内容已彻底删除', 'invalidated')
    assert target.fetchone('SELECT status FROM learning_evidence_claim WHERE id=?', (second,))[0] == 'adopted'
    assert target.fetchone('SELECT reason FROM learning_batch_review_action WHERE id=?', (world['batch']['id'],))[0] is None
    assert all(row[0] is None for row in target.fetchall('SELECT reason FROM learning_review_action WHERE request_key LIKE ?', ('shared-review:%',)))
    assert target.fetchone('SELECT note,status FROM learning_evidence_follow_up WHERE claim_id=?', (first,))[:] == (None, 'cancelled')
    assert target.fetchone('SELECT COUNT(*) FROM learning_derived_state_history')[0] == world['source'].fetchone('SELECT COUNT(*) FROM learning_derived_state_history')[0]
    assert target.fetchone('SELECT COUNT(*) FROM learning_event')[0] == before_core
    assert target.fetchone('PRAGMA foreign_key_check') is None
    text = encode([pair[1] for pair in safe_pairs]).decode()
    assert 'private-shared-review' not in text and 'private-follow-note' not in text
    # The other artifact's independent semantic claim remains untouched.
    assert 'private-claim-canary' in text
    authorized_pair = next(pair for pair in safe_pairs if pair[0]['schema_version'] == 3)
    with pytest.raises(SyncStorageError, match='replacement_authority_required'):
        with target.transaction() as c:
            ordinary_project(c, *authorized_pair, TARGET, lambda _: pytest.fail('No blobs'))


@pytest.mark.asyncio
async def test_cumulative_clear_latest_proof_needs_no_old_safe_payload_and_new_review_continues(worlds):
    world = await histories(worlds)
    first = purge(world, 0)
    for run in world['runs']:
        apply(world['target'], *run)
    views = []
    for original in world['originals']:
        if not affected(original, first):
            views.append(original)
            continue
        safe = prepare(world['source_runtime'], first, *original)
        authority = proof(original, first, safe[0])
        with world['source'].transaction() as c:
            store(world['source'], world['source_runtime'], safe)
            index_replacement(world['source_runtime'], c, *safe, authority, [first])
        views.append(safe)
    # The independent surviving claim can be reviewed before the second purge.
    review = world['reviews'].review(IDENTITY, world['claims'][1]['id'], 'question', 'fresh-independent-review', 'new-review')
    from app.sync_evidence import stream_id
    fresh = capture(world['source'], 'learning_evidence_stream', stream_id('review', review['id']))
    assert 'fresh-independent-review' in encode(fresh[1]).decode()
    second = purge(world, 1)
    for original, previous in zip(world['originals'], views):
        if not affected(previous, second):
            if previous[0]['schema_version'] == 3:
                transfer_safe(world, original, previous, first)
            else:
                apply(world['target'], *previous)
            continue
        latest = prepare(world['source_runtime'], second, *previous)
        assert latest[0]['parents'] == [revision_id(original[0])]
        assert latest[1]['replaces']['purge_ids'] == (['purge-0', 'purge-1'] if previous[0]['schema_version'] == 3 else ['purge-1'])
        authority = proof(original, second, latest[0])
        with world['source'].transaction() as c:
            store(world['source'], world['source_runtime'], latest)
            index_replacement(world['source_runtime'], c, *latest, authority, world['source_runtime'].history_fences)
        transfer_safe(world, original, latest, second)
    assert world['target'].fetchone('SELECT COUNT(*) FROM learning_evidence_claim WHERE status<>\'invalidated\'')[0] == 0
    assert world['target'].fetchone('SELECT COUNT(*) FROM learning_evidence_private_content WHERE content_json IS NOT NULL')[0] == 0


@pytest.mark.asyncio
async def test_inline_legacy_payload_has_explicit_distinct_safe_digest(worlds):
    world = await histories(worlds)
    original = next(pair for pair in world['originals'] if pair[1]['aggregate_type'] == 'claim' and pair[1]['aggregate_id'] == world['claims'][0]['id'])
    body = copy.deepcopy(original[1])
    envelope = body['events'][0]
    payload = json.loads(envelope['event']['payload_json'])
    payload.update(body['private_content'][0]['content'])
    payload.pop('private_content_hash')
    envelope['event'].update(schema_version=1, payload_json=json.dumps(payload, sort_keys=True, separators=(',', ':')))
    envelope['source_event_hash'] = _event_hash(envelope['event'])
    envelope['portable_event_digest'] = portable_event_digest(envelope)
    body['private_content'] = []
    original = rehash(original, body)
    validate_payload(*original)
    fence = purge(world, 0)
    scope = world['source_runtime'].evidence_scopes[fence['purge_id']]
    scope['private_event_ids'].remove(envelope['event']['id'])
    safe = prepare(world['source_runtime'], fence, *original)
    redacted = safe[1]['events'][0]
    assert redacted['source_event_hash'] == envelope['source_event_hash']
    assert redacted['source_portable_event_digest'] == envelope['portable_event_digest']
    assert _event_hash(redacted['event']) != redacted['source_event_hash']
    assert event_digest(redacted) == redacted['portable_event_digest']
    assert redacted['portable_event_digest'] != redacted['source_portable_event_digest']
    assert json.loads(redacted['event']['payload_json'])['statement'] == '内容已彻底删除'
    validate_replacement(*safe, proof(original, fence, safe[0]), [fence], original_revision=original[0], original_body=original[1])
    old_format = proof(original, fence, safe[0])
    old_format['replacement'].pop('source_revision')
    validate_replacement(*safe, old_format, [fence])
    bad_metadata = proof(original, fence, safe[0])
    bad_metadata['replacement']['source_revision'] = safe[0]
    with pytest.raises(SyncStorageError, match='source_revision'):
        validate_replacement(*safe, bad_metadata, [fence])


def first_views(world, fence):
    for run in world['runs']:
        apply(world['target'], *run)
    views = []
    for original in world['originals']:
        if not affected(original, fence):
            apply(world['target'], *original)
            continue
        safe = prepare(world['source_runtime'], fence, *original)
        authority = transfer_safe(world, original, safe, fence)
        for database, runtime in ((world['source'], world['source_runtime']), (world['target'], world['target_runtime'])):
            with database.transaction() as c:
                store(database, runtime, safe)
                index_replacement(runtime, c, *safe, authority, runtime.history_fences)
                c.execute('DELETE FROM sync_head WHERE kind=? AND object_id=?', ('learning_evidence_stream', safe[1]['id']))
                c.execute('INSERT INTO sync_head VALUES (?,?,?)', ('learning_evidence_stream', safe[1]['id'], revision_id(safe[0])))
        views.append((original, safe))
    return views


def copy_new_core(world):
    with world['target'].transaction() as c:
        for table in ('learning_outcome', 'learning_standard_package', 'learning_criterion_version', 'learning_action',
                'learning_delegation', 'learning_contract_version', 'learning_session', 'learning_command', 'learning_event',
                'learning_stream_head', 'learning_projection_position', 'learning_raw_artifact', 'learning_artifact'):
            for row in world['source'].fetchall('SELECT * FROM ' + table):
                values = dict(row)
                values.pop('position', None)
                values['owner_id'] = TARGET
                c.execute('INSERT OR IGNORE INTO ' + table + ' (' + ','.join(values) + ') VALUES (' + ','.join('?' for _ in values) + ')', tuple(values.values()))


@pytest.mark.asyncio
async def test_stable_state_stream_continues_from_verified_safe_parent_with_new_artifact(worlds):
    world = await histories(worlds)
    first = purge(world, 0)
    views = first_views(world, first)
    original, basis = next(pair for pair in views if pair[1][1]['aggregate_type'] == 'state'
        and json.loads(pair[1][1]['aggregate_id'])[1] == 'application')
    source, runtime = world['source'], world['source_runtime']
    with source.transaction() as c:
        assert snapshot(c, 'learning_evidence_stream', basis[1]['id'], PORTABLE, read_archive=runtime.read_archive) is None
        with pytest.raises(SyncStorageError, match='owner_mismatch'):
            snapshot(c, 'learning_evidence_stream', basis[1]['id'], 'another-workspace-owner', read_archive=runtime.read_archive)
    core, owner = LearningCore(source), IDENTITY['id']
    session = core.execute(Principal.user(owner), StartSession(delegation_id=world['delegation'], expected_version=8), 'fresh-start')
    artifact = core.execute(Principal.user(owner), SaveTextArtifact(session_id=session['id'], expected_version=9,
        content='regex: ^Nautilus[0-9]+$\nsample: Nautilus44'), 'fresh-artifact')['id']
    core.execute(Principal.user(owner), EndSession(session_id=session['id'], expected_version=10, disposition='ended'), 'fresh-end')
    analyzed = await world['evidence'].analyze(IDENTITY, artifact, 'fresh-analysis')
    claim = next(item for item in analyzed['claims'] if item['dimension_id'] == 'application')
    world['reviews'].review(IDENTITY, claim['id'], 'adopt', 'fresh-review', 'fresh-review')
    copy_new_core(world)
    apply(world['target'], *capture(source, 'learning_analysis_run', analyzed['run']['id']))
    for item in analyzed['claims']:
        from app.sync_evidence import stream_id
        apply(world['target'], *capture(source, 'learning_evidence_stream', stream_id('claim', item['id'])))
    with source.transaction() as c:
        body = snapshot(c, 'learning_evidence_stream', basis[1]['id'], PORTABLE, read_archive=runtime.read_archive)
    revision = packet('learning_evidence_stream', body) | dict(schema_version=4, parents=[revision_id(basis[0])])
    validate_continuation(runtime, source.connection, revision, body)
    assert body['basis_view_ids'] == [revision_id(basis[0])]
    assert len(body['events']) > len(basis[1]['events'])
    assert body['events'][:len(basis[1]['events'])] == basis[1]['events']
    for database, host_runtime, local_owner in ((source, runtime, owner), (world['target'], world['target_runtime'], TARGET)):
        with database.transaction() as c:
            store(database, host_runtime, (revision, body))
            project_continuation(host_runtime, c, revision, body, local_owner)
            index_continuation(host_runtime, c, revision, body)
            c.execute('DELETE FROM sync_head WHERE kind=? AND object_id=?', ('learning_evidence_stream', body['id']))
            c.execute('INSERT INTO sync_head VALUES (?,?,?)', ('learning_evidence_stream', body['id'], revision_id(revision)))
    assert world['target'].fetchone('SELECT COUNT(*) FROM learning_derived_state_history WHERE criterion_id=? AND dimension_id=?',
        (claim['criterion_id'], claim['dimension_id']))[0] == len(body['events'])
    assert world['target'].fetchone('SELECT id FROM learning_derived_state WHERE criterion_id=? AND dimension_id=?',
        (claim['criterion_id'], claim['dimension_id']))[0] == body['projection']['current']['id']
    with source.transaction() as c:
        assert snapshot(c, 'learning_evidence_stream', body['id'], PORTABLE, read_archive=runtime.read_archive) is None
    # The next purge disposes this new ordinary member, not the older source seq.
    purge_fresh = dict(first, purge_id='purge-fresh', target_roots=[dict(kind='learning_artifact', object_id=artifact)])
    for host_runtime in (runtime, world['target_runtime']):
        host_runtime.history_fences.append(purge_fresh)
        host_runtime.evidence_scopes[purge_fresh['purge_id']] = dict(claim_ids=[item['id'] for item in analyzed['claims']], event_ids=[], private_event_ids=[], paths=[
            dict(kind='claim', object_id=item['id'], lineage_path=[purge_fresh['target_roots'][0], endpoint('claim', item['id'])]) for item in analyzed['claims']])
        host_runtime.evidence_scopes[purge_fresh['purge_id']]['claim_ids'].sort()
    with source.transaction() as c:
        erase(c, owner, 'artifact', artifact, NOW)
    revision['lineage'] = [dict(kind='learning_artifact', object_id=artifact)]
    latest = prepare(runtime, purge_fresh, revision, body)
    assert latest[1]['replaces']['revision_id'] == revision_id(revision)
    assert latest[1]['replaces']['schema_version'] == 4
    assert latest[1]['basis_view_ids'] == body['basis_view_ids']


@pytest.mark.asyncio
@pytest.mark.parametrize('mutation', ['secret', 'source_hash', 'foreign_path', 'missing_proof'])
async def test_safe_view_rejects_untyped_or_unbound_claim_disposition(worlds, mutation):
    world = await histories(worlds)
    fence = purge(world, 0)
    original = next(pair for pair in world['originals'] if pair[1]['aggregate_type'] == 'claim' and pair[1]['aggregate_id'] == world['claims'][0]['id'])
    safe = prepare(world['source_runtime'], fence, *original)
    body = copy.deepcopy(safe[1])
    if mutation == 'secret':
        body['private_dispositions'][0]['api_key'] = 'synthetic-secret-canary'
    elif mutation == 'source_hash':
        body['events'][0]['source_event_hash'] = '0' * 64
        body['events'][0]['portable_event_digest'] = event_digest(body['events'][0])
    elif mutation == 'foreign_path':
        body['private_dispositions'][0]['lineage_path'][-1] = endpoint('event', 'other-event')
    changed = rehash(safe, body)
    authority = proof(original, fence, changed[0])
    if mutation == 'missing_proof':
        authority.pop('replacement')
    with pytest.raises(SyncStorageError):
        validate_replacement(*changed, authority, [fence], original_revision=original[0], original_body=original[1])


@pytest.mark.asyncio
async def test_archive_index_rejects_later_fence_stale_body_and_concurrent_heads_remain_separate(worlds):
    world = await histories(worlds)
    first = purge(world, 0)
    # A shared review's one reason is shared by both claims; the independent
    # semantic claim for artifact B is a separate member and remains ordinary.
    original = next(pair for pair in world['originals'] if pair[1]['aggregate_type'] == 'review'
        and len(pair[1]['private_content'][0]['claim_ids']) == 2)
    safe = prepare(world['source_runtime'], first, *original)
    sibling = copy.deepcopy(original)
    sibling[0]['created_at'] = '2026-10-25T10:00:00Z'
    sibling_view = prepare(world['source_runtime'], first, *sibling)
    source, runtime = world['source'], world['source_runtime']
    for old, view in ((original, safe), (sibling, sibling_view)):
        with source.transaction() as c:
            store(source, runtime, view)
            index_replacement(runtime, c, *view, proof(old, first, view[0]), [first])
            c.execute('INSERT INTO sync_head VALUES (?,?,?)', ('learning_evidence_stream', view[1]['id'], revision_id(view[0])))
    assert source.fetchone('SELECT COUNT(*) FROM sync_head WHERE object_id=?', (safe[1]['id'],))[0] == 2
    event_id = safe[1]['events'][0]['event']['id']
    assert archived_event(runtime, source.connection, event_id)[0]['source_event_hash'] == original[1]['events'][0]['source_event_hash']
    forged = copy.deepcopy(sibling_view[1])
    forged['events'][0]['source_event_hash'] = '0' * 64
    forged['events'][0]['portable_event_digest'] = event_digest(forged['events'][0])
    changed = rehash(sibling_view, forged)
    with source.transaction() as c:
        store(source, runtime, changed)
        with pytest.raises(SyncStorageError):
            index_replacement(runtime, c, *changed, proof(sibling, first, changed[0]), [first])


@pytest.mark.asyncio
async def test_safe_state_basis_rejects_disposition_escalation_old_fact_rewrite_and_noop(worlds):
    from app.sync_evidence import payload_schema
    world = await histories(worlds)
    first = purge(world, 0)
    views = first_views(world, first)
    _, basis = next(pair for pair in views if pair[1][1]['aggregate_type'] == 'state')
    source, runtime = world['source'], world['source_runtime']
    body = {key: copy.deepcopy(basis[1][key]) for key in basis[1] if key != 'replaces'}
    body.update(history_schema=4, basis_view_ids=[revision_id(basis[0])],
        basis_event_ids=sorted(item['event']['id'] for item in basis[1]['events']), purge_ids=basis[1]['replaces']['purge_ids'])
    revision = packet('learning_evidence_stream', body) | dict(schema_version=4, parents=body['basis_view_ids'])
    assert payload_schema(body) == 4
    with pytest.raises(SyncStorageError, match='no_new_facts'):
        validate_continuation(runtime, source.connection, revision, body)
    changed = copy.deepcopy(body)
    changed['events'][0]['source_device_id'] = 'forged-device'
    changed['events'][0]['portable_event_digest'] = event_digest(changed['events'][0])
    with pytest.raises(SyncStorageError):
        validate_continuation(runtime, source.connection, *rehash((revision, body), changed))
    changed = copy.deepcopy(body)
    changed['purge_ids'] = ['forged-purge', *body['purge_ids']]
    with pytest.raises(SyncStorageError, match='unauthorized_disposition'):
        validate_continuation(runtime, source.connection, *rehash((revision, body), changed))
    foreign = next(pair[1] for pair in views if pair[1][1]['aggregate_type'] != 'state')
    changed = copy.deepcopy(body)
    changed['basis_view_ids'] = [revision_id(foreign[0])]
    wrong_revision = rehash((revision | dict(parents=changed['basis_view_ids']), body), changed)
    with pytest.raises(SyncStorageError, match='basis_object'):
        validate_continuation(runtime, source.connection, *wrong_revision)


@pytest.mark.asyncio
async def test_independent_review_after_erasure_remains_ordinary_and_run_reason_is_bounded(worlds):
    world = await histories(worlds)
    first = purge(world, 0)
    first_views(world, first)
    review = world['reviews'].review(IDENTITY, world['claims'][1]['id'], 'question', 'new-independent-note', 'after-clear')
    from app.sync_evidence import stream_id
    ordinary = capture(world['source'], 'learning_evidence_stream', stream_id('review', review['id']))
    apply(world['target'], *ordinary)
    assert world['target'].fetchone('SELECT reason FROM learning_review_action WHERE id=?', (review['id'],))[0] == 'new-independent-note'
    invalid = copy.deepcopy(world['runs'][0][1])
    invalid['state']['reason'] = 'synthetic-private-secret-canary'
    with pytest.raises(SyncStorageError):
        validate_payload(packet('learning_analysis_run', invalid), invalid)


@pytest.mark.asyncio
async def test_replacement_projection_copy_is_erased_without_erasing_other_claim_then_stale_archive_is_blocked(worlds):
    from app.sync_evidence import stream_id
    world = await histories(worlds)
    a, b = world['claims']
    world['reviews'].review(IDENTITY, a['id'], 'supersede', 'private-replacement-only-copy', 'replace', replacement_claim_id=b['id'])
    original = capture(world['source'], 'learning_evidence_stream', stream_id('claim', a['id']))
    original[0]['lineage'] = [dict(kind='learning_artifact', object_id=item) for item in sorted(world['artifacts'])]
    first = purge(world, 1)
    safe = prepare(world['source_runtime'], first, *original)
    assert safe[1]['projection']['claim']['status'] == 'superseded'
    assert safe[1]['projection']['claim']['statement'] == original[1]['projection']['claim']['statement']
    assert safe[1]['projection']['replacements'][0]['reason'] == '内容已彻底删除'
    assert len(safe[1]['private_content']) == 1
    assert 'private-replacement-only-copy' not in encode(safe[1]).decode()
    runtime, source = world['source_runtime'], world['source']
    authority = proof(original, first, safe[0])
    with source.transaction() as c:
        store(source, runtime, safe)
        index_replacement(runtime, c, *safe, authority, [first])
    second = purge(world, 0)
    with pytest.raises(SyncStorageError, match='residual_body_fenced'):
        archived_event(runtime, source.connection, safe[1]['events'][0]['event']['id'])
    latest = prepare(runtime, second, *safe)
    assert latest[1]['private_content'] == []
    assert latest[1]['projection']['claim']['status'] == 'invalidated'
    validate_replacement(*latest, proof(original, second, latest[0]), runtime.history_fences,
        original_revision=safe[0], original_body=safe[1])

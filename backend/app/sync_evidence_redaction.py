"""Fence-authorized surviving evidence views, separate from original events.

The host validates original journal/group membership, stores these views, and
replaces each disposed head independently. Schema 3 requires a checked v2
RedactedRange. Schema 4 is an ordinary new Change: validate_continuation must
check every basis_view_id is an actual direct parent of the same kind/object/
owner, already verified by index_replacement or index_continuation. Old event
envelopes/dispositions are exact copies; only normal fully hashed new events
and typed projection facts may be added. The host stores and indexes each
accepted view/continuation in the same transaction, before exposing its head.
No API labels a post-purge SQL hash as an original source hash.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib

from . import sync_evidence as evidence
from .evidence_events import _event_hash
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_history_redaction import known_fences, _fences, _root, PROOF_FIELDS
from .sync_event_ext import _instant
from .sync_storage import SyncStorageError


KIND = 'learning_evidence_stream'
BASE_FIELDS = {'owner_id', 'id', 'aggregate_type', 'aggregate_id', 'events', 'private_content', 'projection'}
BODY_FIELDS = BASE_FIELDS | {'history_schema', 'replaces', 'private_dispositions', 'claim_dispositions', 'basis_view_ids', 'basis_event_ids'}
CONTINUATION_FIELDS = BODY_FIELDS - {'replaces'} | {'purge_ids'}
ENVELOPE_FIELDS = {'event', 'source_event_hash', 'source_device_id', 'previous_event_id',
    'source_portable_event_digest', 'portable_event_digest'}
PRIVATE_FIELDS = {'event_id', 'claim_ids', 'fields', 'private_content', 'purge_id', 'purged_at', 'lineage_path'}
CLAIM_FIELDS = {'claim_id', 'purge_id', 'purged_at', 'lineage_path'}
SCOPE_FIELDS = {'claim_ids', 'event_ids', 'private_event_ids', 'paths'}
ROOTS = {'artifact', 'learning_artifact', 'verification'}
PLACEHOLDERS = {'statement': '内容已彻底删除', 'reason': None, 'note': None,
    'scope': 'artifact', 'verification_method': 'redacted'}


def fail(reason):
    raise SyncStorageError('sync_evidence_redaction_' + reason)


def exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        fail('fields')


def ids(values):
    evidence.SS(values)
    if values != sorted(set(values)):
        fail('identities')
    return values


def endpoint(kind, identifier):
    if kind not in {'event', 'claim'}:
        fail('scope')
    evidence._id(identifier)
    return dict(kind='learning_evidence_' + kind, object_id=identifier)


def path(value, kind, identifier, fence):
    if type(value) is not list or not 2 <= len(value) <= 64:
        fail('path')
    roots = [_root(item) for item in value]
    if (roots[0] not in {_root(item) for item in fence['target_roots']} or roots[0][0] not in ROOTS
            or value[-1] != endpoint(kind, identifier)):
        fail('path')
    permitted = ROOTS | {'learning_evidence_claim', 'learning_evidence_event', 'learning_verification_submission',
        'learning_batch_review_action', 'learning_review_action', 'learning_evidence_follow_up'}
    if any(name not in permitted for name, _ in roots):
        fail('path')


def scope(runtime, fence):
    callback = getattr(runtime, 'history_evidence_scope', None)
    if callback is None:
        fail('scope_required')
    value = callback(fence)
    exact(value, SCOPE_FIELDS)
    for key in ('claim_ids', 'event_ids', 'private_event_ids'):
        ids(value[key])
    if not set(value['private_event_ids']) <= set(value['event_ids']) or type(value['paths']) is not list:
        fail('scope')
    paths = {}
    for item in value['paths']:
        exact(item, {'kind', 'object_id', 'lineage_path'})
        path(item['lineage_path'], item['kind'], item['object_id'], fence)
        key = item['kind'], item['object_id']
        if key in paths:
            fail('scope')
        paths[key] = item['lineage_path']
    required = {('claim', item) for item in value['claim_ids']} | {('event', item) for item in value['event_ids']}
    if paths.keys() != required:
        fail('scope')
    return value, paths


def event_digest(envelope):
    return hashlib.sha256(b'nautilus/portable-evidence-redacted-event/1\0' + encode(
        {key: value for key, value in envelope.items() if key != 'portable_event_digest'})).hexdigest()


def payload_schema(body):
    return body.get('history_schema', 1)


def _purge_ids(body):
    return body['replaces']['purge_ids'] if body['history_schema'] == 3 else body['purge_ids']


def event_claim_ids(event, payload):
    claims = set(payload.get('claim_ids', []))
    claims.update(payload[key] for key in ('claim_id', 'superseded_claim_id', 'replacement_claim_id') if payload.get(key))
    if event['aggregate_type'] == 'claim':
        claims.add(event['aggregate_id'])
    return sorted(claims)


def redacted_payload(event):
    payload = evidence._json(event['payload_json'])
    for field in payload.keys() & PLACEHOLDERS.keys():
        payload[field] = '内容已彻底删除' if field == 'reason' and event['event_type'] == 'claim.replaced' else PLACEHOLDERS[field]
    payload.pop('private_content_hash', None)
    return payload


def safe_event(envelope, disposition=None):
    evidence._shape({'event': evidence._shape(evidence._EVENT), 'source_event_hash': evidence._sha,
        'source_device_id': evidence._id, 'previous_event_id': evidence.NS,
        'source_portable_event_digest': evidence._sha, 'portable_event_digest': evidence._sha})(envelope)
    if event_digest(envelope) != envelope['portable_event_digest']:
        fail('event_integrity')
    event = envelope['event']
    if event['event_type'] not in evidence._EVENT_PAYLOADS or event['aggregate_type'] != evidence._EVENT_AGGREGATE[event['event_type']]:
        fail('event_type')
    fields, optional = evidence._EVENT_PAYLOADS[event['event_type']]
    payload = evidence._json(event['payload_json'])
    evidence._shape(fields | {'private_content_hash': evidence._sha}, optional=optional | {'private_content_hash'})(payload)
    if disposition is None:
        original = {key: value for key, value in envelope.items() if key not in {'source_portable_event_digest', 'portable_event_digest'}}
        original['portable_event_digest'] = envelope['source_portable_event_digest']
        evidence._event(original)
    else:
        if (disposition['event_id'] != event['id'] or disposition['fields'] != sorted(payload.keys() & PLACEHOLDERS.keys())
                or disposition['private_content'] != (event['schema_version'] == 2)
                or payload != redacted_payload(event)):
            fail('event_disposition')
        if not set(event_claim_ids(event, payload)) <= set(disposition['claim_ids']):
            fail('event_disposition')
    return payload


def _validation_body(body):
    """Use existing typed validators on a temporary local validation chain.

    These temporary hashes are never exported or called source provenance.
    Original hashes remain separately bound by the fence-authorized envelopes.
    """
    flat = {key: deepcopy(body[key]) for key in BASE_FIELDS}
    dispositions = {item['event_id']: item for item in body['private_dispositions']}
    previous, local_events = {}, []
    for envelope in body['events']:
        safe_event(envelope, dispositions.get(envelope['event']['id']))
        local = deepcopy(envelope['event'])
        key = local['aggregate_type'], local['aggregate_id']
        local['previous_hash'] = previous.get(key)
        if local['id'] in dispositions:
            local['schema_version'] = 1
        digest = _event_hash(local)
        previous[key] = digest
        temporary = {key: deepcopy(value) for key, value in envelope.items()
            if key not in {'source_portable_event_digest', 'portable_event_digest'}}
        temporary.update(event=local, source_event_hash=digest)
        temporary['portable_event_digest'] = evidence.portable_event_digest(temporary)
        local_events.append(temporary)
    flat['events'] = local_events
    return flat


def _validate_dispositions(body, fences=None):
    event_map = {item['event']['id']: item for item in body['events']}
    for collection, fields, identifier, kind in ((body['private_dispositions'], PRIVATE_FIELDS, 'event_id', 'event'),
            (body['claim_dispositions'], CLAIM_FIELDS, 'claim_id', 'claim')):
        if type(collection) is not list:
            fail('dispositions')
        seen = set()
        for item in collection:
            exact(item, fields)
            evidence._id(item[identifier]); evidence._id(item['purge_id']); _instant(item['purged_at'])
            if item[identifier] in seen or item['purge_id'] not in _purge_ids(body):
                fail('dispositions')
            seen.add(item[identifier])
            if kind == 'event':
                if item['event_id'] not in event_map:
                    fail('event_disposition')
                ids(item['claim_ids']); ids(item['fields']); evidence._b(item['private_content'])
                if not item['claim_ids'] or not set(item['fields']) <= PLACEHOLDERS.keys():
                    fail('event_disposition')
            if fences is not None:
                if item['purge_id'] not in fences:
                    fail('fence_required')
                path(item['lineage_path'], kind, item[identifier], fences[item['purge_id']])


def validate_body(body):
    exact(body, BODY_FIELDS if body.get('history_schema') == 3 else CONTINUATION_FIELDS)
    if body['history_schema'] not in {3, 4}:
        fail('schema')
    ids(body['basis_view_ids']); ids(body['basis_event_ids'])
    for identifier in body['basis_view_ids']:
        evidence._sha(identifier)
    if body['history_schema'] == 3:
        exact(body['replaces'], {'revision_id', 'schema_version', 'purge_ids'})
        evidence._sha(body['replaces']['revision_id'])
        if type(body['replaces']['schema_version']) is not int or body['replaces']['schema_version'] not in {1, 4}:
            fail('schema')
    elif not body['basis_view_ids'] or not body['basis_event_ids']:
        fail('basis_required')
    ids(_purge_ids(body))
    if not _purge_ids(body):
        fail('fence_required')
    _validate_dispositions(body)
    evidence._validate_stream(_validation_body(body))
    invalidated = {item['claim_id'] for item in body['claim_dispositions']}
    if not invalidated <= _projection_claims(body):
        fail('claim_disposition')
    disposed = {item['event_id'] for item in body['private_dispositions']}
    for envelope in body['events']:
        event = envelope['event']
        payload = evidence._json(event['payload_json'])
        if (event['event_type'] == 'claim.created' and event['aggregate_id'] in invalidated
                or event['event_type'] == 'follow_up.created' and payload['claim_id'] in invalidated) and event['id'] not in disposed:
            fail('projection_disposition')
    if any(set(item['claim_ids']) & invalidated for item in body['private_content']):
        fail('residual_body_fenced')
    expected = _redact_projection(body['projection'], body['events'], body['private_dispositions'], body['claim_dispositions'])
    if expected != body['projection']:
        fail('projection_disposition')


def _redact_projection(projection, envelopes, private, claims):
    result = deepcopy(projection)
    invalidated = {item['claim_id'] for item in claims}
    by_event = {item['event_id']: item for item in private}
    masks = {}
    for envelope in envelopes:
        event = envelope['event']
        item = by_event.get(event['id'])
        if item is not None:
            payload = evidence._json(event['payload_json'])
            masks[event['event_type'], payload['id']] = set(item['fields'])
    for key, value in result.items():
        event_type = {'claim': 'claim.created', 'replacements': 'claim.replaced', 'reviews': 'review.recorded',
            'batches': 'batch.reviewed', 'follow_up': 'follow_up.created'}.get(key)
        for row in value if type(value) is list else [value] if value is not None else []:
            if event_type is not None:
                for field in masks.get((event_type, row['id']), set()) & row.keys():
                    row[field] = '内容已彻底删除' if field == 'reason' and event_type == 'claim.replaced' else PLACEHOLDERS[field]
            if key == 'claim' and row['id'] in invalidated:
                row['status'] = 'invalidated'
            if key == 'follow_up' and row['claim_id'] in invalidated:
                row['status'] = 'cancelled'
            if key == 'replacements' and invalidated & {row['superseded_claim_id'], row['replacement_claim_id']}:
                # ReviewService also stores this typed copy without a separate
                # claim.replaced event. Its claim bindings authorize erasure;
                # no missing event or source digest is manufactured.
                row['reason'] = '内容已彻底删除'
    return result


def _projection_claims(body):
    result = set()
    claim = body['projection'].get('claim')
    if claim:
        result.add(claim['id'])
    follow = body['projection'].get('follow_up')
    if follow:
        result.add(follow['claim_id'])
    for row in body['projection'].get('replacements', []):
        result.update((row['superseded_claim_id'], row['replacement_claim_id']))
    return result


def _remaining_safe(runtime, body, fences):
    disposed = {item['event_id'] for item in body['private_dispositions']}
    invalidated = {item['claim_id'] for item in body['claim_dispositions']}
    events = {item['event']['id']: item for item in body['events']}
    private = {item['event_id'] for item in body['private_content']}
    for fence in fences.values():
        value, _ = scope(runtime, fence)
        affected = set(value['event_ids']) & events.keys()
        if affected - disposed or set(value['private_event_ids']) & private:
            fail('residual_body_fenced')
        if (set(value['claim_ids']) & _projection_claims(body)) - invalidated:
            fail('residual_projection_fenced')


def prepare(runtime, fence, revision, body):
    """Read original archive bytes supplied before sync erasure, never SQL text."""
    revision = normalize_revision(revision)
    evidence.validate_payload(revision, body)
    if revision['kind'] != KIND or revision['workspace_id'] != runtime.workspace:
        fail('object')
    known = known_fences(runtime, fence)
    current_scope, _ = scope(runtime, known[fence['purge_id']])
    current_events = {item['event']['id'] for item in body['events']}
    if (not set(current_scope['event_ids']) & current_events and not set(current_scope['claim_ids']) & _projection_claims(body)
            and not {_root(root) for root in fence['target_roots']} & {_root(root) for root in revision['lineage']}
            and fence['purge_id'] not in body.get('replaces', {}).get('purge_ids', [])):
        fail('unrelated')
    values = deepcopy(body)
    source = body['replaces']['revision_id'] if revision['schema_version'] == 3 else revision_id(revision)
    private = {item['event_id']: deepcopy(item) for item in body.get('private_dispositions', [])}
    claims = {item['claim_id']: deepcopy(item) for item in body.get('claim_dispositions', [])}
    original_private = {item['event_id']: item for item in body['private_content']}
    relevant = (set(_purge_ids(body)) if body.get('history_schema') in {3, 4} else set()) | {fence['purge_id']}
    envelopes = []
    for original in body['events']:
        event = deepcopy(original['event'])
        identifier = event['id']
        payload = evidence._json(event['payload_json'])
        candidates = []
        if identifier in private:
            old = private[identifier]
            candidates.append((old['purge_id'], old['lineage_path']))
        for purge_id, item in known.items():
            value, paths = scope(runtime, item)
            if identifier not in value['event_ids']:
                continue
            if (event['schema_version'] == 2) != (identifier in value['private_event_ids']):
                fail('scope_private')
            relevant.add(purge_id)
            candidates.append((purge_id, paths['event', identifier]))
        if candidates:
            purge_id, lineage = min(candidates, key=lambda item: encode(list(item)))
            associated = (private[identifier]['claim_ids'] if identifier in private else original_private[identifier]['claim_ids']
                if identifier in original_private else event_claim_ids(event, payload))
            private[identifier] = dict(event_id=identifier, claim_ids=associated, fields=sorted(payload.keys() & PLACEHOLDERS.keys()),
                private_content=event['schema_version'] == 2, purge_id=purge_id, purged_at=known[purge_id]['created_at'], lineage_path=lineage)
            event['payload_json'] = evidence.canonical(redacted_payload(event))
        envelope = dict(event=event, source_event_hash=original['source_event_hash'], source_device_id=original['source_device_id'],
            previous_event_id=original['previous_event_id'], source_portable_event_digest=original.get('source_portable_event_digest', original['portable_event_digest']))
        envelope['portable_event_digest'] = event_digest(envelope)
        envelopes.append(envelope)
    for identifier in _projection_claims(body):
        candidates = []
        if identifier in claims:
            item = claims[identifier]
            candidates.append((item['purge_id'], item['lineage_path']))
        for purge_id, item in known.items():
            value, paths = scope(runtime, item)
            if identifier in value['claim_ids']:
                relevant.add(purge_id)
                candidates.append((purge_id, paths['claim', identifier]))
        if candidates:
            purge_id, lineage = min(candidates, key=lambda item: encode(list(item)))
            claims[identifier] = dict(claim_id=identifier, purge_id=purge_id, purged_at=known[purge_id]['created_at'], lineage_path=lineage)
    values.update(history_schema=3, events=envelopes,
        replaces=dict(revision_id=source, schema_version=body['replaces']['schema_version'] if revision['schema_version'] == 3 else revision['schema_version'], purge_ids=sorted(relevant)),
        basis_view_ids=deepcopy(body.get('basis_view_ids', [])), basis_event_ids=deepcopy(body.get('basis_event_ids', [])),
        private_dispositions=[private[key] for key in sorted(private)], claim_dispositions=[claims[key] for key in sorted(claims)],
        private_content=[item for item in values['private_content'] if item['event_id'] not in private])
    values.pop('purge_ids', None)
    values['projection'] = _redact_projection(values['projection'], envelopes, values['private_dispositions'], values['claim_dispositions'])
    validate_body(values)
    _remaining_safe(runtime, values, known)
    roots = {_root(item) for item in revision['lineage']}
    erased = {_root(item) for key in relevant for item in known[key]['target_roots']}
    roots -= erased
    references = []
    from .sync_domain_links import artifact_pins
    pins=artifact_pins(KIND,values)
    for kind, identifier, role in dependencies(values):
        callback = getattr(runtime, 'logical_reference', None)
        if callback is None:
            fail('survivor_reference_unavailable')
        local_owner = next((owner for owner, portable in runtime.owner_mapping.items() if portable == values['owner_id']), None)
        if local_owner is None:
            fail('owner_mismatch')
        for fact in sorted(pins.get(identifier,())) if kind=='learning_artifact' and identifier in pins else [None]:
            options=dict(fact_event_id=fact) if fact else {}
            ref, inherited = callback(kind, identifier, role, local_owner, skip=(KIND, values['id']),**options)
            if ref is not None:
                references.append(ref)
                if role == 'content':
                    roots.add((ref['kind'], ref['object_id']))
                    roots.update(_root(item) for item in inherited)
    if roots & erased:
        fail('residual_lineage_fenced')
    raw = encode(values)
    canonical = known[min(relevant)]
    safe = normalize_revision(revision | dict(schema_version=3, operation='put', parents=[source], refs=references,
        lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)],
        payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json'),
        origin_device_id=canonical['initiator_device_id'], created_at=canonical['created_at']))
    return safe, values


def dependencies(body):
    flat = _validation_body(body)
    references = evidence.dependencies(KIND, flat)
    historical = set()
    disposed = {item['event_id'] for item in body['private_dispositions']}
    historical_events = {item['event']['id'] for item in body['events']} if body['history_schema'] == 3 else set(body['basis_event_ids'])
    for envelope in body['events']:
        if envelope['event']['id'] in disposed:
            payload = evidence._json(envelope['event']['payload_json'])
            if payload.get('artifact_id'):
                historical.add(('learning_artifact', payload['artifact_id']))
            historical.update(('learning_evidence_claim', value) for value in event_claim_ids(envelope['event'], payload))
        if envelope['event']['id'] in historical_events and envelope['event']['event_type'] == 'state.derived':
            payload = evidence._json(envelope['event']['payload_json'])
            historical.update(('learning_evidence_claim', value) for key in ('participating_claim_ids', 'excluded_claim_ids') for value in payload[key])
    return sorted((kind, identifier, 'organization' if (kind, identifier) in historical else role)
        for kind, identifier, role in references)


def validate_replacement(revision, body, original_proof, fences, *, original_revision=None, original_body=None):
    revision = normalize_revision(revision)
    evidence.validate_payload(revision, body)
    if revision['schema_version'] != 3 or revision['kind'] != KIND:
        fail('schema')
    exact(original_proof, PROOF_FIELDS | {'proof_version', 'replacement'})
    from .sync_receive import position
    position(original_proof['position']); evidence._id(original_proof['group_id']); evidence._i(original_proof['group_member_index'])
    if original_proof['proof_version'] != 2 or original_proof['group_member_index'] < 0:
        fail('proof')
    replacement = original_proof['replacement']
    if type(replacement) is not dict:
        fail('fields')
    exact(replacement, {'source_revision_id', 'revision'} | ({'source_revision'} if 'source_revision' in replacement else set()))
    source = body['replaces']['revision_id']
    if (original_proof['workspace_id'] != revision['workspace_id'] or original_proof['revision_id'] != source
            or original_proof['object'] != dict(kind=KIND, object_id=body['id']) or revision['parents'] != [source]
            or replacement['source_revision_id'] != source or replacement['revision'] != revision):
        fail('proof')
    if 'source_revision' in replacement:
        metadata = normalize_revision(replacement['source_revision'])
        if (revision_id(metadata) != source or metadata['schema_version'] != body['replaces']['schema_version']
                or any(metadata[key] != revision[key] for key in ('workspace_id', 'kind', 'object_id'))):
            fail('source_revision')
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision['workspace_id'])
    if set(body['replaces']['purge_ids']) - known.keys() or original_proof['purge_id'] not in body['replaces']['purge_ids']:
        fail('fence_required')
    proof_path = original_proof['lineage_path']
    if type(proof_path) is not list or not 2 <= len(proof_path) <= 64:
        fail('path')
    if (_root(proof_path[0]) not in {_root(root) for root in known[original_proof['purge_id']]['target_roots']}
            or proof_path[-1] != dict(kind=KIND, object_id=body['id'])):
        fail('path')
    _validate_dispositions(body, known)
    erased = {_root(root) for key in body['replaces']['purge_ids'] for root in known[key]['target_roots']}
    if erased & {_root(root) for root in revision['lineage']}:
        fail('residual_lineage_fenced')
    if original_revision is not None:
        evidence.validate_payload(original_revision, original_body)
        original_id = original_body['replaces']['revision_id'] if original_revision['schema_version'] == 3 else revision_id(original_revision)
        if original_id != source:
            fail('source_revision')
        for key in ('owner_id', 'id', 'aggregate_type', 'aggregate_id'):
            if body[key] != original_body[key]:
                fail('source_facts_changed')
        for key in ('basis_view_ids', 'basis_event_ids'):
            if body[key] != original_body.get(key, []):
                fail('source_facts_changed')
        source_events = {item['event']['id']: item for item in original_body['events']}
        original_private = {item['event_id']: item['claim_ids'] for item in original_body['private_content']}
        original_private.update({item['event_id']: item['claim_ids'] for item in original_body.get('private_dispositions', [])})
        if [item['event']['id'] for item in body['events']] != [item['event']['id'] for item in original_body['events']]:
            fail('source_facts_changed')
        disposed = {item['event_id'] for item in body['private_dispositions']}
        for envelope in body['events']:
            original = source_events[envelope['event']['id']]
            expected = deepcopy(original['event'])
            if expected['id'] in disposed:
                item = next(value for value in body['private_dispositions'] if value['event_id'] == expected['id'])
                required_claims = original_private.get(expected['id'], event_claim_ids(expected, evidence._json(expected['payload_json'])))
                if item['claim_ids'] != required_claims:
                    fail('source_private_changed')
                expected['payload_json'] = evidence.canonical(redacted_payload(expected))
            if (envelope['event'] != expected or envelope['source_event_hash'] != original['source_event_hash']
                    or envelope['source_device_id'] != original['source_device_id'] or envelope['previous_event_id'] != original['previous_event_id']
                    or envelope['source_portable_event_digest'] != original.get('source_portable_event_digest', original['portable_event_digest'])):
                fail('source_facts_changed')
        if body['private_content'] != [item for item in original_body['private_content'] if item['event_id'] not in disposed]:
            fail('source_private_changed')
        if body['projection'] != _redact_projection(original_body['projection'], body['events'], body['private_dispositions'], body['claim_dispositions']):
            fail('source_projection_changed')
    return revision, body


def _load(runtime, c, identifier):
    store = runtime.stores['learning']
    row = evidence._row(c, 'SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,))
    if row is None:
        fail('archive_unavailable')
    revision = parse(store.cipher.open(row['revision_cipher']))
    if revision_id(revision) != identifier:
        fail('archive_integrity')
    row = evidence._row(c, 'SELECT content_cipher FROM sync_payload WHERE sha256=?', (revision['payload']['sha256'],))
    if row is None:
        fail('archive_unavailable')
    body = parse(store.cipher.open(row['content_cipher']))
    evidence.validate_payload(revision, body)
    return revision, body


def fingerprint(envelope):
    return envelope['source_event_hash'], envelope.get('source_portable_event_digest', envelope['portable_event_digest']), envelope['source_device_id']


def index_replacement(runtime, c, revision, body, original_proof, fences):
    if not c.in_transaction:
        fail('transaction_required')
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, original_proof, known)
    _remaining_safe(runtime, body, known)
    identifier = revision_id(revision)
    if _load(runtime, c, identifier) != (revision, body):
        fail('archive_integrity')
    source = body['replaces']['revision_id']
    previous = evidence._row(c, 'SELECT * FROM sync_evidence_history_replacement WHERE source_revision_id=?', (source,))
    if previous is not None and previous['replacement_revision_id'] != identifier:
        old_revision, old_body = _load(runtime, c, previous['replacement_revision_id'])
        if (not set(old_body['replaces']['purge_ids']) <= set(body['replaces']['purge_ids'])
                or not {item['event_id'] for item in old_body['private_dispositions']} <= {item['event_id'] for item in body['private_dispositions']}
                or not {item['claim_id'] for item in old_body['claim_dispositions']} <= {item['claim_id'] for item in body['claim_dispositions']}):
            fail('nonmonotonic_replacement')
        validate_replacement(revision, body, original_proof, known, original_revision=old_revision, original_body=old_body)
    for envelope in body['events']:
        event_id = envelope['event']['id']
        prior = evidence._row(c, 'SELECT * FROM sync_evidence_history_event WHERE event_id=?', (event_id,))
        if prior is not None:
            if (prior['source_event_hash'], prior['source_portable_event_digest'], prior['source_device_id']) != fingerprint(envelope):
                fail('event_collision')
            if prior['replacement_revision_id'] != identifier:
                _, old = _load(runtime, c, prior['replacement_revision_id'])
                if event_id in {item['event_id'] for item in old['private_dispositions']} and event_id not in {item['event_id'] for item in body['private_dispositions']}:
                    fail('nonmonotonic_replacement')
        c.execute('''INSERT INTO sync_evidence_history_event VALUES (?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
            replacement_revision_id=excluded.replacement_revision_id''', (event_id, identifier, *fingerprint(envelope)))
    c.execute('''INSERT INTO sync_evidence_history_replacement VALUES (?,?,?,1) ON CONFLICT(source_revision_id) DO UPDATE SET
        replacement_revision_id=excluded.replacement_revision_id,purge_ids_json=excluded.purge_ids_json''',
        (source, identifier, encode(body['replaces']['purge_ids']).decode()))


def archived_event(runtime, c, event_id):
    """Read exactly one verified safe event; current fences guard every body."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_evidence_history_event'").fetchone():
        return None
    indexed = evidence._row(c, 'SELECT * FROM sync_evidence_history_event WHERE event_id=?', (event_id,))
    if indexed is None:
        return None
    revision, body = _load(runtime, c, indexed['replacement_revision_id'])
    source = evidence._row(c, 'SELECT * FROM sync_evidence_history_replacement WHERE source_revision_id=?', (body['replaces']['revision_id'],))
    if source is None or source['verified'] != 1 or source['replacement_revision_id'] != indexed['replacement_revision_id']:
        fail('archive_unverified')
    known = known_fences(runtime)
    if set(body['replaces']['purge_ids']) - known.keys():
        fail('fence_required')
    _validate_dispositions(body, known)
    _remaining_safe(runtime, body, known)
    envelope = next((item for item in body['events'] if item['event']['id'] == event_id), None)
    if envelope is None or fingerprint(envelope) != (indexed['source_event_hash'], indexed['source_portable_event_digest'], indexed['source_device_id']):
        fail('event_collision')
    return envelope, revision, body


def snapshot_after_redaction(c, identifier, rows, read_archive):
    """Return False for ordinary capture, None for no change, or typed schema4."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_evidence_history_event'").fetchone():
        return False
    indexed = [c.execute('SELECT 1 FROM sync_evidence_history_event WHERE event_id=?', (row['id'],)).fetchone() is not None for row in rows]
    if not any(indexed):
        return False
    runtime = getattr(read_archive, '__self__', None)
    if runtime is None or not hasattr(runtime, 'stores') or not hasattr(runtime, 'workspace'):
        fail('archive_authority_required')
    selected = c.execute('SELECT revision_id FROM sync_selected WHERE kind=? AND object_id=?', (KIND, identifier)).fetchone()
    heads = [row[0] for row in c.execute('SELECT revision_id FROM sync_head WHERE kind=? AND object_id=?', (KIND, identifier))]
    if len(heads) != 1 or selected is not None and selected[0] != heads[0]:
        fail('archive_selection_required')
    parent, basis = _verified_basis(runtime, c, heads[0])
    by_event = {item['event']['id']: item for item in basis['events']}
    if not by_event.keys() <= {row['id'] for row in rows}:
        fail('basis_events_missing')
    owner = rows[0]['owner_id']
    private_disposed = {item['event_id'] for item in basis['private_dispositions']}
    envelopes, private, previous = [], [], {}
    for row in rows:
        key = row['aggregate_type'], row['aggregate_id']
        previous_id = previous.get(key)
        if row['event_hash'] != _event_hash(row):
            fail('local_history_mismatch')
        if row['id'] in by_event:
            envelope = deepcopy(by_event[row['id']])
            source = envelope['event']
            if any(source[field] != row[field] for field in source if field not in {'owner_id', 'previous_hash'}):
                fail('local_history_mismatch')
        else:
            origin = evidence._row(c, 'SELECT * FROM sync_event_origin WHERE event_id=?', (row['id'],))
            if origin:
                archive = read_archive(origin['revision_id'])
                source = next((item for item in archive['events'] if item['event']['id'] == row['id']), None)
                if source is None or source['source_event_hash'] != origin['source_event_hash'] or origin['local_event_hash'] != row['event_hash']:
                    fail('archive_integrity')
                ordinary = {field: deepcopy(value) for field, value in source.items() if field != 'source_portable_event_digest'}
                if 'source_portable_event_digest' in source:
                    ordinary['portable_event_digest'] = source['source_portable_event_digest']
                evidence._event(ordinary)
            else:
                ordinary = dict(event={field: row[field] for field in evidence._EVENT}, source_event_hash=row['event_hash'],
                    source_device_id=runtime.device, previous_event_id=previous_id)
                ordinary['portable_event_digest'] = evidence.portable_event_digest(ordinary)
                evidence._event(ordinary)
            envelope = {field: deepcopy(value) for field, value in ordinary.items() if field != 'portable_event_digest'}
            envelope['source_portable_event_digest'] = ordinary['portable_event_digest']
            envelope['portable_event_digest'] = event_digest(envelope)
        if envelope['previous_event_id'] != previous_id:
            fail('basis_chain')
        envelopes.append(envelope)
        previous[key] = row['id']
        if row['schema_version'] == 2 and row['id'] not in private_disposed:
            raw = evidence._row(c, 'SELECT * FROM learning_evidence_private_content WHERE owner_id=? AND event_id=?', (owner, row['id']))
            if raw is None or raw['purged_at'] is not None or raw['content_json'] is None:
                fail('purge_requires_fence')
            private.append(dict(event_id=row['id'], claim_ids=evidence._json(raw['claim_ids_json']), content=evidence._json(raw['content_json'])))
    key = evidence._json(identifier)
    value = {field: deepcopy(basis[field]) for field in BASE_FIELDS}
    value.update(history_schema=4, basis_view_ids=[heads[0]], basis_event_ids=sorted(by_event), purge_ids=deepcopy(_purge_ids(basis)),
        private_dispositions=deepcopy(basis['private_dispositions']), claim_dispositions=deepcopy(basis['claim_dispositions']),
        events=envelopes, private_content=private,
        projection=evidence._stream_projection(c, owner, basis['aggregate_type'], basis['aggregate_id'], key))
    validate_body(value)
    if all(value[field] == basis[field] for field in BASE_FIELDS):
        return None
    _remaining_safe(runtime, value, known_fences(runtime))
    return value


def _verified_basis(runtime, c, identifier):
    revision, body = _load(runtime, c, identifier)
    known = known_fences(runtime)
    roots = {_root(item) for item in revision['lineage']} | {(revision['kind'], revision['object_id'])}
    if any(roots & {_root(item) for item in fence['target_roots']} for fence in known.values()):
        fail('basis_fenced')
    if revision['schema_version'] == 3:
        row = evidence._row(c, 'SELECT * FROM sync_evidence_history_replacement WHERE source_revision_id=?', (body['replaces']['revision_id'],))
        if row is None or row['verified'] != 1 or row['replacement_revision_id'] != identifier:
            fail('basis_unverified')
    elif revision['schema_version'] == 4:
        row = evidence._row(c, 'SELECT * FROM sync_evidence_continuation WHERE revision_id=?', (identifier,))
        if row is None or row['verified'] != 1 or evidence._json(row['basis_view_ids_json']) != body['basis_view_ids']:
            fail('basis_unverified')
    else:
        fail('basis_schema')
    _remaining_safe(runtime, body, known)
    return revision, body


def validate_continuation(runtime, c, revision, body):
    """Read-only validation; no transaction is needed, but host must serialize writes."""
    revision = normalize_revision(revision)
    evidence.validate_payload(revision, body)
    if revision['kind'] != KIND or revision['schema_version'] != 4 or revision['workspace_id'] != runtime.workspace:
        fail('schema')
    if len(body['basis_view_ids']) != 1 or revision['parents'] != body['basis_view_ids']:
        fail('basis_parent')
    _, basis = _verified_basis(runtime, c, body['basis_view_ids'][0])
    if any(body[key] != basis[key] for key in ('owner_id', 'id', 'aggregate_type', 'aggregate_id')):
        fail('basis_object')
    if body['private_dispositions'] != basis['private_dispositions'] or body['claim_dispositions'] != basis['claim_dispositions'] or body['purge_ids'] != _purge_ids(basis):
        fail('unauthorized_disposition')
    previous = {item['event']['id']: item for item in basis['events']}
    if body['basis_event_ids'] != sorted(previous):
        fail('basis_events')
    incoming = {item['event']['id']: item for item in body['events']}
    if any(incoming.get(identifier) != envelope for identifier, envelope in previous.items()):
        fail('basis_events_changed')
    retained = {item['event_id']: item for item in body['private_content']}
    if any(retained.get(item['event_id']) != item for item in basis['private_content']):
        fail('basis_private_changed')
    if all(body[field] == basis[field] for field in BASE_FIELDS):
        fail('no_new_facts')
    _remaining_safe(runtime, body, known_fences(runtime))
    return revision, body


def index_continuation(runtime, c, revision, body):
    if not c.in_transaction:
        fail('transaction_required')
    revision, body = validate_continuation(runtime, c, revision, body)
    identifier = revision_id(revision)
    if _load(runtime, c, identifier) != (revision, body):
        fail('archive_integrity')
    c.execute('INSERT OR IGNORE INTO sync_evidence_continuation VALUES (?,?,1)', (identifier, encode(body['basis_view_ids']).decode()))


def _projection_masks(body):
    masks = {}
    private = {item['event_id']: item for item in body['private_dispositions']}
    for envelope in body['events']:
        event = envelope['event']
        if event['id'] not in private:
            continue
        payload = evidence._json(event['payload_json'])
        table = {'claim.created': 'learning_evidence_claim', 'claim.replaced': 'learning_claim_replacement',
            'review.recorded': 'learning_review_action', 'batch.reviewed': 'learning_batch_review_action',
            'follow_up.created': 'learning_evidence_follow_up'}.get(event['event_type'])
        if table:
            masks[table, payload['id']] = set(private[event['id']]['fields'])
    invalidated = {item['claim_id'] for item in body['claim_dispositions']}
    claim = body['projection'].get('claim')
    if claim and claim['id'] in invalidated:
        masks.setdefault(('learning_evidence_claim', claim['id']), set()).add('status')
    follow = body['projection'].get('follow_up')
    if follow and follow['claim_id'] in invalidated:
        masks.setdefault(('learning_evidence_follow_up', follow['id']), set()).add('status')
    for row in body['projection'].get('replacements', []):
        if invalidated & {row['superseded_claim_id'], row['replacement_claim_id']}:
            masks.setdefault(('learning_claim_replacement', row['id']), set()).add('reason')
    return masks


def _put_projection(c, table, row, mask, mutable=()):
    values = evidence._wire_values(row)
    previous = evidence._row(c, 'SELECT * FROM ' + table + ' WHERE id=?', (row['id'],))
    if previous is None:
        c.execute('INSERT INTO ' + table + ' (' + ','.join(values) + ') VALUES (' + ','.join('?' for _ in values) + ')', tuple(values.values()))
        return
    if previous['owner_id'] != row['owner_id']:
        fail('owner_mismatch')
    for field, value in values.items():
        if field in mask or field in mutable:
            continue
        old = previous[field]
        if field in evidence._JSON_COLUMNS.values() and old is not None and value is not None:
            old, value = evidence._json(old), evidence._json(value)
        if old != value:
            fail('projection_collision')
    changes = {field: values[field] for field in mask & values.keys() if previous[field] != values[field]}
    if changes:
        c.execute('UPDATE ' + table + ' SET ' + ','.join(field + '=?' for field in changes) + ' WHERE id=? AND owner_id=?',
            (*changes.values(), row['id'], row['owner_id']))


def _project_events(c, revision, body, owner):
    disposed = {item['event_id']: item for item in body['private_dispositions']}
    chains = {}
    trigger = c.execute("SELECT sql FROM sqlite_master WHERE name='learning_evidence_event_no_update'").fetchone()
    try:
        if trigger:
            c.execute('DROP TRIGGER learning_evidence_event_no_update')
        for envelope in body['events']:
            source = envelope['event']
            key = source['aggregate_type'], source['aggregate_id']
            local = source | dict(owner_id=owner, previous_hash=chains.get(key))
            local['event_hash'] = _event_hash(local)
            old = evidence._row(c, 'SELECT * FROM learning_evidence_event WHERE id=?', (source['id'],))
            origin = evidence._row(c, 'SELECT * FROM sync_event_origin WHERE event_id=?', (source['id'],))
            if old:
                if old['owner_id'] != owner:
                    fail('owner_mismatch')
                if old['event_hash'] != _event_hash(old):
                    fail('local_history_integrity')
                expected = dict(old)
                expected.pop('event_hash')
                if source['id'] in disposed:
                    expected['payload_json'] = evidence.canonical(redacted_payload(expected))
                expected.update(previous_hash=local['previous_hash'])
                if any(expected[field] != local[field] for field in expected):
                    fail('event_collision')
                if origin and origin['source_event_hash'] != envelope['source_event_hash']:
                    fail('event_collision')
                if old != local:
                    c.execute('UPDATE learning_evidence_event SET payload_json=?,previous_hash=?,event_hash=? WHERE id=? AND owner_id=?',
                        (local['payload_json'], local['previous_hash'], local['event_hash'], source['id'], owner))
                if origin:
                    c.execute('UPDATE sync_event_origin SET local_event_hash=? WHERE event_id=?', (local['event_hash'], source['id']))
            else:
                c.execute('INSERT INTO learning_evidence_event (' + ','.join(local) + ') VALUES (' + ','.join('?' for _ in local) + ')', tuple(local.values()))
                c.execute('INSERT INTO sync_event_origin VALUES (?,?,?,?)', (source['id'], revision_id(revision), envelope['source_event_hash'], local['event_hash']))
            chains[key] = local['event_hash']
    finally:
        if trigger:
            c.execute(trigger[0])
    for private in body['private_content']:
        evidence._put(c, 'learning_evidence_private_content', dict(event_id=private['event_id'], owner_id=owner,
            claim_ids=private['claim_ids'], content=private['content'], purged_at=None), key='event_id')
    for item in body['private_dispositions']:
        if not item['private_content']:
            continue
        previous = evidence._row(c, 'SELECT * FROM learning_evidence_private_content WHERE event_id=?', (item['event_id'],))
        claims = evidence.canonical(item['claim_ids'])
        if previous is None:
            c.execute('INSERT INTO learning_evidence_private_content VALUES (?,?,?,?,?)', (item['event_id'], owner, claims, None, item['purged_at']))
        else:
            if previous['owner_id'] != owner or previous['claim_ids_json'] != claims:
                fail('private_collision')
            if previous['purged_at'] is None:
                c.execute('UPDATE learning_evidence_private_content SET content_json=NULL,purged_at=? WHERE event_id=?', (item['purged_at'], item['event_id']))
            elif previous['content_json'] is not None:
                fail('private_collision')


def project(runtime, c, revision, body, local_owner, original_proof, fences):
    if not c.in_transaction:
        fail('transaction_required')
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, original_proof, known)
    _remaining_safe(runtime, body, known)
    _project_authorized(c, revision, body, local_owner)


def project_continuation(runtime, c, revision, body, local_owner):
    """Requires an SQL transaction and a verified direct basis; SQL only."""
    if not c.in_transaction:
        fail('transaction_required')
    revision, body = validate_continuation(runtime, c, revision, body)
    _project_authorized(c, revision, body, local_owner, update_current=True)


def _project_authorized(c, revision, body, local_owner, *, update_current=False):
    if c.execute('SELECT 1 FROM local_identity WHERE id=?', (local_owner,)).fetchone() is None:
        fail('local_owner_missing')
    evidence._mapping(c, local_owner, body['owner_id'])
    for kind, identifier, role in dependencies(body):
        row = evidence._row(c, 'SELECT * FROM ' + kind + ' WHERE id=? AND owner_id=?', (identifier, local_owner))
        if row is None:
            fail('dependency_missing')
        if role == 'content':
            evidence._owned(c, kind, identifier, local_owner)
    masks = _projection_masks(body)
    for key, value in body['projection'].items():
        table = {'claim': 'learning_evidence_claim', 'replacements': 'learning_claim_replacement', 'revisit_items': 'learning_revisit_item',
            'reviews': 'learning_review_action', 'batches': 'learning_batch_review_action', 'follow_up': 'learning_evidence_follow_up',
            'current': 'learning_derived_state', 'history': 'learning_derived_state_history'}[key]
        for row in value if type(value) is list else [value] if value is not None else []:
            if key == 'claim':
                evidence._raw_identity(c, local_owner, row['artifact_id'], row['content_version'], row['fact_event_id'])
            if key == 'current':
                old = evidence._row(c, 'SELECT id FROM learning_derived_state WHERE owner_id=? AND criterion_id=? AND dimension_id=?',
                    (local_owner, row['criterion_id'], row['dimension_id']))
                if old and old['id'] != row['id']:
                    if not update_current:
                        continue  # A historical disposition never rolls back a later current calculation.
                    c.execute('DELETE FROM learning_derived_state WHERE owner_id=? AND id=?', (local_owner, old['id']))
            mutable = {'status'} if key == 'claim' else {'status', 'decided_at'} if key == 'follow_up' else {'status', 'updated_at', 'reason', 'due_at', 'claim_id', 'dimension_id'} if key == 'revisit_items' else set()
            _put_projection(c, table, row | dict(owner_id=local_owner), masks.get((table, row['id']), set()), mutable)
    _project_events(c, revision, body, local_owner)

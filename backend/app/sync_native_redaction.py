"""Further erasure of a real native retained-history archive.

The proof replaces the actual schema5 member, never a hypothetical pre-Sync
member. Native missing-field metadata remains attached to the retained facts.
"""
from copy import deepcopy
import hashlib

from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_history_redaction import _fences, _root, known_fences
from .sync_storage import SyncStorageError


def fail(reason):
    raise SyncStorageError('sync_native_redaction_' + reason)


def inner(body):
    if body.get('native_history') is not True:
        return body
    return {key: value for key, value in body.items() if key not in {'native_history', 'replaces'}}


def _kind(body):
    return 'reading_state' if body.get('reading_schema') == 5 else body['source_kind']


def validate_body(body):
    from .sync_native_history import component, ASSESSMENT, EVIDENCE, CONVERSATION
    if body.get('native_history') is not True:
        fail('schema')
    replaces = body.get('replaces')
    if type(replaces) is not dict or set(replaces) != {'revision_id', 'schema_version', 'purge_ids'} or replaces['schema_version'] != 5:
        fail('source_schema')
    from .sync_event_ext import _hash
    _hash(replaces['revision_id'])
    value = inner(body)
    if replaces['purge_ids'] != value['baseline_fences']:
        fail('fences')
    kind = _kind(value)
    component(kind).validate_body(value, **({'view': True} if kind in ASSESSMENT | EVIDENCE | CONVERSATION else {}))


def validate_payload(revision, body):
    revision = normalize_revision(revision)
    validate_body(body)
    if (revision['schema_version'] != 3 or revision['operation'] != 'put' or revision['kind'] != _kind(body)
            or revision['object_id'] != body['id'] or revision['parents'] != [body['replaces']['revision_id']]):
        fail('revision')
    raw = encode(body)
    if revision['payload'] != dict(codec='json', sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw)):
        fail('digest')


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def represented_objects(body):
    from .sync_native_history import component, CONVERSATION
    validate_body(body)
    kind, value = _kind(body), inner(body)
    return component(kind).represented_objects(value) if kind in CONVERSATION else component(kind).represented_objects(kind, value)


def dependencies(body):
    from .sync_native_history import component, CONVERSATION
    validate_body(body)
    kind, value = _kind(body), inner(body)
    return component(kind).dependencies(value) if kind in CONVERSATION else component(kind).dependencies(kind, value)


def _assessment(runtime, value, known):
    from . import sync_assessment_redaction as safe
    kind = _kind(value)
    previous = [{key: item[key] for key in safe.DISPOSITION_FIELDS} for item in value['private_dispositions']]
    disposed = safe._select_dispositions(runtime, kind, value['source_body'], known, previous)
    value['source_body'] = safe._apply_masks(kind, value['source_body'], disposed)
    value['private_dispositions'] = [item | dict(body_missing=True) for item in disposed]


def _evidence(runtime, value, known):
    from . import sync_evidence as evidence, sync_evidence_redaction as safe
    from .evidence_events import _event_hash
    source = value['source_body']
    private = {item['event_id']: deepcopy(item) for item in value['private_dispositions']}
    claims = {item['claim_id']: deepcopy(item) for item in value['claim_dispositions']}
    original_private = {item['event_id']: item for item in source['private_content']}
    scopes = {key: safe.scope(runtime, fence) for key, fence in known.items()}
    for envelope in source['events']:
        event = envelope['event']; identifier = event['id']
        candidates = [(key, paths['event', identifier]) for key, (scope, paths) in scopes.items() if identifier in scope['event_ids']]
        if identifier in private:
            candidates.append((private[identifier]['purge_id'], private[identifier]['lineage_path']))
        if candidates:
            purge_id, path = min(candidates, key=lambda item: encode(list(item)))
            associated = (private[identifier]['claim_ids'] if identifier in private else original_private[identifier]['claim_ids']
                if identifier in original_private else sorted(safe.event_claim_ids(event, evidence._json(event['payload_json']))))
            private[identifier] = dict(event_id=identifier, claim_ids=associated,
                fields=sorted(evidence._json(event['payload_json']).keys() & safe.PLACEHOLDERS.keys()),
                private_content=event['schema_version'] == 2, purge_id=purge_id,
                purged_at=private[identifier]['purged_at'] if identifier in private and private[identifier]['purge_id']==purge_id else known[purge_id]['created_at'],
                lineage_path=path, body_missing=True)
            event['payload_json'] = evidence.canonical(safe.redacted_payload(event))
            if 'source_event_hash' in envelope:
                envelope['source_portable_event_digest'] = envelope.get('source_portable_event_digest', envelope['portable_event_digest'])
                envelope['portable_event_digest'] = safe.event_digest(envelope)
    # Retained hashes describe these safe retained bytes. They are never put
    # in the original-source index; the real native member is pinned above.
    previous = {}
    for envelope in source['events']:
        event = envelope['event']
        if 'retained_event_hash' in envelope:
            event['previous_hash'] = previous.get(event['aggregate_id'])
            envelope['retained_event_hash'] = _event_hash(event)
        previous[event['aggregate_id']] = envelope.get('retained_event_hash', envelope.get('source_event_hash'))
    for row in value['claim_sources']:
        identifier = row['id']
        candidates = [(key, paths['claim', identifier]) for key, (scope, paths) in scopes.items() if identifier in scope['claim_ids']]
        if identifier in claims:
            candidates.append((claims[identifier]['purge_id'], claims[identifier]['lineage_path']))
        if candidates:
            purge_id, path = min(candidates, key=lambda item: encode(list(item)))
            claims[identifier] = dict(claim_id=identifier, purge_id=purge_id, purged_at=known[purge_id]['created_at'], lineage_path=path, body_missing=True)
    value['private_dispositions'] = [private[key] for key in sorted(private)]
    value['claim_dispositions'] = [claims[key] for key in sorted(claims)]
    source['private_content'] = [row for row in source['private_content'] if row['event_id'] not in private]
    source['projection'] = safe._redact_projection(source['projection'], source['events'], value['private_dispositions'], value['claim_dispositions'])


def _masked(runtime, body, known):
    from .sync_native_history import ASSESSMENT, CONVERSATION
    value = deepcopy(inner(body)); kind = _kind(value)
    if kind in ASSESSMENT:
        _assessment(runtime, value, known)
    elif kind == 'learning_evidence_stream':
        _evidence(runtime, value, known)
    elif kind in CONVERSATION and kind!='reading_state':
        from . import sync_baseline_conversation as native, sync_conversation_redaction as safe
        records=native._records(kind,value['source_body'])
        disposed={(item['source_table'],item['key']['id']):item for item in value['private_dispositions']}
        for purge_id,fence in known.items():
            for key,path in safe._scope(runtime,fence).items():
                if key in records and key not in disposed:
                    if (key[0]=='conversation' and value['source_body']['title_source']=='manual'
                            and not (path[0]['kind'] in {'ordinary_conversation','coach_conversation'} and path[0]['object_id']==value['id'])):
                        continue
                    item=dict(source_table=key[0],key={'id':key[1]},fields=sorted(safe.MASKS[key[0]]),
                        purge_id=purge_id,purged_at=fence['created_at'],lineage_path=path,unavailable_fields=[])
                    disposed[key]=item
                    for field,mask in safe.MASKS[key[0]].items():
                        records[key][0][field]=safe._metadata(records[key][0][field]) if key[0]=='ai_run' and field=='snapshot' else deepcopy(mask)
        value['private_dispositions']=[disposed[key] for key in sorted(disposed)]
    else:
        # Whole-object native tombstones already have no remaining body.
        return value
    value['baseline_fences'] = sorted({item['purge_id'] for name in ('private_dispositions', 'claim_dispositions') for item in value.get(name, [])})
    return value


def prepare(runtime, fence, revision, body):
    from .sync_native_history import component
    from .sync_domain_links import artifact_pins
    revision = normalize_revision(revision)
    if revision['schema_version'] == 3:
        validate_payload(revision, body)
    else:
        component(revision['kind']).validate_payload(revision, body)
    known = known_fences(runtime, fence)
    value = _masked(runtime, body, known)
    if value == inner(body):
        component(revision['kind']).validate_fences(revision, body, known)
        return revision, body
    original = body['replaces']['revision_id'] if body.get('native_history') else revision_id(revision)
    value.update(native_history=True, replaces=dict(revision_id=original, schema_version=5, purge_ids=value['baseline_fences']))
    validate_body(value)
    owner = next((owner for owner, portable in runtime.owner_mapping.items() if portable == value['owner_id']), None)
    if owner is None:
        fail('owner')
    erased = {_root(root) for fence in known.values() for root in fence['target_roots']}
    roots = {_root(root) for root in revision['lineage']} - erased
    refs = {}; pins = artifact_pins(revision['kind'], value)
    for logical, identifier, role in dependencies(value):
        for fact in sorted(pins.get(identifier, ())) if logical == 'learning_artifact' and identifier in pins else [None]:
            try:
                ref, inherited = runtime.logical_reference(logical, identifier, role, owner,
                    skip=(revision['kind'], revision['object_id']), **(dict(fact_event_id=fact) if fact else {}))
            except SyncStorageError as error:
                error.add_note('Native replacement dependency: '+revision['kind']+' -> '+logical+' ('+role+')')
                raise
            if ref:
                refs[encode(ref)] = ref
                if role == 'content':
                    roots.add((ref['kind'], ref['object_id'])); roots.update(_root(root) for root in inherited)
    if roots & erased:
        fail('remaining_lineage')
    raw = encode(value); canonical = known[min(value['baseline_fences'])]
    result = normalize_revision(revision | dict(schema_version=3, parents=[original], refs=list(refs.values()),
        lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)],
        origin_device_id=canonical['initiator_device_id'], created_at=canonical['created_at'],
        payload=dict(codec='json', sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw))))
    component(revision['kind']).validate_fences(result, value, known)
    return result, value


def validate_replacement(revision, body, proof, fences, *, original_revision=None, original_body=None):
    from .sync_native_history import component
    from .sync_redaction import validate_proof
    validate_payload(revision, body)
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision['workspace_id'])
    if proof['purge_id'] not in known:
        fail('fence_required')
    validate_proof(proof, known[proof['purge_id']])
    if proof['replacement']['revision'] != revision or proof['revision_id'] != body['replaces']['revision_id']:
        fail('proof')
    metadata = proof['replacement'].get('source_revision')
    if metadata is None or metadata['schema_version'] != 5 or revision_id(metadata) != body['replaces']['revision_id']:
        fail('source_metadata')
    component(revision['kind']).validate_fences(revision, body, known)
    if original_revision is not None:
        if original_body is None:
            fail('source_body')
        prior = inner(original_body)
        expected_source = original_body['replaces']['revision_id'] if original_body.get('native_history') else revision_id(original_revision)
        if expected_source != body['replaces']['revision_id'] or not set(prior['baseline_fences']) <= set(body['baseline_fences']):
            fail('source_metadata')
        # The caller's stored scopes are not needed to prove that only typed
        # private fields changed; the new dispositions supply those masks.
        expected = _apply_declared(prior, inner(body))
        if expected != inner(body):
            fail('source_facts_changed')
    return revision, body


def _apply_declared(prior, after):
    from .sync_native_history import ASSESSMENT, CONVERSATION
    result = deepcopy(prior); kind = _kind(result)
    if kind in ASSESSMENT:
        from . import sync_assessment_redaction as safe
        result['source_body'] = safe._apply_masks(kind, result['source_body'], after['private_dispositions'])
    elif kind == 'learning_evidence_stream':
        from . import sync_evidence as evidence, sync_evidence_redaction as safe
        from .evidence_events import _event_hash
        disposed = {item['event_id'] for item in after['private_dispositions']}
        previous = {}
        for item in result['source_body']['events']:
            event = item['event']
            if event['id'] in disposed:
                event['payload_json'] = evidence.canonical(safe.redacted_payload(event))
                if 'source_event_hash' in item:
                    item['source_portable_event_digest'] = item.get('source_portable_event_digest', item['portable_event_digest'])
                    item['portable_event_digest'] = safe.event_digest(item)
            if 'retained_event_hash' in item:
                event['previous_hash'] = previous.get(event['aggregate_id'])
                item['retained_event_hash'] = _event_hash(event)
            previous[event['aggregate_id']] = item.get('retained_event_hash', item.get('source_event_hash'))
        result['source_body']['private_content'] = [item for item in result['source_body']['private_content'] if item['event_id'] not in disposed]
        result['source_body']['projection'] = safe._redact_projection(result['source_body']['projection'], result['source_body']['events'], after['private_dispositions'], after['claim_dispositions'])
        result['claim_dispositions'] = deepcopy(after['claim_dispositions'])
    elif kind in CONVERSATION and kind!='reading_state':
        from . import sync_baseline_conversation as native, sync_conversation_redaction as safe
        records=native._records(kind,result['source_body'])
        old={(item['source_table'],item['key']['id']):item for item in prior['private_dispositions']}
        for item in after['private_dispositions']:
            key=item['source_table'],item['key']['id']
            if key in old:
                if item!=old[key]:fail('retained_disposition_changed')
            else:
                if item['unavailable_fields'] or key not in records:fail('new_disposition')
                for field,mask in safe.MASKS[key[0]].items():
                    records[key][0][field]=safe._metadata(records[key][0][field]) if key[0]=='ai_run' and field=='snapshot' else deepcopy(mask)
    result['private_dispositions'] = deepcopy(after['private_dispositions'])
    result['baseline_fences'] = deepcopy(after['baseline_fences'])
    return result


def index_replacement(runtime, c, revision, body, proof, fences):
    from .sync_history_store import TABLES
    if not c.in_transaction:
        fail('transaction')
    validate_replacement(revision, body, proof, fences)
    table = TABLES[revision['kind']]; source = body['replaces']['revision_id']
    cipher = runtime.stores['learning'].cipher
    old = c.execute('SELECT replacement_revision_id FROM ' + table + ' WHERE source_revision_id=?', (source,)).fetchone()
    identifier = old[0] if old else source
    row = c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,)).fetchone()
    if row:
        prior = parse(cipher.open(row[0]))
        payload = c.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?', (prior['payload']['sha256'],)).fetchone()
        if payload:
            validate_replacement(revision, body, proof, fences, original_revision=prior, original_body=parse(cipher.open(payload[0])))
    c.execute('INSERT INTO ' + table + ' VALUES (?,?,?,1) ON CONFLICT(source_revision_id) DO UPDATE SET '
        'replacement_revision_id=excluded.replacement_revision_id,purge_ids_json=excluded.purge_ids_json',
        (source, revision_id(revision), encode(body['baseline_fences']).decode()))


def project(runtime, c, revision, body, owner, proof, fences):
    validate_replacement(revision, body, proof, fences)
    from .sync_native_history import project as project_native
    return project_native(runtime, c, revision, body, owner, lambda _: fail('unexpected_blob'))

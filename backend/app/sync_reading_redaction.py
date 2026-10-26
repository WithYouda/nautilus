"""Fence-authorized empty reading choices; organization and room links survive.

The host validates immutable group membership, archives bytes and owns head
selection. This component never retains the source choice or issues receipts.
"""
from copy import deepcopy
import hashlib

from . import sync_reading as reading
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_history_redaction import PROOF_FIELDS, _fences, _root, known_fences
from .sync_storage import SyncStorageError, _hash


KIND = 'reading_state'
KINDS = frozenset({KIND})
BODY_FIELDS = {'id', 'owner_id', 'scope_kind', 'scope_id', 'state', 'reading_schema', 'replaces'}


def fail(reason):
    raise SyncStorageError('sync_reading_redaction_' + reason)


def exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):fail('fields')


def validate_body(body):
    exact(body, BODY_FIELDS)
    if type(body['reading_schema']) is not int or body['reading_schema'] != 3 or body['state'] is not None:
        fail('schema')
    reading.validate(KIND, {key: value for key, value in body.items() if key not in {'reading_schema', 'replaces'}})
    replaces = body['replaces']
    exact(replaces, {'revision_id', 'schema_version', 'purge_ids'})
    from .sync_event_ext import _hash as digest
    digest(replaces['revision_id'])
    if type(replaces['schema_version']) is not int or replaces['schema_version'] not in {1,5}:
        fail('source_schema')
    identifiers = replaces['purge_ids']
    if type(identifiers) is not list or not identifiers or any(type(value) is not str or not value for value in identifiers):
        fail('purge_ids')
    if identifiers != sorted(set(identifiers)):fail('purge_ids')


def validate_payload(revision, body):
    revision = normalize_revision(revision)
    validate_body(body)
    if (revision['kind'] != KIND or revision['schema_version'] != 3 or revision['operation'] != 'put'
            or revision['object_id'] != body['id'] or revision['parents'] != [body['replaces']['revision_id']]
            or revision['lineage'] or any(ref['role'] != 'organization' for ref in revision['refs'])):
        fail('schema')
    raw = encode(body)
    if revision['payload'] != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json'):
        fail('payload_digest')


def represented_objects(body):
    validate_body(body)
    return {(KIND, body['id'])}


def dependencies(body):
    validate_body(body)
    return [('conversation' if body['scope_kind'] == 'conversation' else 'learning_question_discussion',
             body['scope_id'], 'organization')]


def logical_dependencies(body):
    return [dict(kind=kind, object_id=identifier, role=role) for kind, identifier, role in dependencies(body)]


def _source(revision, source, body):
    source = normalize_revision(source)
    if (source['schema_version'] != body['replaces']['schema_version'] or source['operation'] not in {'put', 'resolve'}
            or revision_id(source) != body['replaces']['revision_id']
            or (source['workspace_id'], source['kind'], source['object_id']) !=
               (revision['workspace_id'], KIND, body['id'])):
        fail('source_revision')
    organization = [ref for ref in source['refs'] if ref['role'] == 'organization']
    anchor_kinds = {'conversation', 'conversation_identity'} if body['scope_kind'] == 'conversation' else {'question_discussion'}
    if not any(ref['kind'] in anchor_kinds and ref['object_id'] == body['scope_id'] for ref in organization):
        fail('organization_reference')
    return source, organization


def _authority(revision, body, source, fences):
    from .sync_redaction import fenced_root
    source, organization = _source(revision, source, body)
    if revision['refs'] != organization:fail('organization_reference')
    for identifier in body['replaces']['purge_ids']:
        if identifier not in fences:fail('fence_required')
        if fenced_root(source, fences[identifier]) is None:fail('scope_unrelated')
    canonical = fences[min(body['replaces']['purge_ids'])]
    if (revision['origin_device_id'], revision['created_at']) != (canonical['initiator_device_id'], canonical['created_at']):
        fail('fence_metadata')
    return source


def _source_archive(runtime, identifier):
    store = runtime.stores['learning']
    connection = getattr(runtime, 'connection', None)
    row = (connection.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,)).fetchone()
        if connection is not None else store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,)))
    if row is None:fail('source_revision_required')
    return parse(store.cipher.open(row[0]))


def prepare(runtime, fence, revision, body):
    revision = normalize_revision(revision)
    reading.validate_payload(revision, body)
    if revision['kind'] != KIND or revision['workspace_id'] != runtime.workspace:fail('object')
    if body['owner_id'] not in runtime.owner_mapping.values():
        fail('owner_mismatch')
    known = known_fences(runtime, fence)
    if revision['schema_version'] == 3:
        source = _source_archive(runtime, body['replaces']['revision_id'])
        _authority(revision, body, source, known)
        replaces = body['replaces']
    else:
        source = revision
        replaces = dict(revision_id=revision_id(revision), schema_version=revision['schema_version'], purge_ids=[])
    from .sync_redaction import fenced_root
    if fenced_root(source, known[fence['purge_id']]) is None:fail('scope_unrelated')
    identifiers = sorted(set(replaces['purge_ids']) | {key for key, value in known.items() if fenced_root(source, value) is not None})
    value = {key: deepcopy(body[key]) for key in ('id', 'owner_id', 'scope_kind', 'scope_id')}
    value.update(state=None, reading_schema=3, replaces=replaces | dict(purge_ids=identifiers))
    _, organization = _source(revision, source, value)
    raw = encode(value); canonical = known[min(identifiers)]
    safe = normalize_revision(source | dict(schema_version=3, operation='put', parents=[replaces['revision_id']],
        refs=organization, lineage=[], origin_device_id=canonical['initiator_device_id'], created_at=canonical['created_at'],
        payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json')))
    validate_payload(safe, value)
    _authority(safe, value, source, known)
    return safe, value


def validate_replacement(revision, body, proof, fences, *, original_revision=None, original_body=None, manifest=None):
    revision = normalize_revision(revision)
    validate_payload(revision, body)
    exact(proof, PROOF_FIELDS | {'proof_version', 'replacement'})
    from .sync_receive import position
    from .sync_event_ext import _hash as digest
    actor, partition, seq = position(proof['position'])
    reading._id(proof['group_id']); digest(proof['revision_id'])
    if type(proof['group_member_index']) is not int or proof['group_member_index'] < 0:fail('member')
    if type(proof['proof_version']) is not int or proof['proof_version'] != 2:fail('proof_version')
    if (partition != 'learning' or proof['workspace_id'] != revision['workspace_id']
            or proof['revision_id'] != body['replaces']['revision_id'] or proof['purge_id'] not in body['replaces']['purge_ids']
            or proof['object'] != dict(kind=KIND, object_id=body['id'])):
        fail('proof_relationship')
    replacement = proof['replacement']
    exact(replacement, {'source_revision_id', 'revision', 'source_revision'})
    if replacement['source_revision_id'] != proof['revision_id'] or replacement['revision'] != revision:
        fail('proof_relationship')
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision['workspace_id'])
    source = _authority(revision, body, replacement['source_revision'], known)
    path = proof['lineage_path']
    if (type(path) is not list or not 1 <= len(path) <= 64 or path[-1] != proof['object']
            or path[0] not in [dict(kind=source['kind'], object_id=source['object_id']), *source['lineage']]
            or _root(path[0]) not in {_root(root) for root in known[proof['purge_id']]['target_roots']}):
        fail('path')
    from .sync_redaction import CONTENT_DESCENDANTS
    nodes = [_root(node) for node in path]
    if any(left != right and right[0] not in CONTENT_DESCENDANTS.get(left[0], set()) for left, right in zip(nodes, nodes[1:])):
        fail('path')
    if manifest is not None:
        if (manifest.get('workspace_id') != proof['workspace_id'] or manifest.get('group_id') != proof['group_id']
                or proof['group_member_index'] >= len(manifest.get('members', []))):fail('member')
        change = dict(actor_id=actor, partition=partition, seq=seq, group_id=proof['group_id'], revision_id=proof['revision_id'], revision=source)
        expected = dict(position=proof['position'], revision_id=proof['revision_id'], change_digest=_hash(b'nautilus/change/3\0', change))
        if manifest['members'][proof['group_member_index']] != expected:fail('member')
    if original_revision is not None:
        if original_body is None:fail('source_required')
        original_revision = normalize_revision(original_revision)
        reading.validate_payload(original_revision, original_body)
        prior_source = original_body['replaces']['revision_id'] if original_revision['schema_version'] == 3 else revision_id(original_revision)
        if (prior_source != proof['revision_id'] or any(original_body[key] != body[key] for key in ('id', 'owner_id', 'scope_kind', 'scope_id'))):
            fail('source_facts_changed')
        if original_revision['schema_version'] == 3 and not set(original_body['replaces']['purge_ids']) <= set(body['replaces']['purge_ids']):
            fail('nonmonotonic_replacement')
    return revision, body


def _load(runtime, c, identifier):
    cipher = runtime.stores['learning'].cipher
    row = c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,)).fetchone()
    if row is None:fail('archive_unavailable')
    revision = parse(cipher.open(row[0]))
    if revision_id(revision) != identifier:fail('archive_integrity')
    row = c.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?', (revision['payload']['sha256'],)).fetchone()
    if row is None:fail('archive_unavailable')
    body = parse(cipher.open(row[0])); reading.validate_payload(revision, body)
    return revision, body


def _check_local_archive(runtime, c, revision, body, proof, known):
    cipher = runtime.stores['learning'].cipher
    row = c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (proof['revision_id'],)).fetchone()
    if row:
        source = parse(cipher.open(row[0]))
        if source != proof['replacement']['source_revision']:fail('source_revision')
        payload = c.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?', (source['payload']['sha256'],)).fetchone()
        if payload:
            validate_replacement(revision, body, proof, known, original_revision=source, original_body=parse(cipher.open(payload[0])))
    prior = c.execute('SELECT replacement_revision_id FROM sync_object_replacement WHERE source_revision_id=?', (proof['revision_id'],)).fetchone()
    if prior and prior[0] != revision_id(revision):
        old_revision, old_body = _load(runtime, c, prior[0])
        validate_replacement(revision, body, proof, known, original_revision=old_revision, original_body=old_body)


def index_replacement(runtime, c, revision, body, proof, fences):
    if not c.in_transaction:fail('transaction_required')
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, proof, known)
    if body['owner_id'] not in runtime.owner_mapping.values():fail('owner_mismatch')
    _check_local_archive(runtime, c, revision, body, proof, known)
    identifier = revision_id(revision)
    if _load(runtime, c, identifier) != (revision, body):fail('archive_integrity')
    c.execute('''INSERT INTO sync_object_replacement VALUES (?,?,?,1) ON CONFLICT(source_revision_id) DO UPDATE SET
        replacement_revision_id=excluded.replacement_revision_id,purge_ids_json=excluded.purge_ids_json''',
        (proof['revision_id'], identifier, encode(body['replaces']['purge_ids']).decode()))


def project(runtime, c, revision, body, local_owner, proof, fences):
    if not c.in_transaction:fail('transaction_required')
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, proof, known)
    if runtime.owner_mapping.get(local_owner) != body['owner_id']:fail('owner_mismatch')
    mapping = c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?', (local_owner,)).fetchone()
    if mapping is None or mapping[0] != body['owner_id']:fail('owner_mismatch')
    _check_local_archive(runtime, c, revision, body, proof, known)
    selected = c.execute('SELECT revision_id FROM sync_selected WHERE kind=? AND object_id=?', (KIND, body['id'])).fetchone()
    if selected and selected[0] not in {proof['revision_id'], revision_id(revision)}:
        prior_revision, prior_body = _load(runtime, c, selected[0])
        if prior_revision['schema_version'] != 3 or prior_body['replaces']['revision_id'] != proof['revision_id']:
            fail('successor_selected')
    c.execute('DELETE FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?',
        (local_owner, body['scope_kind'], body['scope_id']))

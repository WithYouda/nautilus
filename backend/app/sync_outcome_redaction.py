"""Inert surviving completion/follow-up history authorized by purge proofs.

Source facts keep their original statuses and dates. The current SQL view is
erased by the existing business eraser, inside the caller's atomic transaction.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib

from . import sync_evidence as evidence
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_history_redaction import PROOF_FIELDS, _fences, _root, known_fences
from .sync_storage import SyncStorageError


KINDS = frozenset({'learning_completion', 'learning_delayed_follow_up'})
SCHEMA_VERSION = 3
BODY_FIELDS = {'owner_id', 'id', 'outcome_schema', 'source_kind', 'source_body', 'replaces', 'private_dispositions'}
SCOPE_FIELDS = {'source_table', 'key', 'lineage_path'}
DISPOSITION_FIELDS = SCOPE_FIELDS | {'fields', 'purge_id', 'purged_at'}
ROOTS = {'learning_completion', 'learning_delayed_follow_up', 'artifact', 'learning_artifact', 'verification'}
MASKS = {
    'learning_completion': {'content': None, 'contract': None, 'request_fingerprint': None},
    'learning_completion_review': {'result': None, 'user_response': None, 'provider_name': None, 'model': None, 'reason': None},
    'learning_delayed_follow_up': {'standard': None, 'request_fingerprint': None, 'history': None},
    'learning_delayed_attempt': {'submission': None},
    # These are historical exposure facts. SQL clears its current view, while
    # the safe source body retains the original timestamps and arrangement bit.
    'learning_delayed_view': {},
}
SUBMISSION_PRIVATE = {'answers', 'user_report', 'condition', 'result', 'submit_fingerprint'}


def fail(reason):
    raise SyncStorageError('sync_outcome_redaction_' + reason)


def exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        fail('fields')


def endpoint(table, identifier):
    if type(table) is not str or table not in MASKS:
        fail('table')
    evidence._id(identifier)
    return dict(kind=table, object_id=identifier)


def _path(value, table, identifier, fence):
    if type(value) is not list or not 2 <= len(value) <= 64:
        fail('path')
    nodes = [_root(item) for item in value]
    if (nodes[0] not in {_root(item) for item in fence['target_roots']} or nodes[0][0] not in ROOTS
            or value[-1] != endpoint(table, identifier)
            or any(kind not in ROOTS | set(MASKS) | {'learning_verification_submission'} for kind, _ in nodes)):
        fail('path')


def _scope(runtime, fence):
    callback = getattr(runtime, 'history_outcome_scope', None)
    if callback is None:
        fail('scope_required')
    values = callback(fence)
    if type(values) is not list:
        fail('scope')
    result = {}
    for item in values:
        exact(item, SCOPE_FIELDS); exact(item['key'], {'id'})
        key = item['source_table'], item['key']['id']
        _path(item['lineage_path'], *key, fence)
        if key in result:
            fail('scope_collision')
        result[key] = deepcopy(item['lineage_path'])
    return result


def _records(kind, source):
    extras = {'reviews'} if kind == 'learning_completion' else {'attempts', 'views'}
    exact(source, {'owner_id', 'id', 'state'} | extras)
    evidence._id(source['owner_id']); evidence._id(source['id'])
    state_fields = evidence._COMPLETION if kind == 'learning_completion' else evidence._DELAYED
    exact(source['state'], state_fields)
    result = {(kind, source['id']): (source['state'], state_fields)}
    collections = {'reviews': ('learning_completion_review', evidence._COMPLETION_REVIEW)} if kind == 'learning_completion' else {
        'attempts': ('learning_delayed_attempt', evidence._DELAY_ATTEMPT), 'views': ('learning_delayed_view', evidence._VIEW)}
    for name, (table, fields) in collections.items():
        if type(source[name]) is not list:
            fail('fields')
        for row in source[name]:
            exact(row, fields)
            key = table, evidence._id(row['id'])
            if key in result:
                fail('duplicate_identity')
            result[key] = row, fields
    return result


def _disposition(item, fences=None):
    exact(item, DISPOSITION_FIELDS); exact(item['key'], {'id'})
    key = item['source_table'], item['key']['id']
    endpoint(*key)
    evidence._id(item['purge_id'])
    from .sync_event_ext import _instant
    _instant(item['purged_at'])
    if item['fields'] != sorted(MASKS[key[0]]):
        fail('mask')
    if fences is not None:
        if item['purge_id'] not in fences:
            fail('fence_required')
        fence = fences[item['purge_id']]
        _path(item['lineage_path'], *key, fence)
        if item['purged_at'] != fence['created_at']:
            fail('disposition_time')
    elif type(item['lineage_path']) is not list or not item['lineage_path'] or item['lineage_path'][-1] != endpoint(*key):
        fail('path')
    return item


def _disposed(body):
    result = {}
    for item in body['private_dispositions']:
        _disposition(item)
        key = item['source_table'], item['key']['id']
        if key in result:
            fail('disposition_collision')
        result[key] = item
    return result


def _safe_history(value):
    if type(value) is not list:
        fail('history')
    fields = {'operation': evidence._enum('schedule', 'start', 'skip'), 'request_key': evidence._id,
        'fingerprint': _null, 'at': evidence._s}
    for row in value:
        checks = fields | ({'due_at': evidence._s, 'timezone': evidence._s} if type(row) is dict and row.get('operation') == 'schedule' else {})
        evidence._shape(checks)(row)
    return value


def _null(value):
    if value is not None:
        fail('mask')
    return None


def _safe_submission(value):
    if value is None:
        return None
    checks = {key: _null if key in SUBMISSION_PRIVATE else check for key, check in evidence._DELAY_SUBMISSION.items()}
    evidence._shape(checks)(value)
    return value


def _apply_masks(kind, source, dispositions):
    value = deepcopy(source)
    rows = _records(kind, value)
    for item in dispositions:
        key = item['source_table'], item['key']['id']
        if key not in rows:
            fail('disposition_scope')
        row = rows[key][0]
        for field in item['fields']:
            if key[0] == 'learning_delayed_follow_up' and field == 'history':
                row[field] = [record | {'fingerprint': None} for record in row[field]]
            elif key[0] == 'learning_delayed_attempt' and field == 'submission':
                if row[field] is not None:
                    row[field] = {name: None if name in SUBMISSION_PRIVATE else saved for name, saved in row[field].items()}
            else:
                row[field] = deepcopy(MASKS[key[0]][field])
    return value


def _safe_source(body):
    kind, source, disposed = body['source_kind'], body['source_body'], _disposed(body)
    records = _records(kind, source)
    if disposed.keys() - records.keys():
        fail('disposition_scope')
    for key, (row, fields) in records.items():
        checks = dict(fields)
        if key in disposed:
            for field in disposed[key]['fields']:
                checks[field] = (_safe_history if key[0] == 'learning_delayed_follow_up' and field == 'history' else
                    _safe_submission if key[0] == 'learning_delayed_attempt' else _null)
        evidence._shape(checks)(row)
        if row.get('purged_at') is not None:
            fail('source_already_purged')
    parent = kind, source['id']
    # Each supported eraser clears the whole selected aggregate. A safe view
    # cannot silently retain a review, answer, fixed bank or result child.
    if parent not in disposed or records.keys() - disposed.keys():
        fail('incomplete_closure')
    if kind == 'learning_completion':
        if any(row['completion_id'] != source['id'] for row in source['reviews']):
            fail('relationship')
        return
    attempts, phases = {}, set()
    for row in source['attempts']:
        if row['follow_up_id'] != source['id'] or row['phase'] in phases or row['draft_omitted'] != (row['submission'] is None):
            fail('relationship')
        attempts[row['id']] = row; phases.add(row['phase'])
    if any(row['follow_up_id'] != source['id'] or row['attempt_id'] not in attempts for row in source['views']):
        fail('relationship')


def validate_body(body):
    exact(body, BODY_FIELDS)
    if type(body['outcome_schema']) is not int or body['outcome_schema'] != 3 or type(body['source_kind']) is not str or body['source_kind'] not in KINDS:
        fail('schema')
    evidence._id(body['owner_id']); evidence._id(body['id'])
    if type(body['source_body']) is not dict or body['source_body'].get('owner_id') != body['owner_id'] or body['source_body'].get('id') != body['id']:
        fail('object_identity')
    exact(body['replaces'], {'revision_id', 'schema_version', 'purge_ids'})
    evidence._sha(body['replaces']['revision_id'])
    if type(body['replaces']['schema_version']) is not int or body['replaces']['schema_version'] != 1:
        fail('schema')
    purges = body['replaces']['purge_ids']
    if evidence._array(evidence._id)(purges) != sorted(set(purges)) or not purges or type(body['private_dispositions']) is not list:
        fail('fence_required')
    if not body['private_dispositions'] or any(item['purge_id'] not in purges for item in _disposed(body).values()):
        fail('fence_required')
    _safe_source(body)


def validate_payload(revision, body):
    revision = normalize_revision(revision)
    validate_body(body)
    if revision['schema_version'] != 3 or revision['kind'] != body['source_kind'] or revision['object_id'] != body['id'] or revision['operation'] != 'put':
        fail('schema')
    raw = encode(body)
    if revision['payload'] != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json'):
        fail('payload_digest')


def represented_objects(body):
    validate_body(body)
    return set(_records(body['source_kind'], body['source_body']))


def dependencies(body):
    validate_body(body)
    kind, state = body['source_kind'], body['source_body']['state']
    fields = (('action_id', 'learning_action'), ('delegation_id', 'learning_delegation')) if kind == 'learning_completion' else (
        ('outcome_id', 'learning_outcome'), ('delegation_id', 'learning_delegation'),
        ('source_artifact_id', 'learning_artifact'), ('source_criterion_id', 'learning_criterion_version'))
    return sorted((logical, state[field], 'organization') for field, logical in fields if state[field])


def logical_dependencies(body):
    return [dict(kind=kind, object_id=identifier, role=role) for kind, identifier, role in dependencies(body)]


def _check_authority(body, fences):
    source, kind = body['source_body'], body['source_kind']
    for item in body['private_dispositions']:
        _disposition(item, fences)
        root = item['lineage_path'][0]
        if kind == 'learning_completion':
            if root != dict(kind=kind, object_id=source['id']):
                fail('completion_scope')
        elif root['kind'] == kind:
            if root['object_id'] != source['id']:
                fail('delayed_scope')
        elif root['kind'] in {'artifact', 'learning_artifact'}:
            if root['object_id'] != source['state']['source_artifact_id']:
                fail('artifact_scope')
        elif root['kind'] == 'verification':
            artifact = dict(kind='learning_artifact', object_id=source['state']['source_artifact_id'])
            if artifact not in item['lineage_path'][1:-1]:
                fail('verification_artifact_scope')
            if any(node['object_id'] != source['state']['source_artifact_id'] for node in item['lineage_path'][1:-1] if node['kind'] in {'artifact', 'learning_artifact'}):
                fail('verification_artifact_scope')
        else:
            fail('delayed_scope')
    if set(body['replaces']['purge_ids']) - fences.keys():
        fail('fence_required')


def _select(runtime, kind, source, fences, prior=()):
    records = _records(kind, source)
    candidates = {key: [] for key in records}
    for item in prior:
        _disposition(item, fences)
        key = item['source_table'], item['key']['id']
        if key not in candidates:
            fail('disposition_scope')
        candidates[key].append(deepcopy(item))
    for purge_id, fence in fences.items():
        for key, path in _scope(runtime, fence).items():
            if key in candidates:
                candidates[key].append(dict(source_table=key[0], key={'id': key[1]}, fields=sorted(MASKS[key[0]]),
                    purge_id=purge_id, purged_at=fence['created_at'], lineage_path=path))
    return sorted((min(items, key=encode) for items in candidates.values() if items), key=lambda item: (item['source_table'], item['key']['id']))


def _remaining_safe(runtime, body, fences):
    _check_authority(body, fences)
    expected = _select(runtime, body['source_kind'], body['source_body'], fences, body['private_dispositions'])
    if {(item['source_table'], item['key']['id']) for item in expected} - _disposed(body).keys():
        fail('residual_body_fenced')


def prepare(runtime, fence, revision, body):
    revision = normalize_revision(revision)
    evidence.validate_payload(revision, body)
    if revision['kind'] not in KINDS or revision['workspace_id'] != runtime.workspace:
        fail('object')
    known = known_fences(runtime, fence)
    if revision['schema_version'] == 3:
        source, prior, replaces = deepcopy(body['source_body']), body['private_dispositions'], body['replaces']
    else:
        source, prior = deepcopy(body), []
        replaces = dict(revision_id=revision_id(revision), schema_version=1, purge_ids=[])
    records = _records(revision['kind'], source)
    touched = {identifier for identifier, item in known.items() if records.keys() & _scope(runtime, item).keys()}
    if fence['purge_id'] not in touched | set(replaces['purge_ids']):
        fail('scope_unrelated')
    dispositions = _select(runtime, revision['kind'], source, known, prior)
    purge_ids = sorted(set(replaces['purge_ids']) | touched | {item['purge_id'] for item in dispositions})
    value = dict(owner_id=source['owner_id'], id=source['id'], outcome_schema=3, source_kind=revision['kind'],
        source_body=_apply_masks(revision['kind'], source, dispositions), replaces=replaces | dict(purge_ids=purge_ids),
        private_dispositions=dispositions)
    validate_body(value); _remaining_safe(runtime, value, known)
    # These erasers clear every private row in the aggregate. All surviving
    # references below are identities, so no original body lineage survives.
    roots = set()
    references = []
    owner = next((local for local, portable in runtime.owner_mapping.items() if portable == source['owner_id']), None)
    if owner is None:
        fail('owner_mismatch')
    callback = getattr(runtime, 'logical_reference', None)
    from .sync_domain_links import artifact_pins
    pins=artifact_pins(revision['kind'],value)
    for kind, identifier, role in dependencies(value):
        if callback is None:
            fail('survivor_reference_unavailable')
        facts=pins.get(identifier,()) if kind=='learning_artifact' else ()
        options=dict(fact_event_id=next(iter(facts))) if facts else {}
        ref, _ = callback(kind, identifier, role, owner, skip=(revision['kind'], revision['object_id']),**options)
        if ref is not None:
            if ref['role'] != 'organization':
                fail('reference_role')
            references.append(ref)
    raw = encode(value); canonical = known[min(purge_ids)]
    safe = normalize_revision(revision | dict(schema_version=3, operation='put', parents=[replaces['revision_id']], refs=references,
        lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)],
        payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec='json'),
        origin_device_id=canonical['initiator_device_id'], created_at=canonical['created_at']))
    return safe, value


def validate_replacement(revision, body, proof, fences, *, original_revision=None, original_body=None):
    revision = normalize_revision(revision); validate_payload(revision, body)
    exact(proof, PROOF_FIELDS | {'proof_version', 'replacement'})
    from .sync_receive import position
    position(proof['position']); evidence._id(proof['group_id']); evidence._sha(proof['revision_id']); evidence._i(proof['group_member_index'])
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision['workspace_id'])
    if type(proof['proof_version']) is not int or proof['proof_version'] != 2:
        fail('proof_version')
    if (proof['workspace_id'] != revision['workspace_id'] or proof['object'] != dict(kind=revision['kind'], object_id=revision['object_id'])
            or proof['revision_id'] != body['replaces']['revision_id'] or revision['parents'] != [proof['revision_id']]
            or proof['purge_id'] not in body['replaces']['purge_ids']):
        fail('proof_relationship')
    replacement = proof['replacement']
    if type(replacement) is not dict or set(replacement) not in ({'source_revision_id', 'revision'}, {'source_revision_id', 'revision', 'source_revision'}):
        fail('proof_relationship')
    if {key: value for key, value in replacement.items() if key != 'source_revision'} != dict(source_revision_id=proof['revision_id'], revision=revision):
        fail('proof_relationship')
    if 'source_revision' in replacement:
        original = normalize_revision(replacement['source_revision'])
        if (revision_id(original) != proof['revision_id'] or original['workspace_id'] != revision['workspace_id']
                or original['kind'] != revision['kind'] or original['object_id'] != revision['object_id']
                or original['schema_version'] != body['replaces']['schema_version']):
            fail('source_revision')
    if proof['purge_id'] not in known:
        fail('fence_required')
    path = proof['lineage_path']
    if (type(path) is not list or not 1 <= len(path) <= 64 or path[-1] != proof['object']
            or _root(path[0]) not in {_root(root) for root in known[proof['purge_id']]['target_roots']}):
        fail('path')
    _check_authority(body, known)
    erased = {_root(root) for key in body['replaces']['purge_ids'] for root in known[key]['target_roots']}
    if erased & {_root(root) for root in revision['lineage']} or any(ref['role'] != 'organization' for ref in revision['refs']):
        fail('residual_lineage_fenced')
    if original_revision is not None:
        if original_body is None:
            fail('source_required')
        evidence.validate_payload(original_revision, original_body)
        source_id = original_body['replaces']['revision_id'] if original_revision['schema_version'] == 3 else revision_id(original_revision)
        if source_id != body['replaces']['revision_id'] or original_revision['kind'] != revision['kind'] or original_revision['workspace_id'] != revision['workspace_id']:
            fail('source_revision')
        source = original_body['source_body'] if original_revision['schema_version'] == 3 else original_body
        if _apply_masks(revision['kind'], source, body['private_dispositions']) != body['source_body']:
            fail('source_facts_changed')
        if original_revision['schema_version'] == 3 and (not set(original_body['replaces']['purge_ids']) <= set(body['replaces']['purge_ids'])
                or not _disposed(original_body).keys() <= _disposed(body).keys()):
            fail('nonmonotonic_replacement')
    return revision, body


def _load(runtime, c, identifier):
    cipher = runtime.stores['learning'].cipher
    row = c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,)).fetchone()
    if row is None:
        fail('archive_unavailable')
    revision = parse(cipher.open(row[0]))
    row = c.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?', (revision['payload']['sha256'],)).fetchone()
    if row is None or revision_id(revision) != identifier:
        fail('archive_integrity')
    body = parse(cipher.open(row[0])); validate_payload(revision, body)
    return revision, body


def _local_original(runtime, c, revision, body, proof, fences):
    cipher = runtime.stores['learning'].cipher
    row = c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (proof['revision_id'],)).fetchone()
    if row is not None:
        original = parse(cipher.open(row[0]))
        row = c.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?', (original['payload']['sha256'],)).fetchone()
        if row is not None:
            validate_replacement(revision, body, proof, fences, original_revision=original, original_body=parse(cipher.open(row[0])))


def index_replacement(runtime, c, revision, body, proof, fences):
    if not c.in_transaction:
        fail('transaction_required')
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, proof, known)
    _remaining_safe(runtime, body, known); _local_original(runtime, c, revision, body, proof, known)
    identifier = revision_id(revision)
    if _load(runtime, c, identifier) != (revision, body):
        fail('archive_integrity')
    source = body['replaces']['revision_id']
    previous = c.execute('SELECT replacement_revision_id FROM sync_object_replacement WHERE source_revision_id=?', (source,)).fetchone()
    if previous and previous[0] != identifier:
        old_revision, old_body = _load(runtime, c, previous[0])
        validate_replacement(revision, body, proof, known, original_revision=old_revision, original_body=old_body)
    c.execute('''INSERT INTO sync_object_replacement VALUES (?,?,?,1) ON CONFLICT(source_revision_id) DO UPDATE SET
        replacement_revision_id=excluded.replacement_revision_id,purge_ids_json=excluded.purge_ids_json''',
        (source, identifier, encode(body['replaces']['purge_ids']).decode()))


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def _owned(c, table, identifier, owner):
    row = evidence._row(c, f'SELECT * FROM {table} WHERE id=?', (identifier,))
    if row is None:
        fail('dependency_missing')
    if row['owner_id'] != owner:
        fail('owner_mismatch')
    return row


def _put(c, table, values, immutable):
    old = evidence._row(c, f'SELECT * FROM {table} WHERE id=?', (values['id'],))
    if old:
        if old['owner_id'] != values['owner_id']:
            fail('owner_mismatch')
        if any(old[key] != values[key] for key in immutable):
            fail('source_facts_changed')
        keys = [key for key in values if key != 'id']
        c.execute(f"UPDATE {table} SET {','.join(key+'=?' for key in keys)} WHERE id=?", (*[values[key] for key in keys], values['id']))
    else:
        c.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


def project(runtime, c, revision, body, local_owner, proof, fences):
    if not c.in_transaction:
        fail('transaction_required')
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, proof, known)
    _remaining_safe(runtime, body, known); _local_original(runtime, c, revision, body, proof, known)
    previous = c.execute('SELECT replacement_revision_id FROM sync_object_replacement WHERE source_revision_id=?', (body['replaces']['revision_id'],)).fetchone()
    if previous and previous[0] != revision_id(revision):
        old_revision, old_body = _load(runtime, c, previous[0])
        validate_replacement(revision, body, proof, known, original_revision=old_revision, original_body=old_body)
    mapping = c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?', (local_owner,)).fetchone()
    if (mapping is None or mapping[0] != body['owner_id'] or runtime.owner_mapping.get(local_owner) != body['owner_id']
            or c.execute('SELECT 1 FROM local_identity WHERE id=?', (local_owner,)).fetchone() is None):
        fail('owner_mismatch')
    for logical, identifier, _ in dependencies(body):
        _owned(c, logical, identifier, local_owner)
    source, kind, disposed = body['source_body'], body['source_kind'], _disposed(body)
    state = deepcopy(source['state']); owner = local_owner
    delegation = _owned(c, 'learning_delegation', state['delegation_id'], owner)
    if kind == 'learning_completion':
        if delegation['action_id'] != state['action_id']:
            fail('relationship')
    else:
        raw = evidence._row(c, 'SELECT session_id FROM learning_raw_artifact WHERE owner_id=? AND artifact_id=? AND content_version=? AND fact_event_id=?',
            (owner, state['source_artifact_id'], state['source_content_version'], state['source_fact_event_id']))
        session = _owned(c, 'learning_session', raw['session_id'], owner) if raw else None
        if session is None or session['delegation_id'] != state['delegation_id'] or delegation['outcome_id'] != state['outcome_id']:
            fail('relationship')
    parent = evidence._wire_values(state | dict(id=source['id'], owner_id=owner))
    # Current delayed history is entirely removed by the eraser. Only the safe
    # source archive retains the schedule/start facts with fingerprints nulled.
    _put(c, kind, parent, {'created_at', 'request_key', 'delegation_id'} | ({'action_id', 'verification_kind'} if kind == 'learning_completion' else
        {'outcome_id', 'source_artifact_id', 'source_content_version', 'source_fact_event_id', 'source_criterion_id', 'standard_id'}))
    if kind == 'learning_completion':
        for row in source['reviews']:
            _put(c, 'learning_completion_review', evidence._wire_values(row | dict(owner_id=owner)), {'completion_id', 'created_at', 'request_key'})
    else:
        for row in source['attempts']:
            values = {key: row[key] for key in ('id', 'follow_up_id', 'phase', 'created_at')} | dict(owner_id=owner, purged_at=None)
            submission = row['submission']
            values.update(submission if submission is not None else dict(revision=0, answers=None, user_report=None, condition=None,
                submitted_at=None, submit_key=None, submit_fingerprint=None, check_status='not_checked', result=None, checked_at=None))
            _put(c, 'learning_delayed_attempt', evidence._wire_values(values), {'follow_up_id', 'phase', 'created_at'})
        for row in source['views']:
            _put(c, 'learning_delayed_view', evidence._wire_values(row | dict(owner_id=owner)), {'follow_up_id', 'attempt_id'})
    from .purge_content import erase
    erase(c, owner, 'completion' if kind == 'learning_completion' else 'delayed', source['id'], disposed[kind, source['id']]['purged_at'])

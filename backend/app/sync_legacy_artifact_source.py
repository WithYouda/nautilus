"""Read an old private body's artifact source through its original fixed refs.

This proves a historical source; it never grants a new read permission, chooses
a current head, or changes the private JSON to add a fact pin.
"""
import hashlib

from .sync_canonical import normalize_revision, parse, revision_id
from .sync_storage import SyncStorageError


def _fail(reason):
    raise SyncStorageError('sync_legacy_artifact_source_' + reason)


def resolve(runtime, c, owner, private_table, private_row, source):
    """Return one proven, readable fact ID, or None when proof is unavailable.

    private_row is a complete local SQL row, including owner_id. source must be
    an unchanged item in graph source_refs or coach authorization.artifacts.
    Invalid ownership, row/archive bindings or hashes raise SyncStorageError;
    missing archives, ambiguous evidence and erased/hidden sources return None.
    The caller already holds the database/workspace read gate.
    """
    from .sync_domain_links import contains_artifact_fact
    from .sync_event_ext import PRIVATE_SOURCES
    from .sync_history_store import archive_lookup, base_revision
    from .sync_learning_stream import validate_payload

    keys = {
        'learning_graph_private': ('kind', 'object_id', 'revision', 'event_id'),
        'learning_coach_private': ('run_id', 'revision', 'event_id'),
    }
    if private_table not in keys:
        _fail('private_table')
    row = dict(private_row)
    if set(row) != set(PRIVATE_SOURCES[private_table]['fields']):
        _fail('private_fields')
    if owner not in runtime.owner_mapping or row['owner_id'] != owner:
        _fail('owner')
    fields = keys[private_table]
    actual = c.execute('SELECT * FROM ' + private_table + ' WHERE owner_id=?' +
        ''.join(' AND ' + key + '=?' for key in fields),
        (owner, *(row[key] for key in fields))).fetchone()
    if actual is None or dict(actual) != row:
        _fail('private_row')
    if row['purged_at'] is not None or row['content_json'] is None:
        return None
    if hashlib.sha256(row['content_json'].encode()).hexdigest() != row['content_hash']:
        _fail('private_hash')
    content = parse(row['content_json'].encode())
    references = (content.get('source_refs', []) if private_table == 'learning_graph_private' else
                  content.get('inputs', {}).get('authorization', {}).get('artifacts', []))
    if source not in references or source.get('kind', 'artifact') != 'artifact':
        _fail('source_binding')
    if (type(source.get('id')) is not str or type(source.get('version')) is not int
            or source['version'] < 1):
        _fail('source_identity')

    cache = {}

    def lookup(pin):
        if pin not in cache:
            value = archive_lookup(runtime, pin)
            revision, body = value[:2]
            revision = normalize_revision(revision)
            validate_payload(revision, body)
            if (revision['workspace_id'] != runtime.workspace or revision['kind'] != 'learning_stream'
                    or body['owner_id'] != runtime.owner_mapping[owner]):
                _fail('archive_owner_or_workspace')
            replaced = body['replaces']['revision_id'] if revision['schema_version'] == 3 else None
            alias = value[2] if len(value) > 2 else None
            if (alias is not None and alias != replaced
                    or pin not in {revision_id(revision), replaced} and alias is None):
                _fail('archive_pin')
            cache[pin] = (revision, body, *value[2:])
        return cache[pin]

    try:
        pin = base_revision(runtime, 'learning_stream', row['event_id'])
        if pin is None:
            return None
        archive = lookup(pin)
        revision, body = archive[:2]
        metadata = revision
        if revision['schema_version'] == 3:
            original = archive[3] if len(archive) > 3 else None
            if original is None:
                _fail('original_metadata_required')
            metadata = normalize_revision(original)
            replaced = body['replaces']
            if (revision_id(metadata) != replaced['revision_id']
                    or metadata['schema_version'] != replaced['schema_version']
                    or metadata['operation'] != 'put' or revision['parents'] != [revision_id(metadata)]
                    or any(metadata[key] != revision[key] for key in ('workspace_id', 'kind', 'object_id'))):
                _fail('original_metadata')
        elif revision_id(revision) != pin:
            _fail('archive_pin')
        matches = [record for record in body.get('source_body', body).get('private_content', [])
                   if record['source_table'] == private_table
                   and record['source_event_id'] == row['event_id']
                   and all(record['row'].get(key) == row[key] for key in fields)]
        if not matches:
            return None  # A verified safe view may have removed this private body.
        if len(matches) != 1 or matches[0]['row'] != {key: value for key, value in row.items() if key != 'owner_id'}:
            _fail('private_archive_binding')
        runtime.check_revision(revision, owner)
        candidates = c.execute('''SELECT raw.*,artifact.visibility FROM learning_raw_artifact raw
            JOIN learning_artifact artifact ON artifact.owner_id=raw.owner_id AND artifact.id=raw.artifact_id
            WHERE raw.owner_id=? AND raw.artifact_id=? AND raw.content_version=?''',
            (owner, source['id'], source['version'])).fetchall()
        if source.get('content_hash') is not None:
            candidates = [candidate for candidate in candidates if candidate['content_hash'] == source['content_hash']]
        if source.get('fact_event_id') is not None:
            candidates = [candidate for candidate in candidates if candidate['fact_event_id'] == source['fact_event_id']]
        proven = {}
        for ref in metadata['refs']:
            if ref['kind'] != 'learning_stream' or ref['role'] != 'content':
                continue
            target, _, *_ = lookup(ref['revision_id'])
            if (target['kind'], target['object_id']) != (ref['kind'], ref['object_id']):
                _fail('reference_binding')
            runtime.check_revision(target, owner)
            for candidate in candidates:
                fact = candidate['fact_event_id']
                if contains_artifact_fact(ref['revision_id'], source['id'], fact, lookup):
                    proven[fact] = candidate
        if len(proven) != 1:
            return None
        fact, candidate = next(iter(proven.items()))
        if candidate['visibility'] != 'visible' or candidate['purged_at'] is not None or candidate['content'] is None:
            return None
        if hashlib.sha256(candidate['content'].encode()).hexdigest() != candidate['content_hash']:
            _fail('source_hash')
        # The raw row's numeric version and hash must describe this exact event,
        # in addition to its membership of a pinned causal path.
        events = [entry.get('event', entry) for value in cache.values()
                  for entry in value[1].get('source_body', value[1]).get('events', [])]
        events = [event for event in events if event['event_id'] == fact]
        if not events:
            _fail('source_event')
        payloads = [parse(event['payload_json'].encode()) for event in events]
        if any(payload.get('content_version', 1) != source['version']
               or payload.get('content_hash') != candidate['content_hash'] for payload in payloads):
            _fail('source_event')
        return fact
    except SyncStorageError as error:
        if str(error) in {'sync_history_pinned_dependency_unavailable', 'sync_history_unavailable',
                         'sync_content_purged', 'sync_purge_content_purged'}:
            return None
        raise

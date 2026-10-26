"""Exact legacy setup plan-wording masks and archive-backed local rechaining."""
from copy import deepcopy

from .core.events import canonical, event_digest, upsert_stream_head
from .core.plan_organization import CLEARED_TITLE
from .sync_canonical import normalize_revision, parse, revision_id
from .sync_storage import SyncStorageError


TYPES = {'setup.confirmed', 'plan.step_added'}
FIELDS = ['plan.title', 'plan.description']
DISPOSITION_FIELDS = {'source_event_id', 'purge_id', 'purged_at', 'lineage_path', 'fields'}


def fail(reason):
    raise SyncStorageError('sync_inline_history_' + reason)


def _entries(body):
    if type(body) is not dict or type(body.get('events')) is not list:
        fail('fields')
    for entry in body['events']:
        if type(entry) is not dict:
            fail('fields')
        event = entry.get('event', entry)
        if type(event) is not dict:
            fail('fields')
        if event.get('event_type') in TYPES:
            payload = parse(event['payload_json'].encode())
            if type(payload) is not dict or type(payload.get('plan')) is not dict:
                fail('fields')
            from .sync_event_ext import _id
            _id(payload['plan'].get('id'))
            yield entry, event, payload


def affected_inline_roots(fence, body):
    """Discover exact old inline plan IDs, even without original lineage."""
    plans = {root['object_id'] for root in fence['target_roots'] if root['kind'] == 'plan_content'}
    found = {payload['plan']['id'] for _, _, payload in _entries(body)} & plans
    return [dict(kind='plan_content', object_id=identifier) for identifier in sorted(found)]


def mask_event(event):
    value = deepcopy(event)
    if value.get('event_type') not in TYPES:
        fail('event_type')
    payload = parse(value['payload_json'].encode())
    payload['plan'] = payload['plan'] | dict(title=CLEARED_TITLE, description='')
    value['payload_json'] = canonical(payload)
    return value


def mask_envelope(envelope):
    from .sync_learning_stream import portable_event_digest
    value = deepcopy(envelope)
    value['event'] = mask_event(value['event'])
    value['portable_event_digest'] = portable_event_digest(value)
    return value


def _dispositions(body, fences=None):
    from .sync_event_ext import _id, _instant
    result = {}
    values = body.get('inline_dispositions', [])
    if type(values) is not list:
        fail('fields')
    events = {event['event_id']: (event, payload) for _, event, payload in _entries(body)}
    for item in values:
        if type(item) is not dict or set(item) != DISPOSITION_FIELDS or item['fields'] != FIELDS:
            fail('mask')
        _id(item['source_event_id']); _id(item['purge_id']); _instant(item['purged_at'])
        identifier = item['source_event_id']
        if identifier in result or identifier not in events:
            fail('event_scope')
        event, payload = events[identifier]
        plan = payload['plan']
        path = [dict(kind='plan_content', object_id=plan['id']), dict(kind='learning_event', object_id=identifier)]
        if item['lineage_path'] != path:
            fail('plan_scope')
        if plan['title'] != CLEARED_TITLE or plan['description'] != '':
            fail('mask')
        if item['purge_id'] not in body.get('baseline_fences', body.get('replaces', {}).get('purge_ids', [])):
            fail('fence_required')
        if fences is not None:
            fence = fences.get(item['purge_id'])
            if fence is None or path[0] not in fence['target_roots'] or item['purged_at'] != fence['created_at']:
                fail('fence_required')
        result[identifier] = item
    return result


def validate_inline(body, fences=None):
    disposed = _dispositions(body, fences)
    if fences is not None:
        for fence in fences.values():
            affected = {root['object_id'] for root in affected_inline_roots(fence, body)}
            for _, event, payload in _entries(body):
                if payload['plan']['id'] in affected and event['event_id'] not in disposed:
                    fail('residual_inline_body_fenced')
    return disposed


def prepare_inline(body, fences):
    """Return masked envelopes, cumulative dispositions and applicable fences."""
    prior = _dispositions(body) if body.get('inline_dispositions') else {}
    candidates = {identifier: [deepcopy(item)] for identifier, item in prior.items()}
    applicable = set(body.get('baseline_fences', body.get('replaces', {}).get('purge_ids', [])))
    for _, event, payload in _entries(body):
        identifier, plan_id = event['event_id'], payload['plan']['id']
        for purge_id, fence in fences.items():
            root = dict(kind='plan_content', object_id=plan_id)
            if root in fence['target_roots']:
                applicable.add(purge_id)
                candidates.setdefault(identifier, []).append(dict(source_event_id=identifier, purge_id=purge_id,
                    purged_at=fence['created_at'], lineage_path=[root, dict(kind='learning_event', object_id=identifier)], fields=list(FIELDS)))
    from .sync_canonical import encode
    dispositions = [min(items, key=encode) for _, items in sorted(candidates.items())]
    ids = {item['source_event_id'] for item in dispositions}
    events = [mask_envelope(entry) if entry['event']['event_id'] in ids else deepcopy(entry) for entry in body['events']]
    return events, dispositions, applicable


def expected_events(original, dispositions):
    ids = {item['source_event_id'] for item in dispositions}
    return [mask_envelope(entry) if entry['event']['event_id'] in ids else deepcopy(entry) for entry in original['events']]


def assert_event_transition(previous, current, event_id):
    old = next((entry for entry in previous['events'] if entry['event']['event_id'] == event_id), None)
    new = next((entry for entry in current['events'] if entry['event']['event_id'] == event_id), None)
    if old is None or new is None:
        fail('event_collision')
    old_masks = {item['source_event_id'] for item in previous.get('inline_dispositions', [])}
    new_masks = {item['source_event_id'] for item in current.get('inline_dispositions', [])}
    if event_id in old_masks and event_id not in new_masks:
        fail('nonmonotonic_replacement')
    expected = mask_envelope(old) if event_id in new_masks else old
    if new != expected:
        fail('event_collision')


def finish_inline(c, body, owner):
    disposed = _dispositions(body)
    plans = {parse(entry['event']['payload_json'].encode())['plan']['id'] for entry in body['events']
        if entry['event']['event_id'] in disposed}
    for plan_id in plans:
        c.execute("UPDATE learning_plan SET title=?,description='' WHERE owner_id=? AND id=?", (CLEARED_TITLE, owner, plan_id))


def _has(c, table):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _source_archive(runtime, c, local):
    """Resolve only this connection's pinned event archives, never a live head."""
    from .sync_history_redaction import archived_event
    from .sync_learning_stream import validate_payload
    origin = c.execute('SELECT * FROM sync_event_origin WHERE event_id=?', (local['event_id'],)).fetchone() if _has(c, 'sync_event_origin') else None
    if origin is not None and (origin['local_event_hash'] != local['event_hash']):
        fail('origin_integrity')
    candidates = []
    pinned_revision = None
    if origin is not None:
        candidates.append(origin['revision_id'])
        pinned_revision = origin['revision_id']
    if _has(c, 'sync_history_event_archive'):
        row = c.execute("SELECT revision_id FROM sync_history_event_archive WHERE history_kind='learning_stream' AND event_id=?", (local['event_id'],)).fetchone()
        if row:
            candidates.append(row[0])
            if pinned_revision is None:
                pinned_revision = row[0]
    if _has(c, 'sync_history_event'):
        row = c.execute('SELECT replacement_revision_id FROM sync_history_event WHERE event_id=?', (local['event_id'],)).fetchone()
        if row:
            candidates.append(row[0])
    if runtime is None or not _has(c, 'sync_revision'):
        fail('archive_required')
    cipher = runtime.stores['learning'].cipher
    for identifier in dict.fromkeys(candidates):
        row = c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,)).fetchone()
        if row is None:
            continue
        revision = normalize_revision(parse(cipher.open(row[0])))
        if revision_id(revision) != identifier or revision['kind'] != 'learning_stream' or revision['workspace_id'] != runtime.workspace:
            fail('archive_integrity')
        row = c.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?', (revision['payload']['sha256'],)).fetchone()
        if row is None:
            continue
        body = parse(cipher.open(row[0])); validate_payload(revision, body)
        if runtime.owner_mapping.get(local['owner_id']) != body['owner_id']:
            fail('owner_mismatch')
        if revision['schema_version'] == 3:
            verified = archived_event(runtime, c, local['event_id'])
            if verified is None:
                continue
            envelope = verified[0]
        elif revision['schema_version'] == 1:
            from .sync_history_redaction import _from_v1
            body = _from_v1(revision, body)
            envelope = next((item for item in body['events'] if item['event']['event_id'] == local['event_id']), None)
        else:
            envelope = next((item for item in body['events'] if item['event']['event_id'] == local['event_id']), None)
        if envelope is None:
            continue
        source = envelope['event']
        if origin is not None:
            if origin['source_event_hash'] != envelope['source_event_hash']:
                fail('source_hash')
        elif local['event_hash'] != envelope['source_event_hash']:
            fail('source_hash')
        comparable = {key: local[key] for key in source if key not in {'owner_id', 'actor_id', 'previous_hash'}}
        expected = {key: value for key, value in source.items() if key not in {'owner_id', 'actor_id', 'previous_hash'}}
        if comparable != expected:
            # A repeat may already have the exact declared mask locally while
            # its preserved origin still points to the original archive.
            same_source_mask = source['event_type'] in TYPES and comparable == {key: value for key, value in mask_event(source).items() if key not in {'owner_id', 'actor_id', 'previous_hash'}}
            same_local_mask = local['event_type'] in TYPES and {key: mask_event(local)[key] for key in expected} == expected
            if not (same_source_mask or same_local_mask):
                fail('source_facts_changed')
        return envelope, pinned_revision or body.get('replaces', {}).get('revision_id', identifier)
    fail('archive_required')


def erase_inline_plan(runtime, c, owner, plan_id, now, *, event_ids=None):
    """Rewrite the two legacy plan fields, proving every rehashed local row.

    The caller owns erasure receipts, backup handling and the transaction. This
    changes neither source hashes nor the original archive revision pointers.
    Source/backup erasure uses event_ids=None. A receiver restricts this set to
    the currently verified group's inline events; any rehashed successor in
    the same aggregate still requires its own pinned archive proof.
    """
    if not c.in_transaction:
        fail('transaction_required')
    from .sync_event_ext import _id, _instant
    _id(owner); _id(plan_id); _instant(now)
    if event_ids is not None:
        if type(event_ids) not in {list, tuple, set, frozenset}:
            fail('fields')
        for identifier in event_ids:
            _id(identifier)
        event_ids = set(event_ids)
    matches = [dict(row) for row in c.execute("""SELECT * FROM learning_event WHERE owner_id=?
        AND event_type IN ('setup.confirmed','plan.step_added') AND json_extract(payload_json,'$.plan.id')=? ORDER BY position""", (owner, plan_id))]
    if event_ids is not None:
        matches = [row for row in matches if row['event_id'] in event_ids]
    if not matches:
        return []
    chains = sorted({(row['aggregate_type'], row['aggregate_id']) for row in matches})
    updates = []
    for kind, identifier in chains:
        rows = [dict(row) for row in c.execute('SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? ORDER BY aggregate_version', (owner, kind, identifier))]
        previous, count, new_previous = None, 0, None
        chain_updates = []
        for row in rows:
            if row['previous_hash'] != previous or row['aggregate_version'] != count + 1 or event_digest(row) != row['event_hash']:
                fail('local_chain')
            previous, count = row['event_hash'], row['aggregate_version']
            local = mask_event(row) if (row['event_type'] in TYPES and parse(row['payload_json'].encode())['plan']['id'] == plan_id
                and (event_ids is None or row['event_id'] in event_ids)) else deepcopy(row)
            local['previous_hash'] = new_previous
            local['event_hash'] = event_digest(local)
            new_previous = local['event_hash']
            if local != row:
                envelope, source_revision = _source_archive(runtime, c, row)
                chain_updates.append((local, envelope['source_event_hash'], source_revision))
        head = c.execute('SELECT event_count,last_hash FROM learning_stream_head WHERE owner_id=? AND aggregate_type=? AND aggregate_id=?', (owner, kind, identifier)).fetchone()
        if head is None or tuple(head) != (count, previous):
            fail('local_chain')
        updates.extend(chain_updates)
    # Prove every changed row before removing the append-only trigger or
    # touching any payload, so a failed precondition leaves the chain intact.
    trigger = c.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='learning_event_no_update'").fetchone()
    if updates and trigger:
        c.execute('DROP TRIGGER learning_event_no_update')
    try:
        for local, source_hash, original_revision in updates:
            c.execute('UPDATE learning_event SET payload_json=?,previous_hash=?,event_hash=? WHERE event_id=?',
                (local['payload_json'], local['previous_hash'], local['event_hash'], local['event_id']))
            c.execute('''INSERT INTO sync_event_origin VALUES (?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
                local_event_hash=excluded.local_event_hash''', (local['event_id'], original_revision, source_hash, local['event_hash']))
        for kind, identifier in chains if updates else ():
            last = dict(c.execute('SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? ORDER BY aggregate_version DESC LIMIT 1', (owner, kind, identifier)).fetchone())
            upsert_stream_head(c, last)
    finally:
        if updates and trigger:
            c.execute(trigger[0])
    return [local['event_id'] for local, _, _ in updates]

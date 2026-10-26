"""Portable closed stopwatch intervals, with execution owned by one device.

An active period can publish its closed prefix. The open interval stays local;
remote rows retain their actual status without becoming this device's timer.
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from .sync_canonical import encode, normalize_revision, parse
from .sync_storage import SyncStorageError


KIND = 'study_clock_period'
PARTITION = 'learning'
SCHEMA_VERSION = 2
_PERIOD_FIELDS = {'id', 'owner_id', 'status', 'started_at', 'finished_at'}
_INTERVAL_FIELDS = {'id', 'period_id', 'started_at', 'ended_at'}


def _fail(category='invalid_payload'):
    raise SyncStorageError('sync_clock_' + category)


def _identifier(value):
    if type(value) is not str or not value:_fail()


def _instant(value):
    if type(value) is not str:_fail('invalid_time')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.tzinfo is None or result.utcoffset() is None:_fail('invalid_time')
        return result
    except (ValueError, OverflowError):
        _fail('invalid_time')


def _fields(value, expected):
    if type(value) is not dict or set(value) != expected:_fail('payload_fields')


def _validate_body(body, schema):
    _fields(body, _PERIOD_FIELDS | {'intervals'} | ({'origin_device_id'} if schema == 2 else set()))
    _identifier(body['owner_id']); _identifier(body['id'])
    if schema == 2:_identifier(body['origin_device_id'])
    if type(body['status']) is not str or body['status'] not in ({'running', 'paused', 'finished'} if schema == 2 else {'finished'}):
        _fail('unsupported')
    start = _instant(body['started_at'])
    finish = _instant(body['finished_at']) if body['status'] == 'finished' else None
    if body['status'] != 'finished' and body['finished_at'] is not None or finish is not None and finish < start:
        _fail('time_relationship')
    intervals = body['intervals']
    if type(intervals) is not list or not intervals:_fail('interval_relationship')
    seen, bounds = set(), []
    for interval in intervals:
        _fields(interval, _INTERVAL_FIELDS)
        _identifier(interval['id']); _identifier(interval['period_id'])
        if interval['id'] in seen or interval['period_id'] != body['id']:_fail('interval_relationship')
        seen.add(interval['id'])
        low, high = _instant(interval['started_at']), _instant(interval['ended_at'])
        if low < start or high < low or finish is not None and high > finish or interval['ended_at'] < interval['started_at']:
            _fail('time_relationship')
        bounds.append((low, high))
    bounds.sort()
    if bounds[0][0] != start or any(a[1] > b[0] for a, b in zip(bounds, bounds[1:])):
        _fail('time_relationship')


def validate_payload(revision, body):
    try:normalized = normalize_revision(revision)
    except (ValueError, TypeError):_fail('invalid_revision')
    schema = normalized['schema_version']
    if normalized['kind'] != KIND or schema not in {1, 2} or normalized['operation'] != 'put':_fail('unsupported')
    if normalized['refs'] or normalized['lineage']:_fail('unexpected_dependencies')
    _validate_body(body, schema)
    if body['id'] != normalized['object_id']:_fail('object_identity')
    if schema == 2 and body['origin_device_id'] != normalized['origin_device_id']:_fail('origin_mismatch')
    raw = encode(body)
    if normalized['payload'] != dict(codec='json', byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest()):
        _fail('payload_digest')


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def _row(connection, sql, params):
    cursor = connection.execute(sql, params); row = cursor.fetchone()
    return None if row is None else dict(zip((field[0] for field in cursor.description), row))


def _intervals(connection, period_id):
    cursor = connection.execute('SELECT * FROM study_clock_interval WHERE period_id=? ORDER BY started_at,id', (period_id,))
    names = [field[0] for field in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _facts(body, origin):
    return {key: value for key, value in body.items() if key not in {'owner_id', 'intervals'}} | dict(
        origin_device_id=origin, intervals=sorted(body['intervals'], key=lambda item: item['id']))


def _append(previous, current):
    if any(previous[key] != current[key] for key in ('id', 'started_at')):_fail('immutable_content')
    if previous['origin_device_id'] != current['origin_device_id']:_fail('origin_mismatch')
    if previous['status'] == 'finished':
        if previous != current:_fail('immutable_content')
        return
    saved = {item['id']: item for item in previous['intervals']}
    incoming = {item['id']: item for item in current['intervals']}
    if any(incoming.get(identifier) != item for identifier, item in saved.items()):_fail('immutable_content')
    last = max(_instant(item['ended_at']) for item in saved.values())
    if any(_instant(item['started_at']) < last for identifier, item in incoming.items() if identifier not in saved):
        _fail('immutable_content')


def _check_history(runtime, connection, period_id, body):
    store = runtime.stores[PARTITION]
    for head in store.heads(KIND, period_id):
        row = connection.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (head,)).fetchone()
        if row is None:_fail('history_unavailable')
        revision = parse(store.cipher.open(row[0]))
        row = connection.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?', (revision['payload']['sha256'],)).fetchone()
        if row is None:_fail('history_unavailable')
        previous = parse(store.cipher.open(row[0])); validate_payload(revision, previous)
        _append(_facts(previous, previous.get('origin_device_id', revision['origin_device_id'])), body)


def capture(runtime, connection, group, period_id):
    row = _row(connection, 'SELECT * FROM study_clock_period WHERE id=?', (period_id,))
    if row is None:_fail('history_deleted')
    _fields(row, _PERIOD_FIELDS | {'execution_device_id'})
    if row['execution_device_id']:
        return None  # Forward the original revision, never re-author remote time.
    intervals = _intervals(connection, period_id)
    for interval in intervals:_fields(interval, _INTERVAL_FIELDS)
    open_intervals = [item for item in intervals if item['ended_at'] is None]
    if row['status'] == 'finished' and open_intervals:_fail('finished_interval_incomplete')
    if row['status'] == 'paused' and open_intervals:_fail('paused_interval_open')
    closed = [item for item in intervals if item['ended_at'] is not None]
    body = {key: value for key, value in row.items() if key not in {'owner_id', 'execution_device_id'}}
    source_device=runtime.source_device(row['owner_id']) if hasattr(runtime,'source_device') else runtime.device
    body.update(origin_device_id=source_device, intervals=closed)
    if not closed:
        if row['status'] != 'running' or not open_intervals:_fail('interval_relationship')
        if runtime.stores[PARTITION].heads(KIND, period_id):_fail('immutable_content')
        return None
    _validate_body(body | dict(owner_id=runtime.owner_mapping[row['owner_id']]), 2)
    _check_history(runtime, connection, period_id, _facts(body, source_device))
    return runtime._record(PARTITION, connection, group, row['owner_id'], KIND, period_id, body,
        at=row['finished_at'], schema_version=SCHEMA_VERSION)


def _local_replay(existing, saved_intervals, incoming):
    """A return trip can verify old closed facts but cannot control this timer."""
    if existing['id'] != incoming['id'] or existing['started_at'] != incoming['started_at']:_fail('immutable_content')
    closed = {item['id']: item for item in saved_intervals if item['ended_at'] is not None}
    if any(closed.get(item['id']) != item for item in incoming['intervals']):_fail('local_execution_unavailable')
    if incoming['status'] == 'finished' and (existing['status'] != 'finished' or existing['finished_at'] != incoming['finished_at']
            or sorted(closed.values(), key=lambda item: item['id']) != incoming['intervals']):
        _fail('local_execution_unavailable')


def project(connection, revision, body, local_owner, read_blob):
    validate_payload(revision, body); _identifier(local_owner)
    if not connection.in_transaction:_fail('transaction_required')
    if connection.execute('SELECT 1 FROM local_identity WHERE id=?', (local_owner,)).fetchone() is None:_fail('local_owner_missing')
    mapping = connection.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?', (local_owner,)).fetchone()
    if mapping is None or mapping[0] != body['owner_id']:_fail('owner_mismatch')
    identity = connection.execute("SELECT device_id FROM sync_identity WHERE partition='learning'").fetchone()
    if identity is None:_fail('local_owner_missing')
    origin = body.get('origin_device_id', revision['origin_device_id'])
    expected = {key: value for key, value in body.items() if key not in {'intervals', 'origin_device_id'}}
    expected.update(owner_id=local_owner, execution_device_id=origin)
    current = _facts(body, origin)
    existing = _row(connection, 'SELECT * FROM study_clock_period WHERE id=?', (body['id'],))
    saved_intervals = _intervals(connection, body['id']) if existing else []
    if existing and existing['owner_id'] != local_owner:_fail('owner_mismatch')
    if origin == identity[0]:
        if existing is None or existing['execution_device_id']:_fail('local_execution_unavailable')
        _local_replay(existing, saved_intervals, current)
        return
    if existing:
        if existing['execution_device_id'] != origin:_fail('origin_mismatch')
        previous = _facts({key: value for key, value in existing.items() if key != 'execution_device_id'} |
            dict(intervals=saved_intervals), origin)
        _append(previous, current)
        if existing == expected and previous['intervals'] == current['intervals']:return
    for interval in body['intervals']:
        prior = _row(connection, '''SELECT p.owner_id,i.period_id,i.started_at,i.ended_at FROM study_clock_interval i
            JOIN study_clock_period p ON p.id=i.period_id WHERE i.id=?''', (interval['id'],))
        if prior is not None and (prior['owner_id'] != local_owner or
                {key: prior[key] for key in ('period_id', 'started_at', 'ended_at')} != {key: interval[key] for key in ('period_id', 'started_at', 'ended_at')}):
            _fail('owner_mismatch' if prior['owner_id'] != local_owner else 'immutable_content')
    if existing is None:
        if body['status'] != 'finished' and connection.execute("SELECT 1 FROM study_clock_period WHERE owner_id=? AND execution_device_id=? AND status!='finished'", (local_owner, origin)).fetchone():
            _fail('active_period_conflict')
        connection.execute('''INSERT INTO study_clock_period (id,owner_id,status,started_at,finished_at,execution_device_id)
            VALUES (?,?,?,?,?,?)''', tuple(expected[key] for key in ('id', 'owner_id', 'status', 'started_at', 'finished_at', 'execution_device_id')))
    else:
        connection.execute('UPDATE study_clock_period SET status=?,finished_at=? WHERE id=?', (body['status'], body['finished_at'], body['id']))
    connection.executemany('''INSERT OR IGNORE INTO study_clock_interval (id,period_id,started_at,ended_at)
        VALUES (?,?,?,?)''', [(item['id'], item['period_id'], item['started_at'], item['ended_at']) for item in body['intervals']])

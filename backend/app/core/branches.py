"""Exact immutable originals and the explicitly selected Core event path."""
from ..learning_domain import DomainError

PRIVATE_TABLES = frozenset({'learning_plan_private', 'learning_path_private', 'learning_graph_private',
                            'learning_commitment_private', 'learning_coach_private'})


def select_event(c, event):
    key = tuple(event[name] for name in ('owner_id', 'aggregate_type', 'aggregate_id', 'aggregate_version'))
    old = c.execute('''SELECT event_id FROM learning_event_selection
        WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? AND aggregate_version=?''', key).fetchone()
    if old is not None:
        if old[0] != event['event_id']:
            raise DomainError('event_branch_not_selected', 409)
        return
    c.execute('INSERT INTO learning_event_selection VALUES (?,?,?,?,?)', (*key, event['event_id']))


def private_row(c, table, owner, fields, *, event_id=None, latest=False):
    if table not in PRIVATE_TABLES or set(fields) - {'kind', 'object_id', 'run_id', 'revision'}:
        raise DomainError('event_scope_invalid')
    params = [owner, *fields.values()]
    sql = 'SELECT p.* FROM ' + table + ' p WHERE p.owner_id=?'
    sql += ''.join(' AND p.' + key + '=?' for key in fields)
    base_sql=sql
    if event_id is None:
        sql += ' AND EXISTS (SELECT 1 FROM learning_event_selection s WHERE s.owner_id=p.owner_id AND s.event_id=p.event_id)'
    else:
        sql += ' AND p.event_id=?'; params.append(event_id)
    rows = c.execute(sql + ' ORDER BY p.revision DESC LIMIT 2', params).fetchall()
    if not rows and event_id is None:
        # A retained historical object may be absent from the current path.
        # Its explicit identity/version is readable only if unambiguous.
        rows=c.execute(base_sql+' ORDER BY p.revision DESC LIMIT 2',params).fetchall()
        if len(rows)>1:raise DomainError('artifact_version_ambiguous',409)
    if len(rows) > 1 and (not latest or rows[0]['revision'] == rows[1]['revision']):
        raise DomainError('artifact_version_ambiguous', 409)
    return rows[0] if rows else None


def artifact_session(c, event, artifact_id):
    """Follow this fact's real ancestry; numeric versions never pick a fork."""
    import json
    current=c.execute('SELECT * FROM learning_event WHERE owner_id=? AND event_id=?',
        (event['owner_id'],event['event_id'])).fetchone()
    seen=set()
    while current is not None:
        if current['event_id'] in seen:raise DomainError('event_chain_invalid')
        seen.add(current['event_id'])
        payload=json.loads(current['payload_json'])
        if current['event_type'] in {'artifact.created','verification.artifact_recorded'} and payload.get('id')==artifact_id:
            return payload['session_id']
        if current['previous_hash'] is None:break
        current=c.execute('SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? AND event_hash=?',
            (current['owner_id'],current['aggregate_type'],current['aggregate_id'],current['previous_hash'])).fetchone()
    raise DomainError('event_scope_invalid')


def ancestor_private(c,table,owner,fields,event_id):
    """Find the most recent original on this exact historical event path."""
    if table not in PRIVATE_TABLES:raise DomainError('event_scope_invalid')
    current=c.execute('SELECT * FROM learning_event WHERE owner_id=? AND event_id=?',(owner,event_id)).fetchone()
    seen=set()
    while current is not None:
        if current['event_id'] in seen:raise DomainError('event_chain_invalid')
        seen.add(current['event_id'])
        row=private_row(c,table,owner,fields,event_id=current['event_id'])
        if row is not None:return row
        if current['previous_hash'] is None:return None
        current=c.execute('SELECT * FROM learning_event WHERE owner_id=? AND aggregate_type=? AND aggregate_id=? AND event_hash=?',
            (owner,current['aggregate_type'],current['aggregate_id'],current['previous_hash'])).fetchone()
    return None

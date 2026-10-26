"""Historical identities remain readable when the current Core path changes.

These are retained facts/records, not current organization, route, commitment
or execution pointers. Existing selected rows always win over a retained row.
"""
TABLES = ('learning_delegation', 'learning_contract_version', 'learning_session', 'learning_artifact',
          'learning_path_draft', 'learning_path_version', 'learning_path_decision',
          'learning_outcome_relation_history', 'learning_session_feedback_history')


def retained_records(c, owner):
    return {table: [dict(row) for row in c.execute('SELECT * FROM ' + table + ' WHERE owner_id=?', (owner,))]
            for table in TABLES}


def restore_records(c, records):
    for table in TABLES:
        for row in records[table]:
            fields=','.join('"'+name+'"' for name in row)
            c.execute('INSERT OR IGNORE INTO ' + table + ' (' + fields + ') VALUES (' + ','.join('?' for _ in row) + ')',tuple(row.values()))


def advance_historical_records(c, records, events, owner):
    """Advance known off-path records only from their own causal history.

    A received branch cannot change a record belonging to the selected path.
    Nor can a sibling correction replace an already retained artifact version.
    Session endings here have passed the ordinary execution-device validation
    during branch replay; this imports that real ending, without issuing one.
    """
    import json
    selected = {row[0] for row in c.execute(
        'SELECT event_id FROM learning_event_selection WHERE owner_id=?', (owner,))}
    candidate = {event['event_id'] for event in events}
    off_path = {'learning_session': set(), 'learning_artifact': set()}
    for event in events:
        table = {'session.started': 'learning_session', 'artifact.created': 'learning_artifact',
                 'verification.artifact_recorded': 'learning_artifact'}.get(event['event_type'])
        if table and event['event_id'] not in selected:
            off_path[table].add(json.loads(event['payload_json'])['id'])
    for table, identifiers in off_path.items():
        for row in records[table]:
            if row['id'] not in identifiers:
                continue
            old = c.execute('SELECT * FROM ' + table + ' WHERE owner_id=? AND id=?',
                            (owner, row['id'])).fetchone()
            if old is None:
                continue
            if table == 'learning_session':
                if old['status'] != 'running' or row['status'] == 'running':
                    continue
                fields = ('status', 'ended_at', 'version')
                if any(old[key] != row[key] for key in row if key not in fields):
                    continue
            else:
                if old['fact_event_id'] not in candidate:
                    continue
                fields = tuple(key for key in row if key not in {'id', 'owner_id'})
            c.execute('UPDATE ' + table + ' SET ' + ','.join('"' + key + '"=?' for key in fields)
                      + ' WHERE owner_id=? AND id=?', (*[row[key] for key in fields], owner, row['id']))
    _advance_path_drafts(c, records, events, owner, selected, candidate)


def _advance_path_drafts(c, records, events, owner, selected, candidate):
    """Retain a draft's real progress only along its own immutable ancestry."""
    import json
    from .branches import ancestor_private

    protected = {row[0] for row in c.execute('''SELECT DISTINCT private.object_id
        FROM learning_path_private AS private JOIN learning_event_selection AS selection
          ON selection.owner_id=private.owner_id AND selection.event_id=private.event_id
        WHERE private.owner_id=?''', (owner,))}
    saved = {}
    confirmed = {}
    for event in events:
        if event['event_type'] == 'path.draft_saved' and event['event_id'] not in selected:
            saved[json.loads(event['payload_json'])['id']] = event
        elif event['event_type'] == 'path.decision_confirmed':
            payload = json.loads(event['payload_json'])
            confirmed[(payload['draft_id'], payload['private_revision'])] = event

    for row in records['learning_path_draft']:
        event = saved.get(row['id'])
        if event is None or row['id'] in protected or row['revision'] != event['aggregate_version']:
            continue
        old = c.execute('SELECT * FROM learning_path_draft WHERE owner_id=? AND id=?',
                        (owner, row['id'])).fetchone()
        if (old is None or old['status'] != 'draft' or old['plan_id'] != row['plan_id']
                or old['created_at'] != row['created_at']):
            continue
        origins = c.execute('''SELECT event_id FROM learning_path_private
            WHERE owner_id=? AND object_id=? AND revision=? LIMIT 2''',
            (owner, row['id'], old['revision'])).fetchall()
        if len(origins) != 1 or origins[0]['event_id'] not in candidate:
            continue
        original = ancestor_private(c, 'learning_path_private', owner,
                                    dict(object_id=row['id'], revision=old['revision']), event['event_id'])
        if original is None or original['event_id'] != origins[0]['event_id']:
            continue
        if row['status'] == 'confirmed':
            decision = confirmed.get((row['id'], row['revision']))
            if decision is None:
                continue
            original = ancestor_private(c, 'learning_path_private', owner,
                                        dict(object_id=row['id'], revision=row['revision']), decision['event_id'])
            if original is None or original['event_id'] != event['event_id']:
                continue
        fields = tuple(key for key in row if key not in {'id', 'owner_id', 'plan_id', 'created_at'})
        c.execute('UPDATE learning_path_draft SET ' + ','.join('"' + key + '"=?' for key in fields)
                  + ' WHERE owner_id=? AND id=?', (*[row[key] for key in fields], owner, row['id']))

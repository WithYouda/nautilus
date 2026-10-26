"""Host storage for verified replacements of cleared history group members."""
from .sync_canonical import encode,parse,revision_id
from .sync_storage import SyncStorageError
from types import SimpleNamespace


def module(kind, body=None):
    if body is not None and body.get('native_history') is True:
        from . import sync_native_redaction
        return sync_native_redaction
    if kind=='learning_stream':
        from . import sync_history_redaction
        return sync_history_redaction
    if kind=='learning_evidence_stream':
        from . import sync_evidence_redaction
        return sync_evidence_redaction
    if kind in {'verification','verification_submission_source','question_discussion','targeted_practice'}:
        from . import sync_assessment_redaction
        return sync_assessment_redaction
    if kind in {'conversation','ordinary_answer','conversation_title_run'}:
        from . import sync_conversation_redaction
        return sync_conversation_redaction
    if kind=='reading_state':
        from . import sync_reading_redaction
        return sync_reading_redaction
    if kind in {'learning_completion','learning_delayed_follow_up'}:
        from . import sync_outcome_redaction
        return sync_outcome_redaction
    raise SyncStorageError('sync_history_kind')


class ArchiveView:
    """Keep historical refs pinned while an online or backup body is cleared."""
    def __init__(self,runtime,c,revision,owner):
        self.runtime,self.connection,self.revision,self.owner=runtime,c,revision,owner
        from .sync_receive import partition_for
        self.partition=partition_for(revision['kind'])
        archive=SimpleNamespace(connection=c,fetchone=lambda sql,args=():c.execute(sql,args).fetchone(),
                                fetchall=lambda sql,args=():c.execute(sql,args).fetchall())
        self.databases={**runtime.databases,self.partition:archive}
        self.stores={**runtime.stores,self.partition:SimpleNamespace(db=archive,cipher=runtime.stores[self.partition].cipher)}
    def __getattr__(self,name):return getattr(self.runtime,name)
    def read_archive(self,identifier):
        cipher=self.stores[self.partition].cipher
        row=self.connection.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(identifier,)).fetchone()
        if row:
            revision=parse(cipher.open(row[0]))
            payload=self.connection.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?',(revision['payload']['sha256'],)).fetchone()
            if payload:return parse(cipher.open(payload[0]))
        # Cross-partition dependencies remain pinned by their immutable ID;
        # this does not select a present-day head from outside the snapshot.
        return self.runtime.read_archive(identifier)
    def logical_reference(self,kind,identifier,role,owner,*,skip=None,fact_event_id=None):
        from .sync_domain_links import target
        if owner!=self.owner:raise SyncStorageError('sync_history_owner')
        if kind=='material_root':return None,[dict(kind=kind,object_id=identifier)]
        lookup='conversation_identity' if kind=='conversation' and role=='organization' else kind
        if kind in {'verification','learning_verification'} and role=='organization':lookup='verification_identity'
        partition,aggregate,object_id=target(self,lookup,identifier,owner)
        if skip==(aggregate,object_id):return None,[]
        matches=[ref for ref in self.revision['refs'] if (ref['kind'],ref['object_id'],ref['role'])==(aggregate,object_id,role)]
        if role=='organization' and (not matches or kind=='learning_artifact'):
            matches += [{**ref,'role':'organization'} for ref in self.revision['refs']
                        if (ref['kind'],ref['object_id'],ref['role'])==(aggregate,object_id,'content')]
        # Older pinned conversation organization refs may precede the explicit
        # identity anchor. Preserve their original revision, never choose a new
        # live head from outside the snapshot being scrubbed.
        if not matches and lookup=='conversation_identity':
            matches=[ref for ref in self.revision['refs'] if (ref['kind'],ref['object_id'],ref['role'])==('conversation',object_id,role)]
        if not matches and lookup=='verification_identity':
            matches=[ref for ref in self.revision['refs'] if (ref['kind'],ref['object_id'])==('verification',object_id)]
            matches=[ref|dict(role='organization') for ref in matches]
        if kind=='learning_artifact':
            from .sync_domain_links import contains_artifact_fact, represented
            if fact_event_id is not None:
                matches=[ref for ref in matches if contains_artifact_fact(ref['revision_id'],identifier,fact_event_id,
                    lambda rid:archive_lookup(self,rid))]
                # Several immutable pins can contain the same exact fact.
                # Any of those proves it; no current head is consulted.
                matches=sorted(matches,key=lambda ref:ref['revision_id'])[:1]
            else:
                matches=[ref for ref in matches if (kind,identifier) in represented(self,ref['revision_id'])]
        if len(matches)!=1:raise SyncStorageError('sync_history_pinned_dependency_unavailable')
        ref=matches[0]
        if role=='organization':return ref,[]
        row=self.connection.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(ref['revision_id'],)).fetchone()
        if row:
            revision=parse(self.runtime.stores['learning'].cipher.open(row[0]))
        else:
            store=self.runtime.stores[partition]
            row=store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(resolved_id(self.runtime,ref['revision_id']),))
            if row is None:raise SyncStorageError('sync_history_pinned_dependency_unavailable')
            revision=parse(store.cipher.open(row[0]))
        return ref,reference_lineage(self,kind,identifier,ref['revision_id'])


TABLES={'learning_stream':'sync_history_replacement','learning_evidence_stream':'sync_evidence_history_replacement'}
TABLES.update({kind:'sync_object_replacement' for kind in
    ('verification','verification_submission_source','question_discussion','targeted_practice',
     'conversation','ordinary_answer','conversation_title_run','reading_state','learning_completion','learning_delayed_follow_up')})


def resolved_id(runtime,identifier):
    for store in runtime.stores.values():
        alias=store.db.fetchone('SELECT source_revision_id FROM sync_history_alias WHERE view_revision_id=?',(identifier,))
        source=alias[0] if alias else identifier
        for table in set(TABLES.values()):
            row=store.db.fetchone('SELECT replacement_revision_id FROM '+table+' WHERE source_revision_id=? AND verified=1',(source,))
            if row:return row[0]
    return identifier


def archive_lookup(runtime, identifier):
    """Read one immutable pin, following only locally verified replacements."""
    resolved=resolved_id(runtime,identifier)
    for store in runtime.stores.values():
        row=store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(resolved,))
        if row is None:continue
        revision=parse(store.cipher.open(row[0]));body=runtime.read_archive(resolved)
        alias=store.db.fetchone('SELECT source_revision_id FROM sync_history_alias WHERE view_revision_id=?',(identifier,))
        source=body.get('replaces',{}).get('revision_id') if revision['schema_version']==3 else None
        original=None
        if source:
            row=store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(source,))
            if row:original=parse(store.cipher.open(row[0]))
        return revision,body,alias[0] if alias else None,original
    raise SyncStorageError('sync_history_pinned_dependency_unavailable')


def reference_lineage(runtime,logical,identifier,pin):
    from .sync_logical_lineage import scoped_roots
    revision,body,*_=archive_lookup(runtime,pin)
    roots=scoped_roots(logical,identifier,revision,body,lambda rid:archive_lookup(runtime,rid))
    return revision['lineage'] if roots is None else [dict(kind=k,object_id=v) for k,v in sorted(roots)]


def selected_body(runtime, identifier):
    """Snapshot consumers need selected semantics; raw archive IO stays exact."""
    revision,body,*_=archive_lookup(runtime,identifier)
    from .sync_snapshot_selection import is_selection,selected_archive
    if is_selection(revision):
        _,body=selected_archive(revision,body,lambda rid:archive_lookup(runtime,rid))
    return body


def replacement_proof(runtime, revision, body, *, require_verified=True):
    """Retrieve the actual installed proof for this exact verified safe view."""
    identifier=revision_id(revision);source=body.get('replaces',{}).get('revision_id')
    table=TABLES.get(revision['kind'])
    if revision['schema_version']!=3 or table is None or source is None:
        raise SyncStorageError('sync_history_proof_unavailable')
    for store in runtime.stores.values():
        verified=store.db.fetchone('SELECT replacement_revision_id FROM '+table+' WHERE source_revision_id=? AND verified=1',(source,))
        if require_verified and (verified is None or verified[0]!=identifier):continue
        rows=store.db.fetchall("SELECT proof_json FROM sync_redaction WHERE json_extract(proof_json,'$.revision_id')=?",(source,))
        for row in rows:
            proof=parse(row[0].encode())
            if proof.get('replacement',{}).get('revision')==revision:
                validate(runtime,proof,body)
                return proof
    raise SyncStorageError('sync_history_proof_unavailable')


def event_archive(c,revision,body):
    kind=revision['kind']
    if kind not in {'learning_stream','learning_evidence_stream'}:return
    if kind=='learning_stream' and revision['schema_version']==6:return
    for item in body.get('source_body',body)['events']:
        event=item.get('event',item)
        identifier=event['event_id'] if kind=='learning_stream' else event['id']
        # A later selected snapshot may contain this immutable event too. This
        # index locates its original archive; safe replacement indexes take
        # precedence without pretending that the original bytes still exist.
        c.execute('INSERT OR IGNORE INTO sync_history_event_archive VALUES (?,?,?)',
            (kind,identifier,revision_id(revision)))


def base_revision(runtime,kind,event_id):
    for store in runtime.stores.values():
        row=store.db.fetchone('SELECT revision_id FROM sync_history_event_archive WHERE history_kind=? AND event_id=?',(kind,event_id))
        if row:return resolved_id(runtime,row[0])
    return None


def validate(runtime,proof,body):
    revision=proof['replacement']['revision']
    return module(revision['kind'],body).validate_replacement(revision,body,proof,runtime.purges.all_fences())


def store(runtime,c,proof,body,owner,*,replace_head=False):
    """Archive first, verify/index next; the caller owns the group transaction."""
    if not c.in_transaction:raise SyncStorageError('sync_history_transaction')
    revision=proof['replacement']['revision'];kind=revision['kind'];identifier=revision_id(revision)
    validate(runtime,proof,body)
    if runtime.owner_mapping.get(owner)!=body['owner_id']:raise SyncStorageError('sync_history_owner')
    cipher=runtime.stores['learning'].cipher
    existing=c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(identifier,)).fetchone()
    if existing and parse(cipher.open(existing[0]))!=revision:raise SyncStorageError('sync_history_collision')
    c.execute('INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)',
        (identifier,kind,revision['object_id'],cipher.seal(encode(revision))))
    raw=encode(body);payload=revision['payload']
    c.execute('INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)',
        (payload['sha256'],len(raw),'json',cipher.seal(raw)))
    c.execute('INSERT OR IGNORE INTO sync_payload_use VALUES (?,?,?,?,1)',
        (proof['group_id'],payload['sha256'],identifier,cipher.seal(encode(revision))))
    c.execute('INSERT OR IGNORE INTO sync_object_owner VALUES (?,?,?)',(kind,revision['object_id'],owner))
    for root in revision['lineage']:
        c.execute('INSERT OR IGNORE INTO sync_lineage VALUES (?,?,?,?)',(identifier,owner,root['kind'],root['object_id']))
    original=proof['revision_id'];table=TABLES[kind]
    previous=c.execute('SELECT replacement_revision_id FROM '+table+' WHERE source_revision_id=?',(original,)).fetchone()
    prior=previous[0] if previous else original
    module(kind,body).index_replacement(runtime,c,revision,body,proof,runtime.purges.all_fences())
    c.execute('INSERT OR IGNORE INTO sync_history_alias VALUES (?,?)',(identifier,original))
    source=proof['replacement'].get('source_revision')
    if source is not None:
        c.execute('INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)',
            (original,source['kind'],source['object_id'],cipher.seal(encode(source))))
    event_archive(c,revision,body)
    if replace_head:
        for table_name in ('sync_head','sync_selected'):
            changed=c.execute('DELETE FROM '+table_name+' WHERE kind=? AND object_id=? AND revision_id IN (?,?)',
                (kind,revision['object_id'],original,prior)).rowcount
            if changed:c.execute('INSERT OR IGNORE INTO '+table_name+' VALUES (?,?,?)',(kind,revision['object_id'],identifier))
    return identifier


def project(runtime,c,proof,body,owner):
    revision=proof['replacement']['revision']
    module(revision['kind'],body).project(runtime,c,revision,body,owner,proof,runtime.purges.all_fences())

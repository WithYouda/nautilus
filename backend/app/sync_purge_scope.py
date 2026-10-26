"""Record exactly which typed rows an authorized business eraser changed.

Before-images stay in memory. The durable result contains identifiers and
lineage paths only, never private text or private-content fingerprints.
"""
import hashlib

from .sync_canonical import encode,parse
from .sync_event_ext import PRIVATE_SOURCES
from .sync_history_redaction import endpoint,private_key
from .sync_storage import SyncStorageError


ASSESSMENT={
    'learning_verification':('purged_at',),
    'learning_verification_submission':('content_json','purged_at'),
    'learning_verification_evaluation':('result_json','provider_snapshot_json','reason'),
    'learning_question_discussion':('title','purged_at'),
    'learning_discussion_turn':('user_content','assistant_content','reasoning_content','sources_json','provider_snapshot_json','status'),
    'learning_practice':('request_json','contract_snapshot_json','content_json','purged_at'),
    'learning_practice_attempt':('answer','condition_json','purged_at'),
    'learning_practice_run':('result_json','purged_at'),
}
CONVERSATION={
    'ai_run':('config_snapshot_json','error_message','error_kind','updated_at'),
    'message':('content','reasoning_content','updated_at'),
    'context_snapshot':('summary','payload'),
    'conversation_title_run':('config_snapshot_json','generated_title','error_message','error_kind','updated_at'),
    'conversation':('title','title_source','deleted_at'),
}
OUTCOME={
    'learning_completion':('content_json','contract_snapshot_json','request_fingerprint','purged_at'),
    'learning_completion_review':('result_json','user_response','reason','finished_at'),
    'learning_delayed_follow_up':('standard_snapshot_json','history_json','request_fingerprint','purged_at'),
    'learning_delayed_attempt':('answers_json','condition_json','result_json','purged_at'),
    'learning_delayed_view':('provided_at','displayed_at','after_arranging','purged_at'),
}


def _rows(c,table,owner):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():return []
    if table=='learning_discussion_turn':
        sql='SELECT t.* FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id WHERE d.owner_id=?'
    elif table in {'message','context_snapshot'}:
        sql='SELECT t.* FROM '+table+' t JOIN conversation d ON d.id=t.conversation_id WHERE d.identity_id=?'
    elif table in {'ai_run','conversation_title_run','conversation'}:
        sql='SELECT * FROM '+table+' WHERE identity_id=?'
    else:sql='SELECT * FROM '+table+' WHERE owner_id=?'
    return [dict(row) for row in c.execute(sql,(owner,))]


def _signature(values):
    return hashlib.sha256(encode(values)).digest()


def before(c,owner):
    private={}
    for table in PRIVATE_SOURCES:
        for row in _rows(c,table,owner):
            key=private_key(table,row)
            private[table,encode(key)]=(key,row['purged_at'])
    assessment={}
    for table,fields in ASSESSMENT.items():
        for row in _rows(c,table,owner):
            assessment[table,row['id']]=_signature([row.get(field) for field in fields])
    claims={row['id']:_signature([row[field] for field in ('statement','scope','verification_method','status')])
        for row in _rows(c,'learning_evidence_claim',owner)}
    events={row['id']:_signature([row['payload_json']]) for row in _rows(c,'learning_evidence_event',owner)}
    evidence_private={row['event_id']:row['purged_at'] for row in _rows(c,'learning_evidence_private_content',owner)}
    conversation={(table,row['id']):_signature([row.get(field) for field in fields])
        for table,fields in CONVERSATION.items() for row in _rows(c,table,owner)}
    outcome={(table,row['id']):_signature([row.get(field) for field in fields])
        for table,fields in OUTCOME.items() for row in _rows(c,table,owner)}
    return dict(private=private,assessment=assessment,claims=claims,events=events,evidence_private=evidence_private,conversation=conversation,outcome=outcome)


def empty():
    return dict(private=[],assessment=[],conversation=[],outcome=[],evidence=dict(claim_ids=[],event_ids=[],private_event_ids=[],paths=[]))


def changed(c,owner,root,previous):
    current=before(c,owner);result=empty()
    for key,(fields,purged_at) in current['private'].items():
        old=previous['private'].get(key)
        if purged_at is not None and old is not None and old[1] is None:
            table=key[0]
            result['private'].append(dict(source_table=table,key=fields,lineage_path=[root,endpoint(table,fields)]))
    for (table,identifier),fingerprint in current['assessment'].items():
        if (table,identifier) in previous['assessment'] and previous['assessment'][table,identifier]!=fingerprint:
            result['assessment'].append(dict(source_table=table,key={'id':identifier},lineage_path=[root,dict(kind=table,object_id=identifier)]))
    for (table,identifier),fingerprint in current['conversation'].items():
        if (table,identifier) in previous['conversation'] and previous['conversation'][table,identifier]!=fingerprint:
            result['conversation'].append(dict(source_table=table,key={'id':identifier},lineage_path=[root,dict(kind=table,object_id=identifier)]))
    for (table,identifier),fingerprint in current['outcome'].items():
        if (table,identifier) in previous['outcome'] and previous['outcome'][table,identifier]!=fingerprint:
            path=[root]
            if root['kind']=='verification' and table.startswith('learning_delayed_'):
                row=c.execute('SELECT * FROM '+table+' WHERE owner_id=? AND id=?',(owner,identifier)).fetchone()
                follow=row if table=='learning_delayed_follow_up' else c.execute(
                    'SELECT * FROM learning_delayed_follow_up WHERE owner_id=? AND id=?',(owner,row['follow_up_id'])).fetchone()
                if not c.execute('SELECT 1 FROM learning_verification_submission WHERE owner_id=? AND verification_id=? AND artifact_id=?',
                    (owner,root['object_id'],follow['source_artifact_id'])).fetchone():raise SyncStorageError('sync_purge_scope_outcome')
                path.append(dict(kind='learning_artifact',object_id=follow['source_artifact_id']))
            path.append(dict(kind=table,object_id=identifier))
            result['outcome'].append(dict(source_table=table,key={'id':identifier},lineage_path=path))
    for identifier,fingerprint in current['claims'].items():
        if identifier in previous['claims'] and previous['claims'][identifier]!=fingerprint:
            # An eraser's claim decision, not a re-derivation or model opinion.
            row=c.execute('SELECT status,verification_method FROM learning_evidence_claim WHERE owner_id=? AND id=?',(owner,identifier)).fetchone()
            if row[0]!='invalidated' or row[1]!='redacted':raise SyncStorageError('sync_purge_scope_claim')
            result['evidence']['claim_ids'].append(identifier)
            result['evidence']['paths'].append(dict(kind='claim',object_id=identifier,lineage_path=[root,dict(kind='learning_evidence_claim',object_id=identifier)]))
    event_ids={identifier for identifier,fingerprint in current['events'].items()
        if identifier in previous['events'] and previous['events'][identifier]!=fingerprint}
    private_ids={identifier for identifier,at in current['evidence_private'].items()
        if at is not None and identifier in previous['evidence_private'] and previous['evidence_private'][identifier] is None}
    result['evidence']['private_event_ids']=sorted(private_ids)
    result['evidence']['event_ids']=sorted(event_ids|private_ids)
    for identifier in result['evidence']['event_ids']:
        result['evidence']['paths'].append(dict(kind='event',object_id=identifier,lineage_path=[root,dict(kind='learning_evidence_event',object_id=identifier)]))
    return merge(empty(),result)


def merge(left,right):
    result=empty()
    for name in ('private','assessment','conversation','outcome'):
        values={}
        for item in [*left.get(name,[]),*right.get(name,[])]:
            key=item['source_table'],encode(item['key'])
            if key not in values or encode(item['lineage_path'])<encode(values[key]['lineage_path']):values[key]=item
        result[name]=[values[key] for key in sorted(values)]
    for name in ('claim_ids','event_ids','private_event_ids'):
        result['evidence'][name]=sorted(set(left['evidence'][name])|set(right['evidence'][name]))
    paths={}
    for item in [*left['evidence']['paths'],*right['evidence']['paths']]:
        key=item['kind'],item['object_id']
        if key not in paths or encode(item['lineage_path'])<encode(paths[key]['lineage_path']):paths[key]=item
    result['evidence']['paths']=[paths[key] for key in sorted(paths)]
    return result


def load(c,purge_id,owner):
    row=c.execute('SELECT scope_json FROM sync_purge_scope WHERE purge_id=? AND owner_id=?',(purge_id,owner)).fetchone()
    return parse(row[0].encode()) if row else empty()


def save(c,purge_id,owner,value):
    value=merge(load(c,purge_id,owner),value)
    c.execute('INSERT INTO sync_purge_scope VALUES (?,?,?) ON CONFLICT(purge_id,owner_id) DO UPDATE SET scope_json=excluded.scope_json',
        (purge_id,owner,encode(value).decode()))
    return value

"""Body-free journal dispositions and transactional removal of V3 copies.

The caller holds the workspace barrier and has durably installed the fence.
Business erasure and managed-backup compaction remain the host's responsibility;
this module never issues an erased receipt on the strength of metadata alone.
"""
from __future__ import annotations

from .sync_canonical import encode, parse, normalize_revision, revision_id
from .sync_receive import exact, identifier, digest, position
from .sync_storage import SyncStorageError


# These are content-lineage edges, not ordinary organization relationships.
# A peer may attest a registered edge when the receiver has never had its body.
# Unknown kinds cannot be used to advance a missing journal position.
CONTENT_DESCENDANTS = {
    'material_root': {'material_version', 'ordinary_answer', 'question_discussion',
                      'verification', 'targeted_practice', 'learning_stream'},
    'material_version': {'material_version', 'ordinary_answer', 'question_discussion',
                         'verification', 'targeted_practice', 'learning_stream'},
    'ordinary_answer': {'ordinary_answer', 'material_version', 'question_discussion',
                        'learning_stream', 'verification', 'targeted_practice'},
    'learning_artifact': {'learning_stream', 'verification', 'targeted_practice',
                          'question_discussion'},
    'verification': {'verification', 'question_discussion', 'targeted_practice', 'learning_stream'},
    'targeted_practice': {'targeted_practice', 'question_discussion', 'learning_stream'},
    'question_discussion': {'question_discussion', 'learning_stream', 'material_version'},
}

# Every entry is emitted by a typed adapter's explicit content dependency or
# direct root rule. Organization-only links are deliberately absent.
for _root in ('material_root','material_version','ordinary_answer'):
    CONTENT_DESCENDANTS[_root].update({'material_membership','material_ocr','reading_state',
        'verification_submission_source','learning_analysis_run','learning_evidence_stream',
        'learning_delayed_follow_up','conversation','conversation_title_run'})
CONTENT_DESCENDANTS['learning_artifact'].update({'verification_submission_source',
    'learning_analysis_run','learning_evidence_stream','learning_delayed_follow_up','reading_state'})
for _root in ('verification','targeted_practice','question_discussion'):
    CONTENT_DESCENDANTS[_root].update({'reading_state','verification_submission_source',
        'learning_evidence_stream','learning_analysis_run','learning_delayed_follow_up'})
for _root in ('plan_content','module_content','path_content','graph_relation','graph_run',
              'commitment_content','commitment_run','session_feedback','coach_run'):
    CONTENT_DESCENDANTS[_root]={'learning_stream','reading_state'}
CONTENT_DESCENDANTS['plan_content'].update({'ordinary_answer','conversation','conversation_title_run'})
CONTENT_DESCENDANTS['coach_conversation']={'ordinary_answer','conversation','conversation_title_run',
                                          'coach_conversation_role','reading_state'}
CONTENT_DESCENDANTS['ordinary_conversation']={'ordinary_answer','conversation','conversation_title_run','reading_state'}
for _root in ('learning_completion','learning_delayed_follow_up'):
    CONTENT_DESCENDANTS[_root]={_root,'learning_evidence_stream','learning_stream','reading_state'}


def fail(reason):
    raise SyncStorageError('sync_redaction_' + reason)


def object_key(value):
    exact(value, 'kind object_id')
    identifier(value['kind']); identifier(value['object_id'])
    return value['kind'], value['object_id']


def fenced_root(revision, fence):
    """Return the actual fenced ancestor, never a text or timestamp match."""
    roots = {object_key(value) for value in fence['target_roots']}
    own = revision['kind'], revision['object_id']
    if own in roots:
        return dict(kind=own[0], object_id=own[1])
    if own[0]=='conversation' and ('ordinary_conversation',own[1]) in roots:
        return dict(kind='ordinary_conversation',object_id=own[1])
    if own[0] in {'conversation','coach_conversation_role'} and ('coach_conversation',own[1]) in roots:
        return dict(kind='coach_conversation',object_id=own[1])
    return next((value for value in revision['lineage'] if object_key(value) in roots), None)


def validate_proof(proof, fence, *, manifest=None):
    fields='workspace_id position group_id revision_id object purge_id lineage_path group_member_index'
    replacement=isinstance(proof,dict) and 'replacement' in proof
    exact(proof, fields+' proof_version replacement' if replacement else fields)
    position(proof['position']); identifier(proof['group_id']); digest(proof['revision_id'])
    if proof['workspace_id'] != fence['workspace_id'] or proof['purge_id'] != fence['purge_id']:
        fail('fence')
    target = object_key(proof['object'])
    if replacement:
        if type(proof['proof_version']) is not int or proof['proof_version']!=2:fail('version')
        value=proof['replacement']
        exact(value,'source_revision_id revision source_revision' if 'source_revision' in value else 'source_revision_id revision')
        revision=normalize_revision(value['revision'])
        if (value['source_revision_id']!=proof['revision_id'] or revision['workspace_id']!=proof['workspace_id']
                or (revision['kind'],revision['object_id'])!=target or revision['kind'] not in {'learning_stream','learning_evidence_stream',
                    'verification','verification_submission_source','question_discussion','targeted_practice',
                    'conversation','ordinary_answer','conversation_title_run','reading_state','learning_completion','learning_delayed_follow_up'}
                or revision['schema_version']!=3 or revision['operation']!='put' or revision['parents']!=[proof['revision_id']]):
            fail('replacement')
        if 'source_revision' in value:
            original=normalize_revision(value['source_revision'])
            if (revision_id(original)!=proof['revision_id'] or original['workspace_id']!=proof['workspace_id']
                    or (original['kind'],original['object_id'])!=target):fail('source_revision')
    path = proof['lineage_path']
    if type(path) is not list or not path or len(path) > 64:
        fail('path')
    keys = [object_key(value) for value in path]
    if keys[0] not in {object_key(value) for value in fence['target_roots']} or keys[-1] != target:
        fail('path')
    for left, right in zip(keys, keys[1:]):
        if left != right and right[0] not in CONTENT_DESCENDANTS.get(left[0], set()):
            fail('edge')
    index = proof['group_member_index']
    if type(index) is not int or not 0 <= index < 9007199254740991:
        fail('member')
    if manifest is not None:
        if (manifest['workspace_id'] != proof['workspace_id'] or manifest['group_id'] != proof['group_id']
                or index >= len(manifest['members'])):
            fail('member')
        member = manifest['members'][index]
        if member['position'] != proof['position'] or member['revision_id'] != proof['revision_id']:
            fail('member')
    return proof


def make_proof(change, fence, manifest, *, root_override=None):
    revision = normalize_revision(change['revision'])
    if revision_id(revision) != change['revision_id']:
        fail('revision')
    root = fenced_root(revision, fence) if root_override is None else root_override
    if root is not None and object_key(root) not in {object_key(value) for value in fence['target_roots']}:
        fail('unrelated')
    if root is None:
        fail('unrelated')
    obj = dict(kind=revision['kind'], object_id=revision['object_id'])
    pos = dict(stream=dict(actor_id=change['actor_id'], partition=change['partition']), seq=change['seq'])
    indices = [i for i, value in enumerate(manifest['members']) if value['position'] == pos]
    if len(indices) != 1:
        fail('member')
    proof = dict(workspace_id=fence['workspace_id'], position=pos, group_id=change['group_id'],
                 revision_id=change['revision_id'], object=obj, purge_id=fence['purge_id'],
                 lineage_path=[root] if root == obj else [root, obj], group_member_index=indices[0])
    return validate_proof(proof, fence, manifest=manifest)


def erase_partition(c, cipher, fence, owner, manifest_for, *, replacement_for=None,publish_replacement=None):
    """Erase published and staged metadata in the caller's existing transaction.

    manifest_for resolves the original cross-partition manifest before mutation.
    The original positions/hashes survive; recovery plans are replaced by their
    body-free manifest, allowing unaffected members to remain transferable.
    """
    if not c.in_transaction:
        fail('transaction_required')
    if c.execute("SELECT 1 FROM sync_group WHERE state='planned' LIMIT 1").fetchone():
        fail('source_recovery_required')
    doomed = {}; groups = set(); proofs = []; replacements={}
    for row in c.execute('''SELECT r.revision_id,r.revision_cipher FROM sync_revision r
            JOIN sync_object_owner o ON o.kind=r.kind AND o.object_id=r.object_id WHERE o.owner_id=?''', (owner,)):
        revision = parse(cipher.open(row[1]))
        affected=fenced_root(revision,fence)
        if replacement_for is not None:
            payload=c.execute('SELECT content_cipher FROM sync_payload WHERE sha256=?',(revision['payload']['sha256'],)).fetchone()
            replacement=replacement_for(c,revision,parse(cipher.open(payload[0])) if payload else None,affected)
            if replacement is not None and replacement.get('retain'):
                continue
            if replacement is not None:replacements[row[0]]=replacement
        if affected is not None or row[0] in replacements:
            doomed[row[0]] = revision
    for row in c.execute('SELECT revision_id,revision_cipher FROM sync_payload_use WHERE finalized=0'):
        revision = parse(cipher.open(row[1]))
        if fenced_root(revision, fence) is not None:
            doomed[row[0]] = revision
    # Inbox bodies have not yet acquired the published provenance index.
    for actor, part, seq, encrypted in c.execute('SELECT actor_id,partition,seq,change_cipher FROM sync_inbox WHERE applied=0').fetchall():
        if not encrypted:
            continue
        change = parse(cipher.open(encrypted))
        if fenced_root(change['revision'], fence) is None:
            continue
        doomed[change['revision_id']] = change['revision']
        proof = make_proof(change, fence, manifest_for(change['group_id']))
        c.execute('INSERT OR REPLACE INTO sync_redaction VALUES (?,?,?,?)', (actor, part, seq, encode(proof).decode()))
        c.execute("UPDATE sync_inbox SET change_cipher=X'' WHERE actor_id=? AND partition=? AND seq=?", (actor, part, seq))
        groups.add(change['group_id']); proofs.append(proof)
    for rid, revision in doomed.items():
        view=replacements.get(rid)
        source_id=view['body']['replaces']['revision_id'] if view else rid
        source_rows=c.execute('SELECT actor_id,partition,seq,group_id,change_cipher FROM sync_journal WHERE revision_id=?', (source_id,)).fetchall()
        for actor, part, seq, group, encrypted in source_rows:
            if encrypted:
                original=parse(cipher.open(encrypted))
                proof = make_proof(original, fence, manifest_for(group),root_override=view['root'] if view else None)
                source_revision=original['revision']
            elif view is not None:
                prior=c.execute('SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?',(actor,part,seq)).fetchone()
                if prior is None:fail('original_proof_missing')
                previous=parse(prior[0].encode())
                source_revision=previous.get('replacement',{}).get('source_revision')
                proof={key:value for key,value in previous.items() if key not in {'proof_version','replacement'}}
                proof.update(purge_id=fence['purge_id'],lineage_path=[view['root'],proof['object']])
            else:continue
            if view is not None:
                replacement=dict(source_revision_id=source_id,revision=view['revision'])
                if source_revision is not None:replacement['source_revision']=source_revision
                proof.update(proof_version=2,replacement=replacement)
                validate_proof(proof,fence,manifest=manifest_for(group))
            c.execute('INSERT OR REPLACE INTO sync_redaction VALUES (?,?,?,?)', (actor, part, seq, encode(proof).decode()))
            if view is not None:
                if publish_replacement is None:fail('replacement_store_required')
                publish_replacement(c,proof,view['body'],owner)
            c.execute("UPDATE sync_journal SET change_cipher=X'' WHERE actor_id=? AND partition=? AND seq=?", (actor, part, seq))
            groups.add(group); proofs.append(proof)
        hashes = [row[0] for row in c.execute('SELECT sha256 FROM sync_payload_use WHERE revision_id=?', (rid,))]
        groups.update(row[0] for row in c.execute('SELECT group_id FROM sync_payload_use WHERE revision_id=?', (rid,)))
        c.execute('DELETE FROM sync_payload_use WHERE revision_id=?', (rid,))
        for table in ('sync_head', 'sync_selected', 'sync_lineage', 'sync_revision'):
            if table=='sync_revision' and view is not None and rid==source_id:continue
            c.execute('DELETE FROM ' + table + ' WHERE revision_id=?', (rid,))
        for sha in hashes:
            c.execute('DELETE FROM sync_payload WHERE sha256=? AND NOT EXISTS (SELECT 1 FROM sync_payload_use WHERE sha256=?)', (sha, sha))
    for group in groups:
        manifest = manifest_for(group)
        c.execute('UPDATE sync_group SET plan_cipher=? WHERE group_id=?',
                  (cipher.seal(encode(dict(manifest=manifest, receive_only=True))), group))
        c.execute("UPDATE sync_local_group SET plan_cipher=X'' WHERE group_id=? AND state='published'", (group,))
    return dict(groups=sorted(groups), proofs=proofs, revisions=sorted(doomed))

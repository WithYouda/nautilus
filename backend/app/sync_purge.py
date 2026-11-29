"""Workspace authority for permanent fences and checked local erasure.

Independent control records are durable before the read barrier closes. Existing
business erasers and managed-backup rules remain authoritative for their scope.
The local erased receipt is written only after every managed location succeeds.
"""
from __future__ import annotations

import hashlib
import os
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from .sync_canonical import encode, parse,revision_id
from .sync_keys import load_transport_device_id
from .sync_purge_ledger import Ledger
from .sync_redaction import erase_partition, fenced_root
from .sync_storage import SyncStorageError
from .purge_storage import directory, backups, receipt_path


def fail(reason):
    raise SyncStorageError('sync_purge_' + reason)


class PurgeCoordinator:
    def __init__(self, runtime, *, device_id=None):
        self.runtime = runtime
        self.db = runtime.databases['main']
        self.cipher = runtime.stores['main'].cipher
        with runtime.internal():
            identity = device_id or load_transport_device_id(runtime.materials.conversations.credentials)
            self.ledger = Ledger(directory(self.db.database_path) / 'sync-v3-control', runtime.workspace, identity)
        runtime.purges = self
        self.transport = None
        self._operation = threading.RLock()
        self.fault = lambda _: None
        runtime.history_private_scope=lambda fence:self._scope(fence)['private']
        runtime.history_evidence_scope=lambda fence:self._scope(fence)['evidence']
        runtime.history_assessment_scope=lambda fence:self._scope(fence)['assessment']
        runtime.history_conversation_scope=lambda fence:self._scope(fence)['conversation']
        runtime.history_outcome_scope=lambda fence:self._scope(fence)['outcome']

    def _scope(self,fence,connection=None):
        from .sync_purge_scope import empty,merge
        result=empty()
        for store in self.runtime.stores.values():
            for row in store.db.fetchall('SELECT scope_json FROM sync_purge_scope WHERE purge_id=?',(fence['purge_id'],)):
                result=merge(result,parse(row[0].encode()))
        if connection is not None and connection.execute("SELECT 1 FROM sqlite_master WHERE name='sync_purge_scope'").fetchone():
            for row in connection.execute('SELECT scope_json FROM sync_purge_scope WHERE purge_id=?',(fence['purge_id'],)):
                result=merge(result,parse(row[0].encode()))
        return result

    def _remember_scope(self,c,fence,owner,root,previous):
        from .sync_purge_scope import changed,save
        value=changed(c,owner,root,previous)
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_purge_scope'").fetchone():
            save(c,fence['purge_id'],owner,value)
        return value

    @contextmanager
    def _record_scope(self,c,fence,owner,root):
        from .sync_purge_scope import before
        previous=before(c,owner)
        yield
        self._remember_scope(c,fence,owner,root,previous)

    def _replacement_for(self,fence,owner,c,revision,body,affected):
        from .sync_history_store import TABLES,module,ArchiveView
        from .sync_snapshot_selection import is_selection,validate_payload
        if is_selection(revision) and body is not None:
            validate_payload(revision,body)
            return dict(revision=revision,body=body,root=affected,retain=True)
        if body is not None and revision['schema_version']==5 and revision['kind'] in {'material_version','material_ocr'}:
            from .sync_baseline_material import validate_fences
            validate_fences(revision,body,self.all_fences())
            return dict(revision=revision,body=body,root=affected,retain=True)
        if revision['kind'] not in TABLES or body is None:return None
        if revision['kind']=='learning_stream' and revision['schema_version']==6:return None
        native = revision['kind']!='learning_stream' and (revision['schema_version']==5 or body.get('native_history') is True)
        scope=self._scope(fence,c);roots=[]
        if affected is not None:roots.append(affected)
        if revision['kind']=='learning_stream':
            from .sync_history_redaction import private_key
            from .sync_inline_history import affected_inline_roots
            roots.extend(affected_inline_roots(fence,body))
            keys={(item['source_table'],encode(item['key'])):item for item in scope['private']}
            for record in body['private_content']:
                table=record['source_table'] if revision['schema_version']!=1 else 'learning_raw_artifact'
                row=record['row'] if revision['schema_version']!=1 else record
                match=keys.get((table,encode(private_key(table,row))))
                if match:roots.append(match['lineage_path'][0])
        elif revision['kind']=='learning_evidence_stream':
            events={item.get('event',item)['id'] for item in body.get('source_body',body)['events']}
            for item in scope['evidence']['paths']:
                if item['kind']=='event' and item['object_id'] in events:roots.append(item['lineage_path'][0])
        elif revision['kind'] in {'conversation','ordinary_answer','conversation_title_run'}:
            source=body.get('source_body',body)
            ids={source['id']}
            ids.update(item['id'] for item in source.get('messages',[]))
            if source.get('context'):ids.add(source['context']['id'])
            for item in scope['conversation']:
                if item['key']['id'] in ids:roots.append(item['lineage_path'][0])
        else:
            source=body.get('source_body',body)
            ids={source['id']}
            for name in ('submissions','evaluations','turns','attempts','runs','reviews','views'):
                ids.update(item['id'] for item in source.get(name,[]))
            name='outcome' if revision['kind'] in {'learning_completion','learning_delayed_follow_up'} else 'assessment'
            for item in scope[name]:
                if item['key']['id'] in ids:roots.append(item['lineage_path'][0])
        if not roots:
            if native:
                from .sync_native_history import component
                component(revision['kind']).validate_fences(revision,body,self.all_fences())
                return dict(revision=revision,body=body,root=affected,retain=True)
            return None
        roots.sort(key=encode)
        archive=ArchiveView(self.runtime,c,revision,owner)
        for name in ('private','evidence','assessment','conversation','outcome'):
            setattr(archive,'history_'+name+'_scope',lambda value,name=name:self._scope(value,c)[name])
        if native and revision['kind']=='reading_state' and affected is not None:
            from . import sync_reading_redaction as redactor
        elif native:
            from . import sync_native_redaction as redactor
        else:redactor=module(revision['kind'],body)
        safe,value=redactor.prepare(archive,fence,revision,body)
        if revision_id(safe)==revision_id(revision):
            # A whole-object fence also matches its retained identity stub.
            # Revalidated safe bytes must survive an idempotent cleanup pass.
            return dict(revision=safe,body=value,root=roots[0],retain=True)
        return dict(revision=safe,body=value,root=roots[0])

    def all_fences(self):
        result=[]; after=None
        while True:
            page=self.ledger.fences(after=after)
            result.extend(page['fences']); after=page['next']
            if after is None:
                # Only the locked, approved first-capture operation supplies
                # these transient fences; durable activation follows SQL commit.
                overlay=getattr(self.runtime.local,'baseline_fences',())
                by_id={value['purge_id']:value for value in result}
                for value in overlay:
                    old=by_id.get(value['purge_id'])
                    if old and {k:v for k,v in old.items() if k!='target_devices'}!={k:v for k,v in value.items() if k!='target_devices'}:
                        fail('fence_collision')
                    by_id[value['purge_id']]=value
                return list(by_id.values())

    def check_revision(self, revision, *, admission=False):
        from .sync_snapshot_selection import is_selection
        if is_selection(revision):return  # Body admission checks its real selected archive.
        if revision['schema_version']==3 and self._safe_view(revision):return
        if revision['schema_version']==5 and revision['kind']!='learning_stream':
            from .sync_native_history import component
            module=component(revision['kind'])
            erased={(root['kind'],root['object_id']) for fence in self.all_fences() for root in fence['target_roots']}
            if erased & {(root['kind'],root['object_id']) for root in revision['lineage']}:fail('content_purged')
            try:body=self.runtime.read_archive(revision_id(revision))
            except SyncStorageError as error:
                if str(error)!='sync_history_unavailable':raise
                # Admission permits metadata only. Source publication and
                # receiver apply must validate the full body with its fences.
            else:module.validate_fences(revision,body,self.all_fences())
            return
        for fence in self.all_fences():
            if fenced_root(revision, fence) is not None:
                fail('content_purged')
            if revision['kind'] in {'ordinary_answer','conversation_title_run'}:
                table='ai_run' if revision['kind']=='ordinary_answer' else 'conversation_title_run'
                row=self.db.fetchone('SELECT conversation_id FROM '+table+' WHERE id=?',(revision['object_id'],))
                if row and any(root['kind'] in {'ordinary_conversation','coach_conversation'} and root['object_id']==row[0]
                               for root in fence['target_roots']):
                    fail('content_purged')
        redacted=False
        identifier=revision_id(revision)
        for store in self.runtime.stores.values():
            rows=store.db.fetchall("SELECT proof_json FROM sync_redaction WHERE json_extract(proof_json,'$.object.kind')=? AND json_extract(proof_json,'$.object.object_id')=?",
                                   (revision['kind'],revision['object_id']))
            redacted |= bool(rows)
            if any(parse(row[0].encode())['revision_id']==identifier for row in rows):fail('content_purged')
        if not redacted:return
        # A retained, published ancestor is not a fresh attempt to reuse the
        # identity. Its exact immutable body remains available and its lineage
        # passed every current fence above; forwarding it is necessary before
        # a later safe suffix can rebuild the surviving facts on a new peer.
        for store in self.runtime.stores.values():
            known=store.db.fetchone('''SELECT r.revision_cipher FROM sync_revision r
                JOIN sync_payload_use u ON u.revision_id=r.revision_id AND u.finalized=1
                JOIN sync_payload p ON p.sha256=u.sha256
                WHERE r.revision_id=? AND u.sha256=? LIMIT 1''',(identifier,revision['payload']['sha256']))
            if known and revision['schema_version'] in {1,2} and parse(store.cipher.open(known[0]))==revision:return
        if revision['schema_version']==3 and self._safe_view(revision):return
        if revision['schema_version'] in {1,2} and self._proof_ancestor(revision):return
        if revision['kind'] not in {'learning_stream','learning_evidence_stream','reading_state','conversation'}:
            fail('content_purged')
        # History can continue from a checked surviving version. The old
        # cleared revision remains forbidden; a fabricated new root cannot
        # reuse the object's identity to discard its purge ancestry.
        if revision['operation'] not in {'put','resolve'} or not revision['parents']:fail('content_purged')
        if admission:return
        from .sync_history_store import resolved_id
        for parent in revision['parents']:
            parent=resolved_id(self.runtime,parent)
            found=None
            for store in self.runtime.stores.values():
                row=store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(parent,))
                if row:found=parse(store.cipher.open(row[0]));break
            if found is None or (found['kind'],found['object_id'])!=(revision['kind'],revision['object_id']):fail('continuation_parent_unavailable')
            if any(fenced_root(found,fence) is not None for fence in self.all_fences()):fail('content_purged')
            if found['schema_version']==3 and not self._safe_view(found):fail('content_purged')

    def check_body(self,revision,body):
        """Reject never-seen late replies to an already cleared coach chat.

        The conversation ID is a typed payload field, not necessarily the
        aggregate's own ID. Validate before storing downloaded JSON as well as
        before source publication; an old peer need not know the new fence.
        """
        from .sync_snapshot_selection import is_selection,validate_payload
        if is_selection(revision):
            # Incoming selected parents may share this group. Receiver checks
            # the actual chosen archive after assembling all verified entries;
            # source capture/project do the same inside their atomic unit.
            validate_payload(revision,body)
            return
        if revision['schema_version']==3:return  # Only the proof path admits these.
        if revision['kind']=='learning_stream' and revision['schema_version']==6:
            from .sync_learning_resolution import validate_payload
            validate_payload(revision,body)
            return
        if revision['kind']=='learning_stream' and revision['schema_version']==5:
            from .sync_baseline_history import validate_fences
            validate_fences(revision, body, self.all_fences())
            return
        if revision['schema_version']==5:
            from .sync_native_history import component
            component(revision['kind']).validate_fences(revision,body,self.all_fences())
            return
        if revision['kind']=='learning_stream':
            from .sync_inline_history import affected_inline_roots
            if any(affected_inline_roots(fence,body) for fence in self.all_fences()):fail('content_purged')
        if revision['kind'] not in {'ordinary_answer','conversation_title_run'}:return
        identifier=body.get('conversation_id')
        if identifier and any(root['kind'] in {'ordinary_conversation','coach_conversation'} and root['object_id']==identifier
                              for fence in self.all_fences() for root in fence['target_roots']):fail('content_purged')

    def _proof_ancestor(self,revision):
        """A checked original revision cryptographically pins its ancestors."""
        wanted=revision_id(revision);pending=[];seen=set()
        for store in self.runtime.stores.values():
            for row in store.db.fetchall("SELECT proof_json FROM sync_redaction WHERE json_extract(proof_json,'$.object.kind')=? AND json_extract(proof_json,'$.object.object_id')=?",
                                         (revision['kind'],revision['object_id'])):
                proof=parse(row[0].encode());source=proof.get('replacement',{}).get('source_revision')
                if source is not None and revision_id(source)==proof['revision_id']:
                    pending.extend(source['parents'])
        while pending:
            identifier=pending.pop()
            if identifier==wanted:return True
            if identifier in seen:continue
            seen.add(identifier)
            for store in self.runtime.stores.values():
                row=store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(identifier,))
                if row is None:row=store.db.fetchone('SELECT revision_cipher FROM sync_received_revision WHERE revision_id=?',(identifier,))
                if row:
                    parent=parse(store.cipher.open(row[0]))
                    if (revision_id(parent)!=identifier or parent['workspace_id']!=revision['workspace_id']
                            or (parent['kind'],parent['object_id'])!=(revision['kind'],revision['object_id'])):fail('ancestor_metadata')
                    pending.extend(parent['parents']);break
        return False

    def _safe_view(self,revision):
        """Accept only the exact body authorized by an installed group proof."""
        from .sync_history_store import validate
        identifier=revision_id(revision)
        for store in self.runtime.stores.values():
            for row in store.db.fetchall("SELECT proof_json FROM sync_redaction WHERE json_extract(proof_json,'$.object.kind')=? AND json_extract(proof_json,'$.object.object_id')=?",
                                         (revision['kind'],revision['object_id'])):
                proof=parse(row[0].encode());replacement=proof.get('replacement')
                if not replacement or revision_id(replacement['revision'])!=identifier:continue
                payload=revision['payload'];stored=store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(payload['sha256'],))
                if stored is None:
                    stored=self.db.fetchone('SELECT content_cipher FROM sync_receive_blob WHERE group_id=? AND sha256=?',(proof['group_id'],payload['sha256']))
                if stored is None:return False
                body=parse(self.cipher.open(stored[0]))
                validate(self.runtime,proof,body)
                return True
        return False

    def _manifest(self, c, group):
        row=c.execute('SELECT plan_cipher FROM sync_group WHERE group_id=?', (group,)).fetchone()
        if row and row[0]:
            return parse(self.cipher.open(row[0]))['manifest']
        row=c.execute('SELECT manifest_cipher FROM sync_receive_group WHERE group_id=?', (group,)).fetchone()
        if row:
            return parse(self.cipher.open(row[0]))
        # The receive coordinator is in main, while its staged journal is split.
        for store in self.runtime.stores.values():
            row=store.db.fetchone('SELECT manifest_cipher FROM sync_receive_group WHERE group_id=?', (group,))
            if row:
                return parse(self.cipher.open(row[0]))
        fail('manifest_missing')

    def preview_material(self, identity, root):
        from .material_purge import _group_closure
        with self.runtime.access():
            owner=self.runtime.materials.learning.principal(identity).owner_id
            learning=self.runtime.databases['learning']
            if not learning.fetchone('SELECT 1 FROM learning_task_material WHERE owner_id=? AND material_id=?', (owner, root)):
                fail('object_missing')
            previous={}
            path=receipt_path(learning.database_path,owner,'material',root)
            if path.exists():
                previous=parse(path.read_bytes())
            roots,runs,turns,targets,messages=_group_closure(learning.connection,self.db.connection,owner,root,previous)
            revisions=[]
            for partition,store in self.runtime.stores.items():
                for material in roots:
                    revisions.extend((partition,r[0]) for r in store.db.fetchall(
                        "SELECT revision_id FROM sync_lineage WHERE owner_id=? AND root_kind='material_root' AND root_id=?", (owner,material)))
            scope=dict(workspace_id=self.runtime.workspace,owner_id=self.runtime.owner_mapping[owner],
                       root=root,material_ids=sorted(roots),source_run_ids=sorted(runs),source_turn_ids=sorted(turns),
                       target_run_ids=sorted(r['id'] for r in targets),source_message_ids=sorted(messages),
                       revisions=[list(v) for v in sorted(set(revisions))],target_devices=self.ledger.members()['devices'])
            return dict(scope=scope,digest=hashlib.sha256(encode(scope)).hexdigest())

    def purge_material(self, identity, root, *, confirmed_digest):
        with self._operation:
            with self.runtime.gate.lock:
                preview=self.preview_material(identity,root)
                if preview['digest'] != confirmed_digest:
                    fail('preview_changed')
                fence=dict(purge_id=str(uuid4()), workspace_id=self.runtime.workspace,
                           initiator_device_id=self.ledger.device_id,
                           target_roots=[dict(kind='material_root',object_id=v) for v in preview['scope']['material_ids']],
                           closure_rule_version=1,confirmed_scope_digest=confirmed_digest,
                           target_devices=preview['scope']['target_devices'],created_at=datetime.now(timezone.utc).isoformat())
                with self.runtime.internal():self._restrict(fence)
            self._finish_cleanup(fence)
            return self.ledger.status(fence['purge_id'])

    def preview_domain(self,identity,kind,identifier):
        from .managed_purge import ManagedPurge
        from .sync_purge_domains import root
        with self.runtime.access():
            if kind in {'ordinary_conversation','question_discussion'}:
                owner=self.runtime.materials.learning.principal(identity).owner_id
                if kind=='ordinary_conversation':
                    row=self.runtime.databases['main'].fetchone('SELECT 1 FROM conversation WHERE identity_id=? AND id=?',(owner,identifier))
                else:
                    row=self.runtime.databases['learning'].fetchone('SELECT 1 FROM learning_question_discussion WHERE owner_id=? AND id=?',(owner,identifier))
                if not row:fail('object_missing')
            elif kind=='coach_conversation':
                owner=self.runtime.materials.learning.principal(identity).owner_id
                if not self.runtime.databases['learning'].fetchone('SELECT 1 FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?',(owner,identifier)):
                    fail('object_missing')
            else:
                owner=ManagedPurge(self.runtime.materials.learning)._owner(identity,kind,identifier)
            target=root(kind,identifier)
            scope=dict(workspace_id=self.runtime.workspace,owner_id=self.runtime.owner_mapping[owner],
                target_roots=[target],target_devices=self.ledger.members()['devices'],
                generations={name:store.db.fetchone('SELECT generation FROM sync_transport_notify WHERE singleton=1')[0]
                             for name,store in self.runtime.stores.items()})
            return dict(scope=scope,digest=hashlib.sha256(encode(scope)).hexdigest())

    def report(self,identity,kind,identifier):
        from .managed_purge import EXTERNAL_LIMITS
        from .sync_purge_domains import root
        # Reuse the owned preview lookup, including when content is cleared.
        if kind=='material':self.preview_material(identity,identifier)
        else:self.preview_domain(identity,kind,identifier)
        target=dict(kind='material_root',object_id=identifier) if kind=='material' else root(kind,identifier)
        fence=next((value for value in reversed(self.all_fences()) if target in value['target_roots']),None)
        if fence is None:return dict(status='not_requested',files=[],external_limits=EXTERNAL_LIMITS)
        reachable=None
        if self.transport is not None:
            reachable=[session.peer for session in self.transport.sessions.values()]
        state=self.ledger.status(fence['purge_id'],reachable)
        return dict(status='complete' if state['complete'] else 'pending',files=[],
                    external_limits=EXTERNAL_LIMITS,updated_at=fence['created_at'],sync=state)

    def purge_domain(self,identity,kind,identifier,online_purge,*,confirmed_digest):
        """Run the already confirmed command once, then clear every copy."""
        from .sync_purge_scope import before
        from .sync_purge_domains import clean_current
        with self._operation,self.runtime.gate.lock:
            preview=self.preview_domain(identity,kind,identifier)
            if preview['digest']!=confirmed_digest:fail('preview_changed')
            previous_fence=next((value for value in reversed(self.all_fences())
                if preview['scope']['target_roots'][0] in value['target_roots']),None)
            if previous_fence is not None:
                with self.runtime.internal():complete=self._local_complete(previous_fence)
                if not complete:self._finish_cleanup(previous_fence)
                return dict(result=None,purge=self.ledger.status(previous_fence['purge_id']))
            owner=self.runtime.materials.learning.principal(identity).owner_id
            fence=dict(purge_id=str(uuid4()),workspace_id=self.runtime.workspace,
                initiator_device_id=self.ledger.device_id,target_roots=preview['scope']['target_roots'],
                closure_rule_version=1,confirmed_scope_digest=confirmed_digest,
                target_devices=preview['scope']['target_devices'],created_at=datetime.now(timezone.utc).isoformat())
            previous={name:before(db.connection,owner) for name,db in self.runtime.databases.items()}
            def prepare():
                self._restrict(fence)
                for name,db in self.runtime.databases.items():
                    self._remember_scope(db.connection,fence,owner,fence['target_roots'][0],previous[name])
                clean_current(self,fence)
            self.runtime.local.purge_capture=True
            try:
                with self.runtime.source_units.operation(before_capture=prepare):
                    result=online_purge()
            finally:
                self.runtime.local.purge_capture=False
            self._finish_cleanup(fence)
            return dict(result=result,purge=self.ledger.status(fence['purge_id']))

    def _erase_callback(self, fence):
        def erase(c, owner, material_ids, **unused):
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_revision'").fetchone():
                return
            from .sync_history_store import store as save_view
            def publish(connection,proof,body,local_owner):
                identifier=save_view(self.runtime,connection,proof,body,local_owner,replace_head=True)
                revision=proof['replacement']['revision']
                if revision['kind']=='reading_state' and connection.execute(
                    "SELECT 1 FROM sync_selected WHERE kind='reading_state' AND object_id=? AND revision_id=?",
                    (revision['object_id'],identifier)).fetchone():
                    from .sync_reading_redaction import project
                    project(self.runtime,connection,revision,body,local_owner,proof,self.all_fences())
            result=erase_partition(c,self.cipher,fence,owner,lambda group:self._manifest(c,group),
                replacement_for=lambda connection,revision,body,root:self._replacement_for(fence,owner,connection,revision,body,root),
                publish_replacement=publish)
            # A later local SQL delta may retain an old before-image even when
            # its published revision no longer depends on the cleared root.
            # Completed recovery plans are not history and are never replayed.
            for group, encrypted in c.execute("SELECT group_id,plan_cipher FROM sync_group WHERE state='published'").fetchall():
                if encrypted:
                    manifest=parse(self.cipher.open(encrypted))['manifest']
                    c.execute('UPDATE sync_group SET plan_cipher=? WHERE group_id=?',
                              (self.cipher.seal(encode(dict(manifest=manifest,receive_only=True))),group))
            c.execute("UPDATE sync_local_group SET plan_cipher=X'' WHERE state='published'")
            # Downloads are refetchable, unlike business records. Discarding all
            # staged blobs prevents an as-yet-unreceived member hiding a copy.
            c.execute('DELETE FROM sync_receive_blob')
            c.execute("UPDATE sync_receive_group SET plan_cipher=X'',state='staged' WHERE state='applying'")
            return result
        return erase

    def _clean_materials(self, fence):
        from .material_purge import purge, _scrub_snapshot
        from .managed_purge import compact
        runtime=self.runtime; learning=runtime.databases['learning']
        roots=[value['object_id'] for value in fence['target_roots'] if value['kind']=='material_root']
        if not roots:return
        erase=self._erase_callback(fence)
        scope=lambda c,owner,root:self._record_scope(c,fence,owner,dict(kind='material_root',object_id=root))
        # Stable object IDs have one mapped owner per workspace. A never-seen
        # root still fences future arrivals and is scrubbed from managed backups.
        for owner in runtime.owner_mapping:
            local=[root for root in roots if learning.fetchone(
                'SELECT 1 FROM learning_task_material WHERE owner_id=? AND material_id=?',(owner,root))]
            done=set()
            for root in local:
                if root in done:
                    continue
                result=purge(runtime.materials,{'id':owner},root,sync_erase=erase,sync_scope=scope)
                if result['purge']['status']!='complete':
                    fail('locations_incomplete')
                done.update(result['affected_material_ids'])
            for store in runtime.stores.values():
                with store.db.transaction(immediate=True) as c:
                    erase(c,owner,roots)
                compact(store.db.connection)
            # No live business row does not establish that an old backup is clean.
            if not local:
                paths=set(backups(learning.database_path)) | set(backups(self.db.database_path))
                for path in paths:
                    if path.resolve() in {learning.database_path.resolve(),self.db.database_path.resolve()} or (
                            path.exists() and any(os.path.samefile(path, db.database_path) for db in runtime.databases.values())):
                        fail('backup_alias')
                    _scrub_snapshot(path,owner,roots,fence['created_at'],sync_erase=erase,sync_scope=scope)
        runtime._load_fences()

    def _clean_staging(self):
        # Never wait for BlobStore's lock while holding the database lock:
        # in-flight chunk authorization takes those locks in the other order.
        if self.transport is not None:
            self.transport.blobs.discard_all_local_copies()
            self.transport.outbound.clear()
            for session in list(self.transport.sessions.values()):
                session.groups.clear(); session.blobs.clear(); session.manifests.clear(); session.phase='purges'
        else:
            from .sync_blobs import BlobStore
            with self.runtime.internal():path=directory(self.db.database_path)/'sync-v3-transfer'
            if path.exists():
                # Existing file inspection/removal is independent of admission
                # limits. No network authorization or new payload is granted.
                temporary=BlobStore(path,self.cipher,budget_bytes=32*1024*1024,chunk_bytes=256*1024,authorize=lambda *args: fail('offline_transfer'))
                temporary.discard_all_local_copies()
    def _mark_applied(self, fence):
        for store in self.runtime.stores.values():
            with store.db.transaction(immediate=True) as c:
                c.execute('DELETE FROM sync_transport_cache')
                c.execute('DELETE FROM sync_transport_manifest')
                c.execute('INSERT OR REPLACE INTO sync_purge_applied VALUES (?,?)',
                          (fence['purge_id'],fence['confirmed_scope_digest']))

    def _restrict(self,fence):
        self.ledger.accept_fence(fence)
        fence=self.ledger.get_fence(fence['purge_id'])
        if self._local_complete(fence):return False
        self.runtime.gate.ready=False
        self.fault('fence_durable')
        self.ledger.record_local_receipt(fence['purge_id'],'restricted')
        return True

    def accept(self, fence):
        with self._operation:
            with self.runtime.internal():
                if not self._restrict(fence):return
            self._finish_cleanup(self.ledger.get_fence(fence['purge_id']))

    def _finish_cleanup(self,fence):
        try:
            with self.runtime.internal():
                self._clean_materials(fence)
                from .sync_purge_domains import clean_current,clean_backups
                from .managed_purge import compact
                if any(root['kind']!='material_root' for root in fence['target_roots']):
                    clean_current(self,fence)
                    clean_backups(self,fence)
                    for store in self.runtime.stores.values():compact(store.db.connection)
                from .sync_restore import binding,refresh_managed_snapshot_manifests
                paths=set().union(*(set(backups(db.database_path)) for db in self.runtime.databases.values()))
                pairs={path for path in paths if path.name in {'main.sqlite3','learning.sqlite3'}
                       and (path.parent/'manifest.json').exists()}
                if pairs:refresh_managed_snapshot_manifests(binding(self.runtime),pairs)
            self._clean_staging()
            with self.runtime.internal():
                self._mark_applied(fence)
                self.fault('locations_erased')
                self.ledger.record_local_receipt(fence['purge_id'],'erased')
                self.runtime.gate.ready=all(
                    any(r['device_id']==self.ledger.device_id and r['status']=='erased' for r in self.ledger.receipts(f['purge_id']))
                    for f in self.all_fences()) and all(f.get('status')=='complete' for f in self.runtime.fences)
            self.runtime.notify_commit()
        except BaseException:
            self.ledger.record_local_receipt(fence['purge_id'],'failed')
            raise

    def _local_complete(self, fence):
        return (any(r['device_id']==self.ledger.device_id and r['status']=='erased' for r in self.ledger.receipts(fence['purge_id']))
                and all(store.db.fetchone('SELECT 1 FROM sync_purge_applied WHERE purge_id=? AND scope_digest=?',
                                          (fence['purge_id'],fence['confirmed_scope_digest'])) for store in self.runtime.stores.values()))

    def recover(self):
        """Restored snapshots lack the independent fence's local SQL marker."""
        for fence in self.all_fences():
            with self.runtime.internal():complete=self._local_complete(fence)
            if not complete:self.accept(fence)

"""Opt-in capture of current material and ordinary-answer transactions.

TEMP triggers collect only typed object identifiers. Domain adapters read the
final state *inside the same transaction*; no post-commit snapshot polling, no
model/tool execution. This is a partial capture capability, not a full sync host.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from contextlib import contextmanager,ExitStack
from uuid import uuid4

from .purge_storage import directory, receipts
from .sync_canonical import encode, parse, normalize_revision
from .sync_storage import PayloadCipher, Projection, SyncStorageError, SyncStore, _hash
from .sync_registry import validate_schema_coverage
from .sync_work_unit import WorkspaceGate


class GuardedCursor:
    def __init__(self, cursor, runtime):
        self._cursor, self._runtime = cursor, runtime

    def __getattr__(self, name):
        if name == "connection":
            return self._runtime.connections[id(self._cursor.connection)]
        value = getattr(self._cursor, name)
        if not callable(value):
            return value
        def call(*args, **kwargs):
            if name=="close":
                with self._runtime.gate.lock:
                    return value(*args, **kwargs)
            with self._runtime.access():
                self._runtime.check_sql_boundary(name,args)
                result = value(*args, **kwargs)
                return self if result is self._cursor else result
        return call

    def __iter__(self):
        return self

    def __next__(self):
        with self._runtime.access():
            return next(self._cursor)


class GuardedConnection:
    """Keep direct SQL/cursor/backup reads behind the same recovery gate."""
    def __init__(self, connection, runtime, partition):
        object.__setattr__(self, "_connection", connection)
        object.__setattr__(self, "_runtime", runtime)
        object.__setattr__(self, "_partition", partition)

    def __getattr__(self, name):
        if name == 'iterdump':
            # The lazy generator would execute after access() releases its lock.
            # Only the typed group exporter and guarded SQLite backup are valid.
            raise SyncStorageError('sync_raw_export_unimplemented')
        if name == "blobopen":
            # S3 adds a bounded, gated blob reader; do not expose an unguarded
            # long-lived SQLite Blob handle in this capture slice.
            raise SyncStorageError("sync_blob_reader_unimplemented")
        value = getattr(self._connection, name)
        if not callable(value):
            return value
        def call(*args, **kwargs):
            if name=="close":
                with self._runtime.gate.lock:
                    return value(*args, **kwargs)
            with self._runtime.access():
                self._runtime.check_sql_boundary(name,args)
                if name=="commit" and not self._runtime.internal_active:
                    allowed=getattr(self._runtime.local,"commit_allowed",set())
                    if self._partition not in allowed:
                        raise SyncStorageError("sync_commit_requires_capture")
                    allowed.remove(self._partition)
                args = tuple(a._connection if isinstance(a, GuardedConnection) else a for a in args)
                result = value(*args, **kwargs)
                return GuardedCursor(result, self._runtime) if isinstance(result, sqlite3.Cursor) else result
        return call

    def __setattr__(self, name, value):
        with self._runtime.access():
            setattr(self._connection, name, value)


class CapturePartition:
    def __init__(self, runtime, partition):
        self.runtime, self.partition = runtime, partition

    def before_begin(self):
        if not self.runtime.internal_active:
            self.runtime.require_ready()

    def after_begin(self):
        active=getattr(self.runtime.local,"transactions",set())
        active.add(self.partition);self.runtime.local.transactions=active

    def after_end(self):
        getattr(self.runtime.local,"transactions",set()).discard(self.partition)
        getattr(self.runtime.local,"commit_allowed",set()).discard(self.partition)

    def before_commit(self, connection):
        self.changed=False
        if not self.runtime.internal_active:
            self.changed=bool(self.runtime.capture(self.partition, connection))
        else:
            connection.execute("DELETE FROM temp.sync_dirty")
        allowed=getattr(self.runtime.local,"commit_allowed",set())
        allowed.add(self.partition);self.runtime.local.commit_allowed=allowed


    def after_commit(self):
        if getattr(self,'changed',False):
            self.runtime.notify_commit()


class CaptureRuntime:
    """Attach only to an explicitly provisioned workspace with empty history.

    The receiver is available only through explicit host authorization. Global
    application startup and the remaining registry domains are not enabled;
    the production capability gate must still reject complete-sync claims.
    """
    learning_history_version = 2

    def __init__(self, materials, *, workspace_id, actor_id, device_id, owner_mapping, cipher=None, receive_authorizer=None, settings_migration_digest=None, gate=None, baseline_preview=None, baseline_digest=None):
        self.materials = materials
        self.databases = {"main":materials.conversations.database, "learning":materials.db}
        self.owner_mapping = dict(owner_mapping)
        if not self.owner_mapping or len(set(self.owner_mapping.values())) != len(self.owner_mapping):
            raise SyncStorageError("sync_owner_mapping_required")
        self.workspace, self.actor, self.device = workspace_id, actor_id, device_id
        self.local = threading.local()
        self.connections = {}
        self.fault = lambda _: None
        self.commit_listeners=[]
        main_path = self.databases["main"].database_path
        existing=getattr(materials,'workspace_gate',None)
        if existing is not None and existing.closed:
            existing=None
        self._borrowed_gate=gate is not None or existing is not None
        self.gate = gate or existing or WorkspaceGate(directory(main_path) / "sync-v3-writer.lock")
        self._previous_ready=self.gate.ready
        self.gate.ready=False
        self.stores = {}
        self._originals = {}
        self._material_lock = materials.lock
        approval_stack=ExitStack()
        approval=None
        try:
            from .sync_access import register_workspace
            register_workspace(self.gate,[db.database_path for db in self.databases.values()])
            from .sync_baseline import SCOPES
            if baseline_digest is not None or baseline_preview is not None:
                from .sync_baseline_capture import check
                approval=approval_stack.enter_context(check(materials,baseline_preview,baseline_digest,
                    workspace_id=workspace_id,device_id=device_id,owner_mapping=self.owner_mapping,gate=self.gate))
            # Check every registered source scope before installing either store.
            # A newly added adapter cannot silently enroll pre-existing rows.
            for partition,db in self.databases.items():
                tables={row[0] for row in db.fetchall("SELECT name FROM sqlite_master WHERE type='table'")}
                enrolled={row[0] for row in db.fetchall('SELECT kind FROM sync_capture_scope')} if 'sync_capture_scope' in tables else set()
                for kind,source_tables in SCOPES[partition].items():
                    if kind not in enrolled and any(db.fetchone('SELECT 1 FROM '+table+
                            (' WHERE identity_id IS NOT NULL' if table=='layout_template' else '')+' LIMIT 1') for table in source_tables):
                        if approval is None:raise SyncStorageError('sync_baseline_preview_required')
            if cipher is None:
                from .sync_keys import load_payload_cipher
                cipher = load_payload_cipher(materials.conversations.credentials)
            for partition, db in self.databases.items():
                if db.sync_capture is not None or db.connection.in_transaction:
                    raise SyncStorageError("sync_workspace_busy")
                tables = {r[0] for r in db.fetchall("SELECT name FROM sqlite_master WHERE type='table'")}
                self.stores[partition] = SyncStore(db, cipher, workspace_id=workspace_id, actor_id=actor_id, device_id=device_id, partition=partition)
                validate_schema_coverage(db.connection,partition,with_sync_metadata=True)
                for pending in db.fetchall("SELECT group_id FROM sync_group WHERE state='planned'"):
                    if not self.stores['main'].db.fetchone("SELECT 1 FROM sync_receive_group WHERE group_id=? AND state='applying'", (pending[0],)):
                        raise SyncStorageError("sync_work_unit_recovery_required")
                with db.transaction(immediate=True) as c:
                    for local_owner in self.owner_mapping:
                        identity=self.databases['main'].fetchone('SELECT * FROM local_identity WHERE id=?',(local_owner,))
                        if identity is None:
                            raise SyncStorageError('sync_local_owner_missing')
                        if partition=='learning':
                            c.execute('INSERT OR IGNORE INTO local_identity(id,device_id,display_name,timezone,created_at,updated_at) VALUES (?,?,?,?,?,?)',tuple(identity))
                    previous=dict(c.execute("SELECT local_owner,workspace_owner FROM sync_owner_map"))
                    if previous and previous!=self.owner_mapping:
                        raise SyncStorageError("sync_owner_mapping_changed")
                    c.executemany("INSERT OR IGNORE INTO sync_owner_map VALUES (?,?)",self.owner_mapping.items())
            # Enroll only after both partitions pass preflight. A failed partial
            # attachment must not turn old, uncaptured history into enrolled data.
            if approval is None:
                for partition,db in self.databases.items():
                    with db.transaction(immediate=True) as c:
                        c.executemany('INSERT OR IGNORE INTO sync_capture_scope VALUES (?)',[(kind,) for kind in SCOPES[partition]])
            # Install only after both schemas/identities are validated; no raw
            # connection reference is exposed through the capture runtime API.
            with self.internal():
                materials.lock = self.gate.lock
                for partition, db in self.databases.items():
                    self._originals[partition] = (db.connection,db._lock)
                    raw = db.connection
                    db._lock = self.gate.lock
                    db.connection = GuardedConnection(raw,self,partition)
                    self.connections[id(raw)] = db.connection
                    self._install_triggers(partition,db.connection)
                    db.sync_capture = CapturePartition(self,partition)
                self._load_fences()
            materials.sync_capture = self
            with self.internal():
                from .sync_purge import PurgeCoordinator
                self.purges=PurgeCoordinator(self)
                from .sync_settings import BusinessSettings
                self.settings_store=BusinessSettings(self)
                from .sync_source_unit import SourceUnits
                self.source_units=SourceUnits(self)
                self.source_units.install()
                self.source_units.recover()
                from .sync_baseline_capture import recover_legacy_purges
                recover_legacy_purges(self)
                self.settings_store.attach(settings_migration_digest)
                self.purges.recover()
                self.recover_purges()
                from .sync_receive import Receiver
                self.receiver = Receiver(self, receive_authorizer or (lambda workspace, peer: set()))
                self.receiver.recover()
            if approval is not None:
                from .sync_baseline_capture import enroll
                self.baseline_result=enroll(self,baseline_preview,baseline_digest,already_checked=approval)
        except BaseException:
            from .sync_access import unregister_workspace
            if not self._borrowed_gate:
                unregister_workspace(self.gate)
            if self._originals:
                # Recovery may already have changed one partition. An attachment
                # failure must not restore unguarded handles to that half-state.
                self.gate.ready=False
                for db in self.databases.values():
                    raw=db.connection._connection if isinstance(db.connection,GuardedConnection) else db.connection
                    raw.close()
                if not self._borrowed_gate:
                    self.gate.close()
            else:
                if self._borrowed_gate:
                    self.gate.ready=self._previous_ready
                else:
                    self.gate.close()
            raise
        finally:
            approval_stack.close()

    @property
    def internal_active(self):
        return bool(getattr(self.local,"depth",0))

    @contextmanager
    def internal(self):
        with self.gate.lock:
            self.local.depth = getattr(self.local,"depth",0)+1
            try:
                yield
            finally:
                self.local.depth -= 1

    def require_ready(self):
        if not self.gate.ready or self.gate.closed:
            raise SyncStorageError("sync_recovery_required")

    def check_sql_boundary(self, method, args):
        if self.internal_active:
            return
        if method=="executescript":
            raise SyncStorageError("sync_script_requires_controlled_adapter")
        if method in {"execute","executemany"} and args and isinstance(args[0],str):
            sql=re.sub(r"^\s*(?:(?:--[^\n]*(?:\n|$)|/\*.*?\*/)\s*)*","",args[0],flags=re.S).strip()
            token=re.match(r"[A-Za-z_]+",sql)
            keyword=token[0].upper() if token else ""
            if keyword in {"COMMIT","END"}:
                raise SyncStorageError("sync_commit_requires_capture")

    @contextmanager
    def access(self):
        with self.gate.lock:
            if not self.internal_active:
                self.require_ready()
            yield

    def close(self):
        with self.internal():
            if hasattr(self,'source_units'):
                self.source_units.close()
            if hasattr(self,'settings_store'):
                self.settings_store.close()
            for partition,(raw,lock) in self._originals.items():
                db=self.databases[partition]
                db.sync_capture=None
                for row in raw.execute("SELECT name FROM sqlite_temp_master WHERE type='trigger' AND name LIKE 'sync_capture_%'").fetchall():
                    raw.execute('DROP TRIGGER "'+row[0]+'"')
                raw.execute("DROP TABLE IF EXISTS temp.sync_dirty")
                db.connection=raw;db._lock=lock
            self._originals.clear()
            if getattr(self.materials,"sync_capture",None) is self:
                self.materials.sync_capture=None
            self.materials.lock = self._material_lock
        from .sync_access import unregister_workspace
        if self._borrowed_gate:
            self.gate.ready=False
        else:
            unregister_workspace(self.gate)
            self.gate.close()

    def _install_triggers(self, partition, c):
        # managed_purge.compact uses MEMORY too. Switching temp_store after TEMP
        # objects exist destroys them, so establish the shared value up front.
        c.execute("PRAGMA temp_store=MEMORY")
        c.execute("CREATE TEMP TABLE sync_dirty (kind TEXT NOT NULL, object_id TEXT NOT NULL, PRIMARY KEY(kind,object_id))")
        def write_allowed():
            if not c.in_transaction or (not self.internal_active and partition not in getattr(self.local,"transactions",set())):
                raise SyncStorageError("sync_write_requires_transaction")
            return 1
        c.create_function("sync_write_allowed",0,write_allowed)
        if partition=="learning":
            definitions={"learning_task_material":("material", "{row}.id"),"learning_material_original":("material","{row}.version_id"),
                         "study_clock_period":("clock","{row}.id"),"study_clock_interval":("clock","{row}.period_id"),
                         "learning_coach_reminder_settings":("reminders","{row}.owner_id"),
                         "learning_event":("core","json_array({row}.owner_id,{row}.aggregate_type,{row}.aggregate_id)"),
                         "learning_standard_package":("standard","{row}.id"),
                         "learning_criterion_version":("standard","{row}.package_id")}
        else:
            definitions={"conversation":("conversation","{row}.id"),"ai_run":("answer","{row}.id"),
                         "sync_business_setting":("setting","json_array({row}.owner_id,{row}.family)")}
        from .sync_domain_capture import definitions as additional_definitions
        definitions.update(additional_definitions(partition))
        for table,(kind,identifier) in definitions.items():
            for action,row in (("INSERT","NEW"),("UPDATE","NEW"),("DELETE","OLD")):
                def mark(version):
                    ident=identifier.format(row=version)
                    # The outer statement's UPSERT conflict policy can override
                    # INSERT OR IGNORE inside a trigger. Avoid the collision
                    # altogether, including OLD==NEW and repeated row updates.
                    return f"INSERT INTO sync_dirty SELECT '{kind}',{ident} WHERE NOT EXISTS (SELECT 1 FROM sync_dirty WHERE kind='{kind}' AND object_id={ident});"
                old_dirty=mark('OLD') if action=='UPDATE' else ''
                c.execute(f"""CREATE TEMP TRIGGER sync_capture_{table}_{action} AFTER {action} ON main.{table}
                    BEGIN SELECT sync_write_allowed(); {mark(row)} {old_dirty} END""")
        if partition=="learning":
            for action,row in (("INSERT","NEW"),("UPDATE","NEW"),("DELETE","OLD")):
                key=f"json_array({row}.owner_id,'material_membership',{row}.material_id)"
                c.execute(f"""CREATE TEMP TRIGGER sync_capture_material_membership_{action} AFTER {action} ON main.learning_task_material
                    BEGIN SELECT sync_write_allowed(); INSERT INTO sync_dirty SELECT 'typed',{key}
                    WHERE NOT EXISTS (SELECT 1 FROM sync_dirty WHERE kind='typed' AND object_id={key}); END""")
        if partition=="main":
            for table,condition in (("message","request_message_id={row}.id OR response_message_id={row}.id"),("context_snapshot","context_snapshot_id={row}.id")):
                for action,row in (("INSERT","NEW"),("UPDATE","NEW"),("DELETE","OLD")):
                    c.execute(f"""CREATE TEMP TRIGGER sync_capture_{table}_{action} AFTER {action} ON main.{table}
                        BEGIN SELECT sync_write_allowed(); INSERT INTO sync_dirty SELECT 'answer',id FROM ai_run WHERE ({condition.format(row=row)}) AND NOT EXISTS (SELECT 1 FROM sync_dirty WHERE kind='answer' AND object_id=ai_run.id); END""")

    def _load_fences(self):
        self.fences=[]
        for path in {db.database_path for db in self.databases.values()}:
            for receipt in receipts(path):
                if receipt.get("kind")=="material":
                    self.fences.append(receipt)

    def check_revision(self, revision, owner, *, admission=False):
        purges=getattr(self,'purges',None)
        if purges is not None:
            purges.check_revision(revision,admission=admission)
        for fence in self.fences:
            if fence.get("owner") != owner:
                continue
            roots=set(fence.get("material_ids",[fence["object_id"]]))
            if any(r["kind"]=="material_root" and r["object_id"] in roots for r in revision["lineage"]):
                raise SyncStorageError("sync_content_purged")

    @contextmanager
    def purge_access(self):
        # MaterialService holds its existing lock; all connections share the
        # workspace lock, so the dual-store erase cannot expose its half-state.
        if not self.internal_active:
            self.require_ready()
        with self.internal():
            if any(db.fetchone('SELECT 1 FROM sync_transport_cache LIMIT 1') or db.fetchone('SELECT 1 FROM sync_transport_manifest LIMIT 1') for db in self.databases.values()):
                raise SyncStorageError('sync_pending_transport_purge_unimplemented')
            self.gate.ready=False
            try:
                yield
                self._load_fences()
                # Existing reports are the durable local cleanup coordinator.
                self.gate.ready=all(f.get("status")=="complete" for f in self.fences)
            except BaseException:
                self._load_fences()
                raise

    def recover_purges(self):
        from .material_purge import purge
        with self.internal():
            self.gate.ready=False
            self._load_fences()
            pending={(f["owner"],f["object_id"]) for f in self.fences if f.get("status")!="complete"}
            for owner,root in pending:
                purge(self.materials,{"id":owner},root)
            self._load_fences()
            if any(f.get("status")!="complete" for f in self.fences):
                raise SyncStorageError("sync_purge_recovery_incomplete")
            self.gate.ready=not self.databases['main'].fetchone("SELECT 1 FROM sync_receive_group WHERE state='applying' LIMIT 1")

    def logical_reference(self,kind,object_id,role,owner,*,skip=None,fact_event_id=None):
        from .sync_domain_links import reference
        return reference(self,kind,object_id,role,owner,skip=skip,fact_event_id=fact_event_id)

    def source_device(self,owner):
        if getattr(self.local,'baseline',False):
            return self.databases['main'].fetchone('SELECT device_id FROM local_identity WHERE id=?',(owner,))[0]
        return self.device

    def read_archive(self,rid):
        for store in self.stores.values():
            row=store.db.fetchone('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(rid,))
            if row:
                revision=parse(store.cipher.open(row[0]))
                payload=store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(revision['payload']['sha256'],))
                if payload:return parse(store.cipher.open(payload[0]))
        raise SyncStorageError('sync_history_unavailable')

    def _reference(self, partition, kind, object_id, role, owner):
        store=self.stores[partition]
        ids=store.heads(kind,object_id)
        if len(ids)!=1:
            raise SyncStorageError("sync_dependency_unavailable")
        rid=next(iter(ids))
        row=store.db.fetchone("SELECT revision_cipher FROM sync_revision WHERE revision_id=?",(rid,))
        source=parse(store.cipher.open(row[0]))
        mapped=store.db.fetchone("SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?",(kind,object_id))
        if mapped is None or mapped[0]!=owner:
            raise SyncStorageError("sync_reference_owner_mismatch")
        self.check_revision(source,owner)
        return dict(kind=kind,object_id=object_id,revision_id=rid,role=role),source["lineage"]

    def _record(self, partition, c, group, owner, kind, object_id, body, *, refs=(), lineage=(), blobs=(), at=None, schema_version=1, operation='put'):
        if operation not in {'put','resolve'}:raise SyncStorageError('sync_operation_unsupported')
        if owner not in self.owner_mapping:
            raise SyncStorageError("sync_owner_unmapped")
        store=self.stores[partition]
        previous_owner=c.execute("SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?",(kind,object_id)).fetchone()
        if previous_owner is not None and previous_owner[0]!=owner:
            raise SyncStorageError("sync_object_owner_changed")
        payload=encode({"owner_id":self.owner_mapping[owner],**body})
        descriptor=dict(sha256=hashlib.sha256(payload).hexdigest(),byte_length=len(payload),codec="json")
        parents=sorted(store.heads(kind,object_id))
        if getattr(self.local,'baseline',False) and at is None:
            at=self.databases['main'].fetchone('SELECT created_at FROM local_identity WHERE id=?',(owner,))[0]
        if operation=='resolve' and len(parents)<2:raise SyncStorageError('sync_conflict_resolution_required')
        revision=dict(workspace_id=self.workspace,kind=kind,object_id=object_id,schema_version=schema_version,parents=parents,operation=operation,payload=descriptor,
                      refs=list(refs),lineage=list(lineage),origin_device_id=self.source_device(owner),created_at=at)
        revision=normalize_revision(revision)
        from .sync_snapshot_selection import is_selection,checked_archive
        if is_selection(revision):checked_archive(self,revision,body,owner)
        self.check_revision(revision,owner)
        if hasattr(self,'purges'):self.purges.check_body(revision,body)
        if kind=='learning_evidence_stream' and schema_version==5 and body.get('basis_revision_ids'):
            from .sync_native_evidence_continuation import validate_continuation
            validate_continuation(self,c,revision,body)
        if len(parents)==1:
            old=parse(store.cipher.open(c.execute("SELECT revision_cipher FROM sync_revision WHERE revision_id=?",(parents[0],)).fetchone()[0]))
            if all(old[k]==revision[k] for k in ("payload","refs","lineage","operation")):
                return None
        elif len(parents)>1 and operation!='resolve':
            selected=c.execute('SELECT revision_id FROM sync_selected WHERE kind=? AND object_id=?',(kind,object_id)).fetchone()
            if selected:
                previous=c.execute('SELECT revision_cipher FROM sync_revision WHERE revision_id=?',(selected[0],)).fetchone()
                if previous:
                    old=parse(store.cipher.open(previous[0]))
                    if all(old[k]==revision[k] for k in ('payload','refs','lineage','operation')):
                        return None
            raise SyncStorageError('sync_conflict_resolution_required')
        change=store.change(Projection(kind,partition,revision,payload,{}),group,store.next_seq())
        store.capture(c,change,payload)
        rid=change["revision_id"]
        if kind in {'learning_stream','learning_evidence_stream'}:
            from .sync_history_store import event_archive
            event_archive(c,change['revision'],parse(payload))
        c.execute("INSERT INTO sync_selected VALUES (?,?,?) ON CONFLICT(kind,object_id) DO UPDATE SET revision_id=excluded.revision_id",(kind,object_id,rid))
        c.execute("INSERT OR IGNORE INTO sync_object_owner VALUES (?,?,?)",(kind,object_id,owner))
        for root in change["revision"]["lineage"]:
            c.execute("INSERT OR IGNORE INTO sync_lineage VALUES (?,?,?,?)",(rid,owner,root["kind"],root["object_id"]))
        required=[descriptor]
        for raw in [payload,*blobs]:
            sha=hashlib.sha256(raw).hexdigest()
            blob=dict(sha256=sha,byte_length=len(raw),codec="json" if raw is payload else "raw")
            c.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)",(sha,len(raw),blob["codec"],store.cipher.seal(raw)))
            c.execute("INSERT OR IGNORE INTO sync_payload_use VALUES (?,?,?,?,1)",(group,sha,rid,store.cipher.seal(encode(change["revision"]))))
            if raw is not payload:
                required.append(blob)
        if kind=='learning_evidence_stream' and schema_version==4:
            from .sync_evidence_redaction import index_continuation
            index_continuation(self,c,change['revision'],parse(payload))
        return change,required

    def capture(self, partition, c):
        dirty=[tuple(row) for row in c.execute("SELECT kind,object_id FROM temp.sync_dirty ORDER BY kind,object_id")]
        if not dirty:
            return
        group=str(uuid4());results=[]
        results=self._capture_pending(group,[(kind,identifier,partition) for kind,identifier in dirty])
        self._publish_captured(group,results)
        c.execute("DELETE FROM temp.sync_dirty")
        self.fault("before_capture_commit")
        return bool(results)

    def _publish_captured(self,group,results):
        if not results:
            return
        changes=[r[0] for r in results]
        required={encode(p):p for _,ps in results for p in ps}
        manifest=dict(workspace_id=self.workspace,group_id=group,members=[dict(position=dict(stream=dict(actor_id=ch['actor_id'],partition=ch['partition']),seq=ch['seq']),revision_id=ch['revision_id'],change_digest=_hash(b'nautilus/change/3\0',ch)) for ch in changes],required_payloads=list(required.values()))
        plan=dict(manifest=manifest,capture_only=True)
        for partition in {ch['partition'] for ch in changes}:
            store=self.stores[partition];c=store.db.connection
            c.execute("INSERT INTO sync_group VALUES (?,?,?,'published')",(group,_hash(b'nautilus/capture-group/3\0',plan),store.cipher.seal(encode(plan))))
            c.execute('UPDATE sync_journal SET published=1 WHERE group_id=?',(group,))
            c.execute('UPDATE sync_transport_notify SET generation=generation+1 WHERE singleton=1')

    def capture_work_unit(self,group):
        """Freeze a single cross-store manifest before either store commits."""
        dirty=[];results=[]
        for partition,db in self.databases.items():
            if not db.connection.in_transaction:
                raise SyncStorageError('sync_source_unit_transaction_required')
            dirty.extend((kind,identifier,partition) for kind,identifier in db.connection.execute('SELECT kind,object_id FROM temp.sync_dirty'))
        override=getattr(self.local,'capture_override',None)
        results=override(group) if override is not None else self._capture_pending(group,dirty)
        self._publish_captured(group,results)
        for db in self.databases.values():
            db.connection.execute('DELETE FROM temp.sync_dirty')
        self.fault('before_capture_commit')

    def _capture_pending(self,group,dirty):
        dirty=set(dirty)
        lc=self.databases['learning'].connection
        # A reading choice can point at a locally running answer. Publish it
        # together with that answer's terminal snapshot once it is portable.
        if lc.in_transaction:
            scopes=set()
            for kind,identifier,partition in list(dirty):
                if kind=='answer':
                    row=self.databases['main'].connection.execute('SELECT identity_id,conversation_id FROM ai_run WHERE id=?',(identifier,)).fetchone()
                    if row:scopes.add((row[0],'conversation',row[1]))
                elif kind=='typed':
                    key=parse(identifier.encode())
                    if key and key[1]=='question_discussion':scopes.add((key[0],'discussion',key[2]))
            for owner,scope_kind,scope_id in scopes:
                if lc.execute('SELECT 1 FROM learning_conversation_current_state WHERE owner_id=? AND kind=? AND scope_id=?',(owner,scope_kind,scope_id)).fetchone():
                    dirty.add(('typed',encode([owner,'reading_state',encode([scope_kind,scope_id]).decode()]).decode(),'learning'))
        for kind,identifier,partition in list(dirty):
            if partition=='main' and kind=='conversation' and not self.stores['main'].heads('conversation_identity',identifier):
                row=self.databases['main'].connection.execute('SELECT identity_id FROM conversation WHERE id=?',(identifier,)).fetchone()
                if row:dirty.add(('typed',encode([row[0],'conversation_identity',identifier]).decode(),'main'))
        # Immutable submission inputs precede the Core artifact that consumes
        # them; final verification snapshots may then refer back to the artifact.
        for kind,identifier,partition in list(dirty):
            if partition=='learning' and kind=='typed':
                key=parse(identifier.encode())
                if key and key[1]=='verification':
                    if not self.stores['learning'].heads('verification_identity',key[2]):
                        dirty.add(('typed',encode([key[0],'verification_identity',key[2]]).decode(),'learning'))
                    for submission, in lc.execute('SELECT id FROM learning_verification_submission WHERE owner_id=? AND verification_id=?',(key[0],key[2])):
                        dirty.add(('typed',encode([key[0],'verification_submission_source',submission]).decode(),'learning'))
        order={'conversation':0,'standard':1,'core':2,'material':3,'answer':4}
        pending=sorted(dirty,key=lambda value:(order.get(value[0],3),value))
        if getattr(self.local,'purge_capture',False):
            # Cleared projections travel as checked replacements of their
            # original history. Only newly appended immutable facts create
            # normal journal members during this dedicated purge command.
            pending=[value for value in pending if value[0]=='core' or
                value[0]=='typed' and (parse(value[1].encode()) or [None,None])[1]=='learning_evidence_stream']
        results=[]
        while pending:
            deferred=[];last_error=None;progress=False
            for kind,identifier,partition in pending:
                try:
                    result=getattr(self,'_capture_'+kind)(self.databases[partition].connection,group,identifier)
                except SyncStorageError as error:
                    if not str(error).endswith('dependency_unavailable'):
                        raise
                    deferred.append((kind,identifier,partition));last_error=error
                else:
                    progress=True
                    if result:results.append(result)
                    if kind=='core' and result and getattr(self.local,'baseline',False):
                        # Bootstrap each real event in causal order so typed
                        # submission identities can precede later Core facts.
                        deferred.append((kind,identifier,partition))
            if not progress:
                raise last_error
            pending=deferred
        return results

    def _capture_core(self,c,group,identifier):
        from .sync_learning_stream import capture_stream
        return capture_stream(self,c,group,identifier)

    def _capture_typed(self,c,group,identifier):
        from .sync_domain_capture import capture
        return capture(self,c,group,identifier)

    def _capture_standard(self,c,group,identifier):
        from .sync_learning_stream import capture_standard
        return capture_standard(self,c,group,identifier)

    def notify_commit(self):
        # Observers only schedule metadata exchange; failure cannot undo a commit.
        for callback in tuple(self.commit_listeners):
            try:callback()
            except Exception:pass

    def export_range(self, partition, first, last, *, actor=None):
        with self.access():
            cursor=self.stores[partition].db.fetchone('SELECT quarantined FROM sync_cursor WHERE actor_id=? AND partition=?',(actor or self.actor,partition))
            if cursor and cursor[0]:
                raise SyncStorageError('sync_receive_stream_quarantined')
            result=self.stores[partition].published_range(actor or self.actor,partition,first,last)
            for change in result:
                r=change["revision"]
                owner=self.databases[partition].fetchone("SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?",(r["kind"],r["object_id"]))
                if owner is None:
                    raise SyncStorageError("sync_owner_unmapped")
                self.check_revision(r,owner[0])
            return result

    def _capture_clock(self, c, group, object_id):
        from .sync_clock import capture
        return capture(self,c,group,object_id)

    def _capture_reminders(self, c, group, object_id):
        from .sync_reminders import capture
        return capture(self,c,group,object_id)

    def _capture_setting(self,c,group,object_id):
        return self.settings_store.capture(c,group,object_id)

    @staticmethod
    def _fields(row, names, excluded=()):
        row=dict(row)
        allowed=set(names.split())|set(excluded.split() if isinstance(excluded,str) else excluded)
        if set(row)!=allowed:
            raise SyncStorageError("sync_unclassified_row_field")
        return {name:row[name] for name in names.split()}

    def _capture_material(self, c, group, object_id):
        row=c.execute("SELECT * FROM learning_task_material WHERE id=?",(object_id,)).fetchone()
        if row is None:
            raise SyncStorageError("sync_material_delete_requires_purge")
        if row["purged_at"] is not None:
            if any(row[k] is not None for k in ("title","content","url")) or row["provenance_json"]!="{}":
                raise SyncStorageError("sync_write_to_purged_material")
            if not getattr(self.local,'baseline',False):return None
        from .sync_domain_capture import capture
        return capture(self,c,group,encode([row['owner_id'],'material_version',object_id]).decode())

    def _material_dependencies(self, snapshot, owner):
        scope=snapshot.get("source_scope") or {}
        if scope.get("purged"):
            raise SyncStorageError("sync_content_purged")
        ids=set(scope.get("version_ids",[]))|set(scope.get("image_version_ids",[]))|set(snapshot.get("attachment_version_ids",[]))
        ids.update(item.get("id") or item.get("version_id") for item in scope.get("materials",[]) if item.get("id") or item.get("version_id"))
        from .sync_snapshot_ext import history_dependencies
        ids.update(history_dependencies(snapshot)['material_version_ids'])
        refs=[];roots=[]
        for version in sorted(ids):
            ref,lineage=self._reference("learning","material_version",version,"content",owner)
            refs.append(ref);roots.extend(lineage);roots.append(dict(kind="material_version",object_id=version))
        # A declared material root without a concrete version is not a complete
        # body dependency and cannot be exported as an untraceable new object.
        known={r["object_id"] for r in roots if r["kind"]=="material_root"}
        if set(scope.get("material_ids",[]))-known:
            raise SyncStorageError("sync_source_version_missing")
        return refs,roots

    def _capture_conversation(self,c,group,object_id):
        row=c.execute('SELECT identity_id FROM conversation WHERE id=?',(object_id,)).fetchone()
        if row is None:raise SyncStorageError('sync_conversation_delete_unimplemented')
        from .sync_domain_capture import capture
        return capture(self,c,group,encode([row[0],'conversation',object_id]).decode())

    def _capture_answer(self,c,group,object_id):
        row=c.execute('SELECT identity_id,error_kind,config_snapshot_json FROM ai_run WHERE id=?',(object_id,)).fetchone()
        if row is None:raise SyncStorageError('sync_answer_delete_unimplemented')
        raw=json.loads(row['config_snapshot_json'])
        if not getattr(self.local,'baseline',False) and (row['error_kind']=='content_purged' or (raw.get('source_scope') or {}).get('purged')):
            return None
        from .sync_domain_capture import capture
        return capture(self,c,group,encode([row['identity_id'],'ordinary_answer',object_id]).decode())

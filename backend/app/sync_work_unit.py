"""Recoverable two-database work units for opt-in Sync V3 adapters.

Only deterministic local projections may be replayed. This is not a distributed
SQLite transaction. Host routes/background jobs/exports must all use this gate
before enabling the feature; current application startup does not enable it.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import threading
from contextlib import contextmanager
from pathlib import Path

from .sync_canonical import encode, parse, revision_id
from .sync_storage import Projection, ProjectionAdapter, SyncStorageError, SyncStore, _hash


class WorkspaceGate:
    """Lifetime cross-process writer ownership and in-process read/write gate."""
    def __init__(self, lock_path: Path):
        self.lock = threading.RLock()
        self.ready = False
        self.closed = False
        self._handles = {}
        self.add_path(lock_path)

    def add_path(self, lock_path: Path):
        """Hold each stable database lock once for this gate's lifetime."""
        lock_path = lock_path.expanduser().resolve()
        with self.lock:
            if self.closed:
                raise SyncStorageError("sync_workspace_closed")
            if lock_path in self._handles:
                return
            lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            handle = lock_path.open("a+b")
            try:
                os.chmod(lock_path, 0o600)
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    raise SyncStorageError("sync_workspace_already_open") from exc
            except BaseException:
                handle.close()
                raise
            self._handles[lock_path] = handle

    @contextmanager
    def access(self):
        with self.lock:
            if self.closed or not self.ready:
                raise SyncStorageError("sync_recovery_required")
            yield

    def close(self):
        with self.lock:
            self.ready = False
            self.closed = True
            for handle in self._handles.values():
                handle.close()
            self._handles.clear()


class WorkUnits:
    """Local-source coordinator. Incoming remote Changes need an apply path
    preserving their original actor/sequence; never feed them through commit().
    Acquire the host's stable workspace lock before installing/opening stores.
    """
    def __init__(self, stores: dict[str, SyncStore], gate: WorkspaceGate,
                 adapters: dict[str, ProjectionAdapter], *, fence_check, fault=None):
        if "main" not in stores or any(k != s.partition for k, s in stores.items()):
            raise SyncStorageError("sync_partitions_invalid")
        if len({s.workspace for s in stores.values()}) != 1:
            raise SyncStorageError("sync_workspace_mismatch")
        self.stores, self.main, self.gate, self.adapters = stores, stores["main"], gate, adapters
        self.fence_check = fence_check
        self.fault = fault or (lambda boundary: None)

    def _validate(self, p: Projection):
        if p.partition not in self.stores or p.adapter not in self.adapters:
            raise SyncStorageError("sync_adapter_missing")
        self.adapters[p.adapter].validate(p)
        # Mandatory local fence callback. It must fail closed on incomplete
        # lineage and applies both before prepare and on crash recovery.
        self.fence_check(p.revision)

    def _stage_payload(self, store, p, group_id):
        digest = p.revision["payload"]["sha256"]
        with store.db.transaction(immediate=True) as c:
            old = c.execute("SELECT content_cipher FROM sync_payload WHERE sha256=?", (digest,)).fetchone()
            if old is not None:
                if store.cipher.open(old[0]) != p.payload:
                    raise SyncStorageError("sync_payload_collision")
            else:
                c.execute("INSERT INTO sync_payload VALUES (?,?,?,?)", (digest, len(p.payload), p.revision["payload"]["codec"], store.cipher.seal(p.payload)))
            c.execute("INSERT OR IGNORE INTO sync_payload_use VALUES (?,?,?,?,0)",
                      (group_id, digest, revision_id(p.revision), store.cipher.seal(encode(p.revision))))

    def _validate_dependencies(self, entries):
        known = {e["change"]["revision_id"]:e["change"]["revision"] for e in entries}
        def find(rid):
            if rid not in known:
                for store in self.stores.values():
                    row = store.db.fetchone("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (rid,))
                    if row is not None:
                        known[rid] = parse(store.cipher.open(row[0]))
                        break
            if rid not in known:
                raise SyncStorageError("sync_dependency_missing")
            return known[rid]
        for entry in entries:
            r = entry["change"]["revision"]
            lineage = {(o["kind"],o["object_id"]) for o in r["lineage"]}
            for parent in r["parents"]:
                source = find(parent)
                if (source["kind"],source["object_id"]) != (r["kind"],r["object_id"]):
                    raise SyncStorageError("sync_parent_mismatch")
                if not {(o["kind"],o["object_id"]) for o in source["lineage"]} <= lineage:
                    raise SyncStorageError("sync_lineage_incomplete")
            for reference in r["refs"]:
                source = find(reference["revision_id"])
                if (source["kind"],source["object_id"]) != (reference["kind"],reference["object_id"]):
                    raise SyncStorageError("sync_reference_mismatch")
                if reference["role"] == "content":
                    required = {(source["kind"],source["object_id"])} | {(o["kind"],o["object_id"]) for o in source["lineage"]}
                    if not required <= lineage:
                        raise SyncStorageError("sync_lineage_incomplete")

    def commit(self, group_id: str, projections: list[Projection]):
        if not group_id or not projections:
            raise SyncStorageError("sync_group_empty")
        with self.gate.access():
            for p in projections:
                self._validate(p)
            # Retry IDs cannot quietly point at a different command. A caller
            # retries the immutable prepared command, not re-reads current heads.
            intent = [{"adapter":p.adapter,"partition":p.partition,"revision":p.revision,"data":p.data,
                       "payload_sha256":hashlib.sha256(p.payload).hexdigest()} for p in projections]
            intent_digest = _hash(b"nautilus/intent/3\0", intent)
            old = self.main.db.fetchone("SELECT plan_cipher,state FROM sync_group WHERE group_id=?", (group_id,))
            if old is not None:
                plan = parse(self.main.cipher.open(old[0]))
                if plan["intent_digest"] != intent_digest:
                    raise SyncStorageError("sync_group_collision")
                if old[1] == "published":
                    return plan["manifest"]
                raise SyncStorageError("sync_recovery_required")
            entries, next_seq = [], {k:s.next_seq() for k,s in self.stores.items()}
            for p in projections:
                store = self.stores[p.partition]
                change = store.change(p, group_id, next_seq[p.partition])
                next_seq[p.partition] += 1
                entries.append(dict(adapter=p.adapter, partition=p.partition, data=p.data, change=change))
            self._validate_dependencies(entries)
            payloads = {encode(p.revision["payload"]):p.revision["payload"] for p in projections}
            manifest = dict(workspace_id=self.main.workspace, group_id=group_id,
                            members=[dict(position=dict(stream=dict(actor_id=e["change"]["actor_id"],partition=e["partition"]),seq=e["change"]["seq"]),
                                          revision_id=e["change"]["revision_id"],change_digest=_hash(b"nautilus/change/3\0", e["change"])) for e in entries],
                            required_payloads=[payloads[k] for k in sorted(payloads)])
            plan = dict(group_id=group_id, intent_digest=intent_digest, entries=entries, manifest=manifest)
            plan_digest = _hash(b"nautilus/work-unit/3\0", plan)
            # Bytes are encrypted staging only; they are not published changes.
            try:
                for p in projections:
                    self._stage_payload(self.stores[p.partition], p, group_id)
                self.fault("payloads_staged")
                with self.main.db.transaction(immediate=True) as c:
                    c.execute("INSERT INTO sync_group VALUES (?,?,?,'planned')", (group_id, plan_digest, self.main.cipher.seal(encode(plan))))
                self.fault("plan_committed")
                self._apply(plan, plan_digest)
                return manifest
            except BaseException:
                self.gate.ready = False
                raise

    def _projection(self, entry):
        store = self.stores[entry["partition"]]
        revision = entry["change"]["revision"]
        row = store.db.fetchone("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],))
        if row is None:
            raise SyncStorageError("sync_payload_missing")
        return Projection(entry["adapter"], entry["partition"], revision, store.cipher.open(row[0]), entry["data"])

    def _apply(self, plan, digest):
        if _hash(b"nautilus/work-unit/3\0", plan) != digest:
            raise SyncStorageError("sync_plan_digest")
        # Validate the entire plan and all fences BEFORE applying any partition.
        prepared = [(entry, self._projection(entry)) for entry in plan["entries"]]
        for entry, p in prepared:
            self._validate(p)
            expected = self.stores[p.partition].change(p, plan["group_id"], entry["change"]["seq"])
            if expected != entry["change"]:
                raise SyncStorageError("sync_recovery_change_mismatch")
        self._validate_dependencies(plan["entries"])
        for partition in sorted({p.partition for _,p in prepared}):
            store = self.stores[partition]
            marker = store.db.fetchone("SELECT plan_digest FROM sync_apply_marker WHERE group_id=?", (plan["group_id"],))
            if marker is not None:
                if marker[0] != digest:
                    raise SyncStorageError("sync_group_collision")
                continue
            self.fault(f"before_{partition}_commit")
            with store.db.transaction(immediate=True) as c:
                for entry, p in prepared:
                    if p.partition == partition:
                        self.adapters[p.adapter].apply(c, p)
                        store.capture(c, entry["change"], p.payload)
                self.fault(f"inside_{partition}_transaction")
                c.execute("INSERT INTO sync_apply_marker VALUES (?,?)", (plan["group_id"], digest))
            self.fault(f"after_{partition}_commit")
        # Publishing is also recoverable. Readers/exports remain behind gate;
        # main coordinator state is the final publication authority.
        for partition in sorted({p.partition for _,p in prepared}):
            with self.stores[partition].db.transaction(immediate=True) as c:
                c.execute("UPDATE sync_journal SET published=1 WHERE group_id=?", (plan["group_id"],))
                c.execute("UPDATE sync_payload_use SET finalized=1 WHERE group_id=?", (plan["group_id"],))
            self.fault(f"published_{partition}")
        with self.main.db.transaction(immediate=True) as c:
            c.execute("UPDATE sync_group SET state='published' WHERE group_id=?", (plan["group_id"],))
        self.fault("group_published")

    def recover(self):
        with self.gate.lock:
            if self.gate.closed:
                raise SyncStorageError("sync_workspace_closed")
            self.gate.ready = False
            # Only incomplete staging is inspected, not all historical business
            # rows/payloads. Never delete bytes still held by another group.
            for store in self.stores.values():
                pending = store.db.fetchall("SELECT DISTINCT group_id FROM sync_payload_use WHERE finalized=0")
                for row in pending:
                    if self.main.db.fetchone("SELECT 1 FROM sync_group WHERE group_id=?", (row[0],)) is not None:
                        continue
                    with store.db.transaction(immediate=True) as c:
                        hashes = [r[0] for r in c.execute("SELECT sha256 FROM sync_payload_use WHERE group_id=?", (row[0],))]
                        c.execute("DELETE FROM sync_payload_use WHERE group_id=?", (row[0],))
                        for digest in hashes:
                            c.execute("DELETE FROM sync_payload WHERE sha256=? AND NOT EXISTS (SELECT 1 FROM sync_payload_use WHERE sha256=?)", (digest,digest))
            for row in self.main.db.fetchall("SELECT plan_digest,plan_cipher FROM sync_group WHERE state='planned' ORDER BY rowid"):
                plan = parse(self.main.cipher.open(row["plan_cipher"]))
                self._apply(plan, row["plan_digest"])
            self.gate.ready = True

    def export_range(self, partition, actor, first, last):
        with self.gate.access():
            changes = self.stores[partition].published_range(actor, partition, first, last)
            for change in changes:
                self.fence_check(change["revision"])
            return changes

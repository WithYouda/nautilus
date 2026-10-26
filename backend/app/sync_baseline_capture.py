"""Explicit enrollment of an approved, uncleared first source history.

Construction, durable recovery and deterministic revision metadata belong to
the host. Enrollment itself is one existing SourceUnits operation: scopes and
the resulting journal cannot become durable independently of each other.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
import re
import threading
from types import SimpleNamespace

from . import sync_baseline
from .sync_canonical import encode
from .sync_storage import SyncStorageError


def fail(reason):
    raise SyncStorageError("sync_baseline_" + reason)


def _approval(preview, confirmed_digest):
    if (type(preview) is not dict or type(confirmed_digest) is not str or
            re.fullmatch(r"[0-9a-f]{64}", confirmed_digest) is None or
            preview.get("digest") != confirmed_digest):
        fail("approval_required")


def _current(materials, workspace, device, mapping):
    runtime = getattr(materials, "sync_capture", None)
    with runtime.internal() if runtime is not None else nullcontext():
        source = materials
        if runtime is None and getattr(materials, "workspace_gate", None) is not None:
            # check() already retains the real gate, material and DB locks.
            # The startup gate is intentionally not public-ready yet.
            source = SimpleNamespace(conversations=materials.conversations, db=materials.db, lock=materials.lock)
        return sync_baseline.preview(source, workspace, device, mapping)


def _supported(current):
    if current.get("legacy_purge_blocked"):
        fail("cleared_history_unsupported")


def _fences(runtime, plan):
    targets=runtime.purges.ledger.members()['devices']
    return [dict(purge_id=value['purge_id'],workspace_id=runtime.workspace,
        initiator_device_id=value['source_device_id'],legacy_origin=True,
        target_roots=value['target_roots'],closure_rule_version=1,
        confirmed_scope_digest=value['confirmed_scope_digest'],target_devices=targets,
        created_at=value['created_at']) for value in plan['authorities']]


def recover_legacy_purges(runtime):
    """Recover committed baseline scopes before any ordinary export is allowed."""
    with runtime.internal():
        ids={row[0] for row in runtime.databases['main'].fetchall(
            "SELECT DISTINCT purge_id FROM sync_purge_scope WHERE purge_id LIKE 'legacy-sql-%'")}
        if not any(runtime.purges.ledger.get_fence(identifier) is None for identifier in ids):
            return
        from .sync_baseline_purges import prepare, activate
        runtime.gate.ready=False
        plan=prepare(runtime)
        if ids != {value['purge_id'] for value in plan['authorities']}:
            fail('legacy_recovery_changed')
        activate(runtime,plan,_fences(runtime,plan))


@dataclass
class _Checked:
    materials: object
    gate: object
    binding: bytes
    digest: str
    thread: int
    active: bool = True


@contextmanager
def check(materials, preview, confirmed_digest, *, workspace_id, device_id, owner_mapping, gate):
    """Check before construction while retaining every source writer lock.

    The host may construct/install its runtime and copy missing learning-store
    identity rows inside this context, then pass its ticket to enroll(). No
    business writes are authorized between this check and enrollment. A ticket
    is valid only on this thread while these locks remain held.
    """
    _approval(preview, confirmed_digest)
    binding = encode(sync_baseline._binding(workspace_id, device_id, owner_mapping))
    with ExitStack() as stack:
        stack.enter_context(gate.lock)
        if gate.closed:
            fail("workspace_closed")
        stack.enter_context(materials.lock)
        for db in (materials.conversations.database, materials.db):
            stack.enter_context(db._lock)
        current = _current(materials, workspace_id, device_id, owner_mapping)
        if current["digest"] != confirmed_digest:
            fail("stale")
        _supported(current)
        checked = _Checked(materials, gate, binding, confirmed_digest, threading.get_ident())
        try:
            yield checked
        finally:
            checked.active = False


def _checked(runtime, checked, confirmed_digest):
    if (type(checked) is not _Checked or not checked.active or checked.thread != threading.get_ident() or
            checked.materials is not runtime.materials or checked.gate is not runtime.gate or
            checked.digest != confirmed_digest or
            checked.binding != encode(sync_baseline._binding(runtime.workspace, runtime.device, runtime.owner_mapping))):
        fail("check_scope")


def enroll(runtime, preview, confirmed_digest, *, already_checked=None):
    """Capture approved first history using the host's installed adapters.

    Without a ticket the digest is recomputed under the writer gate. The check
    ticket is the explicit constructor-only exception for identity bootstrap;
    it never asserts that a changed post-constructor digest matched approval.
    Cleared history is refused on both paths, including its fresh inventory.
    """
    _approval(preview, confirmed_digest)
    with runtime.gate.lock:
        if runtime.gate.closed or runtime.internal_active or runtime.source_units.active:
            fail("operation_boundary")
        with runtime.internal():
            for db in runtime.databases.values():
                if db.connection.in_transaction:
                    fail("operation_boundary")
            if runtime.databases["main"].fetchone("SELECT 1 FROM sync_local_group WHERE state='planned' LIMIT 1"):
                fail("recovery_required")
            if runtime.databases["main"].fetchone("SELECT 1 FROM sync_receive_group WHERE state='applying' LIMIT 1"):
                fail("recovery_required")
            if any(fence.get("status") != "complete" for fence in getattr(runtime, "fences", [])):
                fail("recovery_required")
            current = _current(runtime.materials, runtime.workspace, runtime.device, runtime.owner_mapping)
            if already_checked is None:
                if current["digest"] != confirmed_digest:
                    fail("stale")
            else:
                _checked(runtime, already_checked, confirmed_digest)
            _supported(current)
            from .sync_baseline_purges import prepare, install_scope, activate
            purge_plan=prepare(runtime)
            if purge_plan['digest'] != current['legacy_purge_digest']:
                fail('stale')
            legacy_fences=_fences(runtime,purge_plan)
            keys = sync_baseline.capture_keys(runtime)
            before = {partition: db.fetchone("SELECT COUNT(*) FROM sync_journal")[0]
                      for partition, db in runtime.databases.items()}
        ready = runtime.gate.ready
        old_baseline = getattr(runtime.local, "baseline", False)
        completed=False
        try:
            # SourceUnits deliberately skips recording while internal_active.
            # Only this locked operation gets temporary public-ready access;
            # other threads remain outside the same retained writer gate.
            runtime.gate.ready = True
            runtime.local.baseline = True
            runtime.local.baseline_fences=legacy_fences
            with runtime.source_units.operation():
                install_scope(runtime,purge_plan)
                for partition, db in runtime.databases.items():
                    c = db.connection
                    scopes = set(sync_baseline.SCOPES[partition])
                    scopes.update({"display_profile", "conversation_identity"} if partition == "main" else
                                  {"verification_identity", "verification_submission_source"})
                    c.executemany("INSERT OR IGNORE INTO sync_capture_scope VALUES (?)", [(kind,) for kind in sorted(scopes)])
                for kind, identifier, partition in keys:
                    runtime.databases[partition].connection.execute(
                        "INSERT OR IGNORE INTO temp.sync_dirty VALUES (?,?)", (kind, identifier))
            runtime.gate.ready=False
            runtime.fault('baseline_sql_committed')
            with runtime.internal():
                activate(runtime,purge_plan,legacy_fences)
                runtime.purges.recover()
            completed=True
        finally:
            runtime.local.baseline = old_baseline
            if hasattr(runtime.local,'baseline_fences'):
                del runtime.local.baseline_fences
            runtime.gate.ready=bool(ready and completed)
        with runtime.internal():
            captured = {partition: db.fetchone("SELECT COUNT(*) FROM sync_journal")[0] - before[partition]
                        for partition, db in runtime.databases.items()}
        return dict(approved_digest=confirmed_digest, source_digest=current["digest"],
                    capture_keys=len(keys), captured_revisions=captured)

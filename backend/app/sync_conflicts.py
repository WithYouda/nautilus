"""Explicit selection for the implemented mutable snapshot aggregates.

Original revisions remain archived. This is deliberately not a Core event
branch merger and never invokes service commands, jobs or credential storage.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_storage import SyncStorageError


KINDS = frozenset({"learning_stream", "business_setting", "reading_state", "criterion_availability", "display_profile",
                   "dashboard_layout", "conversation", "material_membership", "reminder_preferences"})


def _fail(reason):
    raise SyncStorageError("sync_conflicts_" + reason)


def _identifier(value):
    if type(value) is not str or not value.strip():
        _fail("identity")


def _digest(value):
    if type(value) is not str or re.fullmatch("[0-9a-f]{64}", value) is None:
        _fail("revision_identity")


def _scope(runtime, identity, kind, object_id):
    from .sync_receive import adapter, partition_for

    if type(kind) is not str or kind not in KINDS:
        _fail("unsupported_kind")
    _identifier(object_id)
    if type(identity) is not dict or type(identity.get("id")) is not str:
        _fail("identity")
    owner = identity["id"]
    if owner not in runtime.owner_mapping:
        _fail("owner_unmapped")
    partition = partition_for(kind)
    c = runtime.databases[partition].connection
    mapping = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if mapping is None or mapping[0] != runtime.owner_mapping[owner]:
        _fail("owner_mapping")
    row = c.execute("SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?", (kind, object_id)).fetchone()
    if row is None:
        _fail("object_missing")
    if row[0] != owner:
        _fail("object_owner")
    return partition, owner, adapter(kind)


def _metadata(runtime, rid, owner):
    _digest(rid)
    for partition, store in runtime.stores.items():
        row = store.db.fetchone("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (rid,))
        if row is None:
            continue
        try:
            revision = normalize_revision(parse(store.cipher.open(row[0])))
        except (ValueError, TypeError, KeyError):
            _fail("revision_invalid")
        from .sync_receive import partition_for
        if (revision_id(revision) != rid or revision["workspace_id"] != runtime.workspace
                or partition_for(revision["kind"]) != partition):
            _fail("revision_invalid")
        mapped = store.db.fetchone("SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?",
                                  (revision["kind"], revision["object_id"]))
        if mapped is None or mapped[0] != owner:
            _fail("reference_owner")
        runtime.check_revision(revision, owner)
        return store, revision
    _fail("history_unavailable")


def _blob(store, descriptor):
    row = store.db.fetchone("SELECT byte_length,codec,content_cipher FROM sync_payload WHERE sha256=?", (descriptor["sha256"],))
    if row is None:
        _fail("payload_unavailable")
    raw = store.cipher.open(row[2])
    if (tuple(row[:2]) != (descriptor["byte_length"], descriptor["codec"])
            or len(raw) != descriptor["byte_length"] or hashlib.sha256(raw).hexdigest() != descriptor["sha256"]):
        _fail("payload_digest")
    return raw


def _references(runtime, module, revision, body, owner):
    from .sync_domain_links import represented
    from .sync_history_store import reference_lineage

    kind = revision["kind"]
    dependencies = module.dependencies(kind, body) if hasattr(module, "dependencies") else []
    own = set(module.represented_objects(kind, body)) if hasattr(module, "represented_objects") else {(kind, body["id"])}
    roots = set(module.lineage(kind, body)) if hasattr(module, "lineage") else set()
    references = []
    for ref in revision["refs"]:
        _, prior = _metadata(runtime, ref["revision_id"], owner)
        if (prior["kind"], prior["object_id"]) != (ref["kind"], ref["object_id"]):
            _fail("reference_mismatch")
        objects = represented(runtime, ref["revision_id"])
        references.append((ref, objects))
        if ref["role"] == "content":
            roots.add((ref['kind'],ref['object_id']))
            matched = [(logical, identifier) for logical, identifier, role in dependencies
                       if role == "content" and (logical, identifier) in objects]
            if not matched:
                roots.update((root["kind"], root["object_id"]) for root in prior["lineage"])
            for logical, identifier in matched:
                roots.update((root["kind"], root["object_id"]) for root in reference_lineage(runtime, logical, identifier, ref["revision_id"]))
    actual_roots = {(root["kind"], root["object_id"]) for root in revision["lineage"]}
    for logical, identifier, role in dependencies:
        if (logical, identifier) in own:
            continue
        if logical == "material_root":
            roots.add((logical, identifier))
        elif not any(ref["role"] == role and (logical, identifier) in objects for ref, objects in references):
            _fail("references_incomplete")
    if not roots <= actual_roots:
        _fail("lineage_incomplete")


def _version(runtime, module, kind, object_id, rid, owner):
    store, revision = _metadata(runtime, rid, owner)
    if (revision["kind"], revision["object_id"]) != (kind, object_id):
        _fail("head_mismatch")
    try:
        body = parse(_blob(store, revision["payload"]))
    except (ValueError, TypeError):
        _fail("payload_invalid")
    if type(body) is not dict or body.get("owner_id") != runtime.owner_mapping[owner]:
        _fail("payload_owner")
    from .sync_snapshot_selection import checked_archive
    actual, selected = checked_archive(runtime, revision, body, owner)
    _references(runtime, module, actual, selected, owner)
    for descriptor in module.required_blobs(actual, selected):
        _blob(store, descriptor)
    return dict(revision_id=rid, revision=revision, body=selected)


def _preview(runtime, identity, kind, object_id):
    partition, owner, module = _scope(runtime, identity, kind, object_id)
    store = runtime.stores[partition]
    heads = sorted(store.heads(kind, object_id))
    versions = [_version(runtime, module, kind, object_id, rid, owner) for rid in heads]
    selected = store.db.fetchone("SELECT revision_id FROM sync_selected WHERE kind=? AND object_id=?", (kind, object_id))
    return dict(kind=kind, object_id=object_id, partition=partition, heads=heads,
                selected=selected[0] if selected else None, versions=versions)


def preview(runtime, identity, kind, object_id):
    """Authorized, fixed archive versions; ordering never selects a winner."""
    with runtime.access():
        if kind=='learning_stream':
            from .sync_core_branches import preview as core_preview
            return core_preview(runtime,identity,object_id)
        return _preview(runtime, identity, kind, object_id)


def resolve(runtime, identity, kind, object_id, expected_heads, selected_head):
    """Select one complete snapshot and publish a recoverable resolve revision."""
    with runtime.access():
        if kind=='learning_stream':
            from .sync_core_branches import resolve as resolve_core
            return resolve_core(runtime,identity,object_id,expected_heads,selected_head)
        if (type(expected_heads) is not list or len(expected_heads) < 2
                or any(type(rid) is not str for rid in expected_heads)
                or len(set(expected_heads)) != len(expected_heads)):
            _fail("expected_heads")
        for rid in expected_heads:
            _digest(rid)
        _digest(selected_head)
        if selected_head not in expected_heads:
            _fail("selection")
        current = _preview(runtime, identity, kind, object_id)
        if set(current["heads"]) != set(expected_heads):
            _fail("heads_changed")
        source = next(version for version in current["versions"] if version["revision_id"] == selected_head)
        partition, owner, module = _scope(runtime, identity, kind, object_id)
        if (runtime.internal_active or runtime.source_units.active
                or getattr(runtime.local, "capture_override", None) is not None):
            _fail("operation_busy")
        body = dict(owner_id=runtime.owner_mapping[owner], id=object_id,
                    selection_schema=6, selected_revision_id=selected_head)
        applied_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        raw = encode(body)
        revision = normalize_revision(dict(workspace_id=runtime.workspace, kind=kind, object_id=object_id,
            schema_version=6, parents=sorted(expected_heads), operation="resolve", refs=[], lineage=[],
            payload=dict(codec="json", byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest()),
            origin_device_id=runtime.device, created_at=applied_at))
        module.validate_payload(revision, body)
        runtime.check_revision(revision, owner)
        if hasattr(runtime, "purges"):
            runtime.purges.check_body(revision, body)
        result = {}

        def capture(group):
            c = runtime.databases[partition].connection
            if runtime.stores[partition].heads(kind, object_id) != set(expected_heads):
                _fail("heads_changed")
            recorded = runtime._record(partition, c, group, owner, kind, object_id, body,
                refs=revision["refs"], lineage=revision["lineage"], at=applied_at,
                schema_version=revision["schema_version"], operation="resolve")
            if recorded is None or recorded[0]["revision_id"] != revision_id(revision):
                _fail("record_mismatch")
            result["revision_id"] = recorded[0]["revision_id"]
            return [recorded]

        runtime.local.capture_override = capture
        try:
            with runtime.source_units.operation():
                with runtime.databases[partition].transaction() as c:
                    from .sync_snapshot_selection import project
                    project(runtime, c, revision, body, owner)
        finally:
            del runtime.local.capture_override
        return dict(revision_id=result["revision_id"], preview=_preview(runtime, identity, kind, object_id))

"""Metadata selection of one real snapshot archive, without copying its facts."""
from __future__ import annotations

import hashlib
import re

from .sync_canonical import encode, normalize_revision, revision_id
from .sync_storage import SyncStorageError


def fail(reason):
    raise SyncStorageError("sync_snapshot_selection_" + reason)


def supported(kind):
    from .sync_conflicts import KINDS
    return kind != "learning_stream" and kind in KINDS


def is_selection(revision):
    return revision["schema_version"] == 6 and supported(revision["kind"])


def validate_payload(revision, body):
    revision = normalize_revision(revision)
    if (not is_selection(revision) or revision["operation"] != "resolve"
            or len(revision["parents"]) < 2 or revision["refs"] or revision["lineage"]):
        fail("schema")
    if (type(body) is not dict or set(body) != {"owner_id", "id", "selection_schema", "selected_revision_id"}
            or type(body["selection_schema"]) is not int or body["selection_schema"] != 6
            or type(body["owner_id"]) is not str or not body["owner_id"].strip()
            or body["id"] != revision["object_id"]
            or type(body["selected_revision_id"]) is not str
            or re.fullmatch("[0-9a-f]{64}", body["selected_revision_id"]) is None
            or body["selected_revision_id"] not in revision["parents"]):
        fail("selection")
    raw = encode(body)
    if revision["payload"] != dict(codec="json", byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest()):
        fail("payload_digest")


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def selected_archive(revision, body, lookup):
    """Follow only selected fixed pins; trusted erasure aliases retain scope."""
    revision = normalize_revision(revision)
    scope = revision["workspace_id"], revision["kind"], revision["object_id"], body.get("owner_id")
    seen = set()
    while is_selection(revision):
        validate_payload(revision, body)
        identifier = revision_id(revision)
        if identifier in seen:
            fail("cycle")
        seen.add(identifier)
        pin = body["selected_revision_id"]
        value = lookup(pin)
        if type(value) not in {tuple, list} or not 2 <= len(value) <= 4:
            fail("archive_unavailable")
        revision, body = value[:2]
        revision = normalize_revision(revision)
        if type(body) is not dict:
            fail("archive_body")
        alias = value[2] if len(value) >= 3 else None
        source = body.get("replaces", {}).get("revision_id") if revision["schema_version"] == 3 else None
        if (revision_id(revision) != pin and source != pin and not (alias is not None and alias == source)):
            fail("archive_pin")
        if (revision["workspace_id"], revision["kind"], revision["object_id"], body.get("owner_id")) != scope:
            fail("archive_scope")
    if revision_id(revision) in seen:
        fail("cycle")
    from .sync_receive import adapter
    adapter(revision["kind"]).validate_payload(revision, body)
    return revision, body


def checked_archive(runtime, revision, body, owner, lookup=None):
    from .sync_history_store import archive_lookup, replacement_proof, validate
    if runtime.owner_mapping.get(owner) != body.get("owner_id"):
        fail("owner")
    def stored(pin):
        value = archive_lookup(runtime, pin)
        from .sync_conflicts import _blob
        from .sync_receive import partition_for
        _blob(runtime.stores[partition_for(value[0]["kind"])], value[0]["payload"])
        return value
    actual, source = selected_archive(revision, body, lookup or stored)
    runtime.check_revision(actual, owner)
    runtime.purges.check_body(actual, source)
    if actual["schema_version"] == 3:
        validate(runtime, replacement_proof(runtime, actual, source, require_verified=lookup is None), source)
    return actual, source


def project(runtime, c, revision, body, owner, lookup=None):
    """Project the original validated parent in the caller's atomic work unit."""
    if not c.in_transaction:
        fail("transaction")
    actual, source = checked_archive(runtime, revision, body, owner, lookup)
    from .sync_receive import adapter, partition_for
    module = adapter(actual["kind"])
    if actual["schema_version"] == 3:
        from .sync_history_store import replacement_proof, project as project_safe
        proof = replacement_proof(runtime, actual, source)
        # The reading safe projector protects a later chosen successor. Here
        # the user explicitly selected this exact archive inside this unit.
        previous = c.execute("SELECT revision_id FROM sync_selected WHERE kind=? AND object_id=?",
                             (actual["kind"], actual["object_id"])).fetchone()
        c.execute("INSERT INTO sync_selected VALUES (?,?,?) ON CONFLICT(kind,object_id) DO UPDATE SET revision_id=excluded.revision_id",
                  (actual["kind"], actual["object_id"], revision_id(actual)))
        try:
            project_safe(runtime, c, proof, source, owner)
        finally:
            if previous:
                c.execute("UPDATE sync_selected SET revision_id=? WHERE kind=? AND object_id=?",
                          (previous[0], actual["kind"], actual["object_id"]))
            else:
                c.execute("DELETE FROM sync_selected WHERE kind=? AND object_id=?", (actual["kind"], actual["object_id"]))
        return
    store = runtime.stores[partition_for(actual["kind"])]
    from .sync_conflicts import _blob
    descriptors = {item["sha256"]: item for item in module.required_blobs(actual, source)}
    def read_blob(sha):
        if sha not in descriptors:
            fail("blob_not_declared")
        return _blob(store, descriptors[sha])
    if actual["schema_version"] == 5:
        from .sync_native_history import project as project_native
        project_native(runtime, c, actual, source, owner, read_blob)
        return
    options = {}
    if actual["kind"] == "business_setting":
        options["cipher"] = runtime.stores["main"].cipher
    elif actual["kind"] == "reminder_preferences":
        options["applied_at"] = revision["created_at"]
    module.project(c, actual, source, owner, read_blob, **options)


class _Adapter:
    """Leave ordinary adapters unchanged; recognize only this metadata schema."""
    def __init__(self, base):
        self.base = base

    def __getattr__(self, name):
        return getattr(self.base, name)

    def validate_payload(self, revision, body):
        return validate_payload(revision, body) if is_selection(revision) else self.base.validate_payload(revision, body)

    def required_blobs(self, revision, body):
        return required_blobs(revision, body) if is_selection(revision) else self.base.required_blobs(revision, body)

    def represented_objects(self, kind, body):
        if body.get("selection_schema") == 6 or not hasattr(self.base, "represented_objects"):
            return {(kind, body["id"])}
        return self.base.represented_objects(kind, body)

    def dependencies(self, kind, body):
        if body.get("selection_schema") == 6 or not hasattr(self.base, "dependencies"):
            return []
        return self.base.dependencies(kind, body)

    def lineage(self, kind, body):
        if body.get("selection_schema") == 6:
            return []
        return self.base.lineage(kind, body) if hasattr(self.base, "lineage") else []


def wrap(kind, module):
    return _Adapter(module) if supported(kind) and not isinstance(module, _Adapter) else module

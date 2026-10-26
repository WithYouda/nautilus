"""Append real evidence facts to one fixed native history archive.

The host selects a single parent, archives validated members and supplies the
workspace lock/SQL transaction. No current head, event replay or provider is
used here. Old retained envelopes never acquire an original source hash.
"""
from __future__ import annotations

from copy import deepcopy

from . import sync_baseline_evidence as native, sync_evidence as evidence
from .evidence_events import _event_hash
from .sync_canonical import normalize_revision, parse, revision_id
from .sync_storage import SyncStorageError


def fail(reason):
    raise SyncStorageError("sync_native_evidence_continuation_" + reason)


def _archive(runtime, c, identifier):
    evidence._sha(identifier)
    store = runtime.stores["learning"]
    row = c.execute("SELECT revision_cipher FROM sync_revision WHERE revision_id=?", (identifier,)).fetchone()
    if row is None:
        fail("archive_missing")
    revision = normalize_revision(parse(store.cipher.open(row[0])))
    if revision_id(revision) != identifier or revision["workspace_id"] != runtime.workspace:
        fail("archive_metadata")
    row = c.execute("SELECT content_cipher FROM sync_payload WHERE sha256=?", (revision["payload"]["sha256"],)).fetchone()
    if row is None:
        fail("archive_missing")
    body = parse(store.cipher.open(row[0]))
    if revision["schema_version"] == 1:
        evidence.validate_payload(revision, body)
    else:
        native.validate_fences(revision, body, runtime.purges.all_fences())
    return revision, body


def _basis(runtime, c, identifier, visited=None):
    visited = set() if visited is None else visited
    if identifier in visited or len(visited) >= 256:
        fail("basis_cycle")
    visited.add(identifier)
    revision, body = _archive(runtime, c, identifier)
    if revision["kind"] != "learning_evidence_stream":
        fail("basis_kind")
    if revision["schema_version"] == 3 and body.get("native_history") is True:
        source = body["replaces"]["revision_id"]
        row = c.execute("SELECT replacement_revision_id,verified FROM sync_evidence_history_replacement WHERE source_revision_id=?", (source,)).fetchone()
        if row is None or row[0] != identifier or row[1] != 1:
            fail("basis_unverified")
    elif revision["schema_version"] != 5:
        fail("basis_schema")
    value = native.inner(body)
    if revision["schema_version"] == 5 and "basis_revision_ids" in value:
        _, _, parent = _basis(runtime, c, value["basis_revision_ids"][0], visited)
        _extension(value, parent)
    return revision, body, value


def basis_body(runtime, c, identifier):
    """Return the native inner body of an exact, verified archive pin."""
    return _basis(runtime, c, identifier)[2]


def _extension(body, basis):
    if any(body[key] != basis[key] for key in ("owner_id", "id", "source_kind", "evidence_schema", "baseline_fences", "private_dispositions", "claim_dispositions")):
        fail("basis_disposition_changed")
    source, previous = body["source_body"], basis["source_body"]
    if any(source[key] != previous[key] for key in ("owner_id", "id", "aggregate_type", "aggregate_id")):
        fail("basis_object")
    old = previous["events"]
    if source["events"][:len(old)] != old:
        fail("basis_events_changed")
    for envelope in source["events"][len(old):]:
        if set(envelope) != native.KNOWN_ENVELOPE:
            fail("new_event_original_required")
        evidence._event(envelope)
    for field, key in (("private_content", "event_id"),):
        incoming = {item[key]: item for item in source[field]}
        if any(incoming.get(item[key]) != item for item in previous[field]):
            fail("basis_private_changed")
    for field in ("claim_sources", "batch_sources"):
        incoming = {item["id"]: item for item in body[field]}
        if any(incoming.get(item["id"]) != item for item in basis[field]):
            fail("basis_source_changed")
    if {key: value for key, value in body.items() if key != "basis_revision_ids"} == {key: value for key, value in basis.items() if key != "basis_revision_ids"}:
        fail("no_new_facts")


def _local(runtime, c, owner, body, *, require_all=False):
    native._source_owner(c, owner, body["owner_id"])
    chains = {}
    for envelope in body["source_body"]["events"]:
        event = envelope["event"]
        local = event | dict(owner_id=owner, previous_hash=chains.get(event["aggregate_id"]))
        local["event_hash"] = _event_hash(local)
        saved = evidence._row(c, "SELECT * FROM learning_evidence_event WHERE id=?", (event["id"],))
        if saved is None and require_all or saved is not None and saved != local:
            fail("local_event_mismatch")
        chains[event["aggregate_id"]] = local["event_hash"]
    disposed = {item["event_id"]: item for item in body["private_dispositions"]}
    content = {item["event_id"]: item for item in body["source_body"]["private_content"]}
    for envelope in body["source_body"]["events"]:
        event = envelope["event"]
        if event["schema_version"] != 2:
            continue
        saved = evidence._row(c, "SELECT * FROM learning_evidence_private_content WHERE event_id=?", (event["id"],))
        if saved is None:
            if require_all:
                fail("local_private_missing")
            continue
        item = disposed.get(event["id"])
        expected = dict(event_id=event["id"], owner_id=owner, claim_ids=item["claim_ids"] if item else content[event["id"]]["claim_ids"],
            content=None if item else content[event["id"]]["content"], purged_at=item["purged_at"] if item else None)
        if saved != evidence._wire_values(expected):
            fail("local_private_changed")


def validate_continuation(runtime, c, revision, body):
    """Validate one parent and immutable prefix; SQL is read-only here."""
    revision = normalize_revision(revision)
    known = native.validate_fences(revision, body, runtime.purges.all_fences())
    if (revision["workspace_id"] != runtime.workspace or revision["schema_version"] != 5
            or body.get("source_kind") != "learning_evidence_stream" or len(body.get("basis_revision_ids", [])) != 1
            or revision["parents"] != body["basis_revision_ids"]):
        fail("basis_parent")
    _, _, previous = _basis(runtime, c, body["basis_revision_ids"][0])
    _extension(body, previous)
    aliases = {"artifact": "learning_artifact"}
    roots = {(aliases.get(root["kind"], root["kind"]), root["object_id"]) for fence in known.values() for root in fence["target_roots"]}
    if roots & {(aliases.get(root["kind"], root["kind"]), root["object_id"]) for root in revision["lineage"]}:
        fail("lineage_fenced")
    owners = [row[0] for row in c.execute("SELECT local_owner FROM sync_owner_map WHERE workspace_owner=?", (body["owner_id"],))]
    if len(owners) != 1 or runtime.owner_mapping.get(owners[0]) != body["owner_id"]:
        fail("owner_mismatch")
    _local(runtime, c, owners[0], body)
    return revision, body


def _rows(c, owner, identifier):
    key = parse(identifier.encode())
    if type(key) is not list or len(key) not in {2, 3}:
        fail("object_identity")
    if key[0] == "state" and len(key) == 3:
        where, args = "aggregate_type='state' AND json_extract(payload_json,'$.criterion_id')=? AND json_extract(payload_json,'$.dimension_id')=?", tuple(key[1:])
    elif key[0] in {"claim", "review", "follow_up"} and len(key) == 2:
        where, args = "aggregate_type=? AND aggregate_id=?", tuple(key)
    else:
        fail("object_identity")
    native._columns(c, "learning_evidence_event", set(evidence._EVENT) | {"event_hash"})
    rows = evidence._rows(c, "SELECT * FROM learning_evidence_event WHERE " + where + " ORDER BY rowid", args)
    if not rows or any(row["owner_id"] != owner for row in rows):
        fail("local_events_missing")
    return key, rows


def _sources(c, owner, value, basis):
    source = value["source_body"]
    references = set()
    batches = {row["id"]: deepcopy(row) for row in basis["batch_sources"]}
    for envelope in source["events"]:
        event = envelope["event"]; payload = evidence._json(event["payload_json"])
        references.update(native._claims(event, payload))
        if event["event_type"] == "review.recorded":
            for row in evidence._read(c, "learning_batch_review_action", evidence._BATCH, "owner_id=?", (owner,)):
                if payload["claim_id"] in row["claim_ids"] and payload["request_key"] == row["request_key"] + ":" + payload["claim_id"]:
                    batches[row["id"]] = {key: row[key] for key in native.BATCH_SOURCE}
    for row in source["private_content"]:
        references.update(row["claim_ids"])
    for item in value["private_dispositions"]:
        references.update(item["claim_ids"])
    for row in batches.values():
        references.update(row["claim_ids"])
    for row in source["projection"].get("replacements", []):
        references.update((row["superseded_claim_id"], row["replacement_claim_id"]))
    for row in source["projection"].get("revisit_items", []):
        if row["claim_id"]:
            references.add(row["claim_id"])
    value["batch_sources"] = [batches[key] for key in sorted(batches)]
    value["claim_sources"] = []
    for identifier in sorted(references):
        rows = evidence._read(c, "learning_evidence_claim", evidence._CLAIM, "owner_id=? AND id=?", (owner, identifier))
        if len(rows) != 1:
            fail("claim_source_missing")
        value["claim_sources"].append({key: rows[0][key] for key in native.CLAIM_SOURCE})


def snapshot(runtime, c, owner, identifier, basis_revision, basis_body):
    """Return None for no change, otherwise schema5 with one explicit basis."""
    parent_id = revision_id(basis_revision)
    parent, archived, previous = _basis(runtime, c, parent_id)
    if parent != basis_revision or archived != basis_body or parent["object_id"] != identifier:
        fail("basis_archive_mismatch")
    if runtime.owner_mapping.get(owner) != previous["owner_id"]:
        fail("owner_mismatch")
    key, rows = _rows(c, owner, identifier)
    old = {item["event"]["id"]: item for item in previous["source_body"]["events"]}
    if not old.keys() <= {row["id"] for row in rows}:
        fail("basis_events_missing")
    value = deepcopy(previous)
    value["basis_revision_ids"] = [parent_id]
    source = value["source_body"]
    source["events"], source["private_content"] = [], []
    prior, hashes = {}, {}
    for row in rows:
        aggregate = row["aggregate_id"]
        if row["event_hash"] != _event_hash(row) or row["previous_hash"] != hashes.get(aggregate):
            fail("local_event_mismatch")
        if row["id"] in old:
            envelope = deepcopy(old[row["id"]])
        else:
            origin = evidence._row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (row["id"],))
            if origin:
                _, archived_body = _archive(runtime, c, origin["revision_id"])
                archived_source = native.inner(archived_body).get("source_body", native.inner(archived_body))
                envelope = next((item for item in archived_source["events"] if item["event"]["id"] == row["id"]), None)
                if envelope is None or set(envelope) != native.KNOWN_ENVELOPE or envelope["source_event_hash"] != origin["source_event_hash"] or row["event_hash"] != origin["local_event_hash"]:
                    fail("event_origin_mismatch")
            else:
                device = runtime.source_device(owner) if callable(getattr(runtime, "source_device", None)) else runtime.device
                envelope = dict(event={field: row[field] for field in evidence._EVENT}, source_event_hash=row["event_hash"],
                    source_device_id=device, previous_event_id=prior.get(aggregate))
                envelope["portable_event_digest"] = evidence.portable_event_digest(envelope)
            evidence._event(envelope)
        if envelope["previous_event_id"] != prior.get(aggregate):
            fail("basis_chain")
        source["events"].append(deepcopy(envelope))
        prior[aggregate], hashes[aggregate] = row["id"], row["event_hash"]
        if row["schema_version"] == 2 and not any(item["event_id"] == row["id"] for item in value["private_dispositions"]):
            private = evidence._row(c, "SELECT * FROM learning_evidence_private_content WHERE owner_id=? AND event_id=?", (owner, row["id"]))
            if private is None or private["purged_at"] is not None or private["content_json"] is None:
                fail("reclear_required")
            source["private_content"].append(dict(event_id=row["id"], claim_ids=evidence._json(private["claim_ids_json"]), content=evidence._json(private["content_json"])))
    source["projection"] = evidence._stream_projection(c, owner, source["aggregate_type"], source["aggregate_id"], key)
    _sources(c, owner, value, previous)
    native.validate_body(value)
    _local(runtime, c, owner, value, require_all=True)
    native._authority(value, native._fences(runtime.purges.all_fences(), runtime.workspace))
    native._relations(c, owner, value)
    if {key: item for key, item in value.items() if key != "basis_revision_ids"} == {key: item for key, item in previous.items() if key != "basis_revision_ids"}:
        return None
    _extension(value, previous)
    return value


def outcome_snapshot(runtime, c, owner, kind, identifier, basis_revision, basis_body):
    """Closed native outcomes produce no duplicate put and invent no history."""
    parent, archived = _archive(runtime, c, revision_id(basis_revision))
    if parent != basis_revision or archived != basis_body or parent["kind"] != kind or parent["object_id"] != identifier or kind not in native.outcome.KINDS:
        fail("basis_archive_mismatch")
    if parent["schema_version"] == 3 and archived.get("native_history") is True:
        row = c.execute("SELECT replacement_revision_id,verified FROM sync_object_replacement WHERE source_revision_id=?", (archived["replaces"]["revision_id"],)).fetchone()
        if row is None or row[0] != revision_id(parent) or row[1] != 1:
            fail("basis_unverified")
    elif parent["schema_version"] != 5:
        fail("basis_schema")
    previous = native.inner(archived)
    if runtime.owner_mapping.get(owner) != previous["owner_id"]:
        fail("owner_mismatch")
    native._source_owner(c, owner, previous["owner_id"])
    source = native._read_outcome(c, owner, kind, identifier, previous["owner_id"])
    if source != previous["source_body"]:
        fail("outcome_changed")
    return None

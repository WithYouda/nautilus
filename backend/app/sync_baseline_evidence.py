"""Native first archives of evidence/outcome facts already erased before Sync.

Only retained SQL is exported. In particular an eraser-rebuilt evidence hash is
named retained_event_hash; no pre-erasure hash or imaginary Revision is created.
The caller supplies authenticated fixed refs and installs the fences first.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib

from . import sync_evidence as evidence, sync_evidence_redaction as safe, sync_outcome_redaction as outcome
from .evidence_events import _event_hash
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_event_ext import _instant
from .sync_history_redaction import _fences
from .sync_storage import SyncStorageError


KINDS = frozenset({safe.KIND, *outcome.KINDS})
PARTITION = "learning"
SCHEMA_VERSION = 5
FIELDS = {"owner_id", "id", "evidence_schema", "source_kind", "source_body", "baseline_fences",
          "private_dispositions", "claim_dispositions", "claim_sources", "batch_sources"}
CLAIM_SOURCE = {key: evidence._CLAIM[key] for key in
                ("id", "artifact_id", "content_version", "fact_event_id", "criterion_id", "dimension_id", "analysis_run_id")}
BATCH_SOURCE = {key: evidence._BATCH[key] for key in ("id", "request_key", "claim_ids")}
ENVELOPE = {"event", "retained_event_hash", "retained_device_id", "previous_event_id", "original_metadata_missing"}
KNOWN_ENVELOPE = {"event", "source_event_hash", "source_device_id", "previous_event_id", "portable_event_digest"}
OUTCOME_MASKS = deepcopy(outcome.MASKS)
OUTCOME_MASKS["learning_completion_review"].pop("reason")
OUTCOME_MASKS["learning_delayed_follow_up"].update(due_at=None, timezone=None, arranged_at=None, started_at=None)
OUTCOME_MASKS["learning_delayed_view"] = dict(provided_at=None, displayed_at=None, after_arranging=None)
UNAVAILABLE = {table: sorted(fields) for table, fields in OUTCOME_MASKS.items()}
UNAVAILABLE["learning_completion_review"] += ["finished_at", "reason", "status"]
UNAVAILABLE["learning_delayed_follow_up"] += ["status"]
UNAVAILABLE["learning_delayed_attempt"] = sorted(outcome.SUBMISSION_PRIVATE | {"check_status"})
UNAVAILABLE = {table: sorted(set(fields)) for table, fields in UNAVAILABLE.items()}
PROJECTIONS = {"claim": ("learning_evidence_claim", evidence._CLAIM), "replacements": ("learning_claim_replacement", evidence._REPLACEMENT),
    "revisit_items": ("learning_revisit_item", evidence._REVISIT), "reviews": ("learning_review_action", evidence._REVIEW),
    "batches": ("learning_batch_review_action", evidence._BATCH), "follow_up": ("learning_evidence_follow_up", evidence._FOLLOW),
    "current": ("learning_derived_state", evidence._STATE), "history": ("learning_derived_state_history", evidence._STATE)}


def fail(reason):
    raise SyncStorageError("sync_baseline_evidence_" + reason)


def _exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        fail("fields")


def inner(body):
    if type(body) is dict and body.get("native_history") is True:
        from .sync_native_redaction import inner as native_inner
        return native_inner(body)
    return body


def _unique(rows, field="id"):
    if type(rows) is not list or len({row[field] for row in rows}) != len(rows):
        fail("duplicate_identity")


def _outcome_records(kind, source):
    _exact(source, {"owner_id", "id", "state"} | ({"reviews"} if kind == "learning_completion" else {"attempts", "views"}))
    specs = {kind: evidence._COMPLETION if kind == "learning_completion" else evidence._DELAYED}
    result = {(kind, source["id"]): (source["state"], specs[kind])}
    collections = {"reviews": ("learning_completion_review", evidence._COMPLETION_REVIEW)} if kind == "learning_completion" else {
        "attempts": ("learning_delayed_attempt", evidence._DELAY_ATTEMPT | {"purged_at": evidence.NS, "retained_revision": evidence._i}),
        "views": ("learning_delayed_view", evidence._VIEW)}
    for name, (table, fields) in collections.items():
        _unique(source[name])
        for row in source[name]:
            result[table, row["id"]] = row, fields
    for row, fields in result.values():
        _exact(row, fields)
    return result


def _outcome_dispositions(body, fences=None):
    result = {}
    for item in body["private_dispositions"]:
        _exact(item, outcome.DISPOSITION_FIELDS | {"body_missing", "unavailable_fields"})
        _exact(item["key"], {"id"})
        key = item["source_table"], item["key"]["id"]
        outcome.endpoint(*key); evidence._id(item["purge_id"]); _instant(item["purged_at"])
        if item["body_missing"] is not True or item["fields"] != sorted(OUTCOME_MASKS[key[0]]) or item["unavailable_fields"] != UNAVAILABLE[key[0]]:
            fail("missing_body_marker")
        if key in result:
            fail("disposition_collision")
        if fences is not None:
            if item["purge_id"] not in fences:
                fail("fence_required")
            outcome._path(item["lineage_path"], *key, fences[item["purge_id"]])
            if item["purged_at"] != fences[item["purge_id"]]["created_at"]:
                fail("disposition_time")
        elif type(item["lineage_path"]) is not list or not item["lineage_path"] or item["lineage_path"][-1] != outcome.endpoint(*key):
            fail("path")
        result[key] = item
    return result


def _validate_outcome(body):
    kind, source = body["source_kind"], body["source_body"]
    if body["claim_sources"] or body["batch_sources"] or body["claim_dispositions"]:
        fail("fields")
    disposed, records = _outcome_dispositions(body), _outcome_records(kind, source)
    if disposed.keys() != records.keys():
        fail("incomplete_closure")
    for key, (row, fields) in records.items():
        item = disposed[key]
        checks = dict(fields)
        for field, value in OUTCOME_MASKS[key[0]].items():
            if field == "submission":
                checks[field] = lambda value: None if value is None else evidence._shape({name:
                    outcome._null if name in outcome.SUBMISSION_PRIVATE else check for name, check in evidence._DELAY_SUBMISSION.items()})(value)
            else:
                checks[field] = outcome._null
        if key[0] == "learning_delayed_follow_up":
            checks["status"] = evidence._enum("purged")
        evidence._shape(checks)(row)
        if "purged_at" in row and row["purged_at"] != item["purged_at"]:
            fail("retained_tombstone")
        if key[0] == "learning_completion_review" and (row["status"] != "failed" or row["reason"] != "completion_content_deleted"):
            fail("retained_tombstone")
        if key[0] == "learning_delayed_attempt" and row["submission"] is not None and row["submission"]["check_status"] != "not_checked":
            fail("retained_tombstone")
        if key[0] == "learning_delayed_attempt" and (row["retained_revision"] < 0 or row["submission"] is not None and row["retained_revision"] != row["submission"]["revision"]):
            fail("submission_revision")
    if kind == "learning_completion":
        if any(row["completion_id"] != body["id"] for row in source["reviews"]):
            fail("relationship")
    else:
        attempts, phases = {row["id"] for row in source["attempts"]}, set()
        for row in source["attempts"]:
            if row["follow_up_id"] != body["id"] or row["phase"] in phases or row["draft_omitted"] != (row["submission"] is None):
                fail("relationship")
            phases.add(row["phase"])
        if any(row["follow_up_id"] != body["id"] or row["attempt_id"] not in attempts for row in source["views"]):
            fail("relationship")


def _claims(event, payload):
    return set(safe.event_claim_ids(event, payload)) | set(payload.get("participating_claim_ids", [])) | set(payload.get("excluded_claim_ids", []))


def _stream_dispositions(body, fences=None):
    events, claims = {}, {}
    for name, dest, fields, field, category in (("private_dispositions", events, safe.PRIVATE_FIELDS, "event_id", "event"),
            ("claim_dispositions", claims, safe.CLAIM_FIELDS, "claim_id", "claim")):
        for item in body[name]:
            _exact(item, fields | {"body_missing"})
            if item["body_missing"] is not True or item[field] in dest:
                fail("missing_body_marker")
            evidence._id(item[field]); evidence._id(item["purge_id"]); _instant(item["purged_at"])
            if category == "event":
                safe.ids(item["claim_ids"]); safe.ids(item["fields"]); evidence._b(item["private_content"])
                if not item["claim_ids"] or not set(item["fields"]) <= safe.PLACEHOLDERS.keys():
                    fail("mask")
            if fences is not None:
                if item["purge_id"] not in fences:
                    fail("fence_required")
                safe.path(item["lineage_path"], category, item[field], fences[item["purge_id"]])
                if item["purged_at"] != fences[item["purge_id"]]["created_at"] and not fences[item["purge_id"]].get('legacy_origin'):
                    fail("disposition_time")
            elif type(item["lineage_path"]) is not list or not item["lineage_path"] or item["lineage_path"][-1] != safe.endpoint(category, item[field]):
                fail("path")
            dest[item[field]] = item
    return events, claims


def _validate_stream(body, *, view=False):
    source = body["source_body"]
    _exact(source, safe.BASE_FIELDS)
    kind, identifier = source["aggregate_type"], source["aggregate_id"]
    evidence._enum("claim", "review", "follow_up", "state")(kind)
    dimension = parse(identifier.encode()) if kind == "state" else None
    if kind == "state" and (type(dimension) is not list or len(dimension) != 2):
        fail("object_identity")
    if source["id"] != (evidence.stream_id(kind, *dimension) if kind == "state" else evidence.stream_id(kind, identifier)):
        fail("object_identity")
    events, claims = _stream_dispositions(body)
    _unique(body["claim_sources"]); _unique(body["batch_sources"])
    for row in body["claim_sources"]:
        evidence._shape(CLAIM_SOURCE)(row)
    for row in body["batch_sources"]:
        evidence._shape(BATCH_SOURCE)(row)
        if not row["claim_ids"] or len(set(row["claim_ids"])) != len(row["claim_ids"]):
            fail("batch_source_relationship")
    sources = {row["id"]: row for row in body["claim_sources"]}
    if claims.keys() - sources.keys():
        fail("claim_source_missing")
    if not source["events"]:
        fail("events_missing")
    private = {row["event_id"]: row for row in source["private_content"]}
    _unique(source["private_content"], "event_id")
    facts, chains, used = {}, {}, set()
    if "basis_revision_ids" not in body and not view and len({item["event"]["owner_id"] for item in source["events"]}) != 1:
        fail("event_identity")
    for envelope in source["events"]:
        event = envelope["event"]
        evidence._shape(evidence._EVENT)(event)
        if set(envelope) == ENVELOPE:
            evidence._id(envelope["retained_device_id"]); evidence._sha(envelope["retained_event_hash"]); evidence.NS(envelope["previous_event_id"])
            if envelope["original_metadata_missing"] is not True or _event_hash(event) != envelope["retained_event_hash"]:
                fail("retained_event_integrity")
        elif set(envelope) == KNOWN_ENVELOPE:
            evidence._event(envelope)
        elif set(envelope) == safe.ENVELOPE_FIELDS and event["id"] in events:
            safe.safe_event(envelope, events[event["id"]])
        else:
            fail("event_envelope")
        if event["id"] in facts or event["event_type"] not in evidence._EVENT_PAYLOADS or evidence._EVENT_AGGREGATE[event["event_type"]] != kind or event["aggregate_type"] != kind:
            fail("event_identity")
        payload = evidence._json(event["payload_json"])
        fields, optional = evidence._EVENT_PAYLOADS[event["event_type"]]
        evidence._shape(fields | {"private_content_hash": evidence._sha}, optional=optional | {"private_content_hash"})(payload)
        expected_id = payload["superseded_claim_id"] if event["event_type"] == "claim.replaced" else payload["id"]
        if event["aggregate_id"] != expected_id or (kind != "state" and event["aggregate_id"] != identifier) or (kind == "state" and [payload["criterion_id"], payload["dimension_id"]] != dimension):
            fail("event_identity")
        prior = chains.get(event["aggregate_id"])
        if (event["event_version"] != (prior["event"]["event_version"] + 1 if prior else 1)
                or envelope["previous_event_id"] != (prior["event"]["id"] if prior else None)
                or prior is None and event["previous_hash"] is not None):
            fail("event_chain")
        # Owner mapping changes a local hash. Original hash strings are only
        # comparable when both records retain the same source owner/device.
        device = envelope.get("retained_device_id", envelope.get("source_device_id"))
        prior_device = prior.get("retained_device_id", prior.get("source_device_id")) if prior else None
        if prior and event["owner_id"] == prior["event"]["owner_id"] and device == prior_device:
            digest = prior.get("retained_event_hash", prior.get("source_event_hash"))
            masked_basis = (view or "basis_revision_ids" in body) and (event["id"] in events or prior["event"]["id"] in events)
            if event["previous_hash"] != digest and not masked_basis:
                fail("event_chain")
        refs = _claims(event, payload); used.update(refs)
        item = events.get(event["id"])
        if item:
            associated = set(item["claim_ids"])
            batch_associations = [set(row["claim_ids"]) for row in body["batch_sources"] if event["event_type"] == "review.recorded"
                and payload["claim_id"] in row["claim_ids"] and payload["request_key"] == row["request_key"] + ":" + payload["claim_id"]]
            if associated != refs and associated not in batch_associations:
                fail("private_claim_relationship")
            if (item["fields"] != sorted(payload.keys() & safe.PLACEHOLDERS.keys()) or item["private_content"] != (event["schema_version"] == 2)
                    or not refs <= set(item["claim_ids"]) or event["id"] in private or "private_content_hash" in payload
                    or safe.redacted_payload(event) != payload):
                fail("residual_private_body")
            used.update(item["claim_ids"])
        elif event["schema_version"] == 2:
            record = private.get(event["id"])
            if record is None:
                fail("private_missing")
            evidence._shape(evidence._PRIVATE)(record); safe.ids(record["claim_ids"])
            evidence._shape(evidence._PRIVATE_FIELDS, optional=evidence._PRIVATE_FIELDS)(record["content"])
            if (set(record["content"]) != set(payload) & evidence._PRIVATE_FIELDS.keys() or evidence.digest(record["content"]) != payload.get("private_content_hash")
                    or not refs <= set(record["claim_ids"]) or claims.keys() & set(record["claim_ids"])):
                fail("private_integrity")
            used.update(record["claim_ids"])
        elif "private_content_hash" in payload or event["id"] in private:
            fail("event_schema")
        facts[event["id"]] = event, payload
        chains[event["aggregate_id"]] = envelope
    if events.keys() - facts.keys() or private.keys() - facts.keys():
        fail("event_identity")
    projection = source["projection"]
    specs = {"claim": {"claim", "replacements", "revisit_items"}, "review": {"reviews", "batches"},
             "follow_up": {"follow_up", "revisit_items"}, "state": {"current", "history", "revisit_items"}}[kind]
    _exact(projection, specs)
    for name, value in projection.items():
        fields = PROJECTIONS[name][1]
        if name in {"claim", "follow_up", "current"}:
            if value is not None:
                evidence._shape(fields)(value)
            elif name != "current":
                fail("projection_missing")
        else:
            evidence._array(evidence._shape(fields))(value); _unique(value)
    evidence._validate_projection_facts(source, facts)
    if kind in {"claim", "follow_up"} and projection[kind]["id"] != identifier or kind == "review" and {row["id"] for name in ("reviews", "batches") for row in projection[name]} != {identifier}:
        fail("projection_identity")
    if kind == "state" and any([row["criterion_id"], row["dimension_id"]] != dimension for row in projection["history"] + ([projection["current"]] if projection["current"] else [])):
        fail("projection_identity")
    # Reuse the existing typed relation masks without constructing a Revision
    # or a pretend original event/hash for schema1 validation.
    if safe._redact_projection(projection, source["events"], list(events.values()), list(claims.values())) != projection:
        fail("residual_projection_body")
    for batch in body["batch_sources"]:
        used.update(batch["claim_ids"])
        fact = next((payload for event, payload in facts.values() if event["event_type"] == "batch.reviewed" and payload["id"] == batch["id"]), None)
        if fact and any(fact[key] != batch[key] for key in BATCH_SOURCE):
            fail("batch_source_relationship")
    for event, payload in facts.values():
        if event["event_type"] == "claim.created" and any(payload[key] != sources[payload["id"]][key] for key in CLAIM_SOURCE):
            fail("claim_source_relationship")
    for row in projection.get("replacements", []):
        used.update((row["superseded_claim_id"], row["replacement_claim_id"]))
    for row in projection.get("revisit_items", []):
        if row["claim_id"]:
            used.add(row["claim_id"])
    if used != sources.keys():
        fail("claim_source_scope")


def validate_body(body, *, view=False):
    try:
        _validate_body(body, view=view)
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        fail("invalid_payload")


def _validate_body(body, *, view=False):
    _exact(body, FIELDS | ({"basis_revision_ids"} if type(body) is dict and "basis_revision_ids" in body else set()))
    if type(body["evidence_schema"]) is not int or body["evidence_schema"] != 5 or body["source_kind"] not in KINDS:
        fail("schema")
    evidence._id(body["owner_id"]); evidence._id(body["id"])
    if type(body["source_body"]) is not dict or body["source_body"].get("owner_id") != body["owner_id"] or body["source_body"].get("id") != body["id"]:
        fail("object_identity")
    for field in ("private_dispositions", "claim_dispositions", "claim_sources", "batch_sources"):
        if type(body[field]) is not list:
            fail("fields")
    safe.ids(body["baseline_fences"])
    if "basis_revision_ids" in body:
        if body["source_kind"] != safe.KIND or type(body["basis_revision_ids"]) is not list or len(body["basis_revision_ids"]) != 1:
            fail("basis_parent")
        evidence._sha(body["basis_revision_ids"][0])
    _validate_stream(body, view=view) if body["source_kind"] == safe.KIND else _validate_outcome(body)
    purges = {item["purge_id"] for field in ("private_dispositions", "claim_dispositions") for item in body[field]}
    if not purges or purges != set(body["baseline_fences"]):
        fail("fence_required")


def validate_payload(revision, body):
    if type(body) is dict and body.get("native_history") is True:
        from .sync_native_redaction import validate_payload as validate_native
        return validate_native(revision, body)
    try:
        revision = normalize_revision(revision)
    except (ValueError, TypeError):
        fail("revision")
    validate_body(body)
    if (revision["kind"] != body["source_kind"] or revision["object_id"] != body["id"] or revision["schema_version"] != 5
            or revision["operation"] != "put" or len(revision["parents"]) > 1):
        fail("revision")
    if "basis_revision_ids" in body and revision["parents"] != body["basis_revision_ids"]:
        fail("basis_parent")
    if body["source_kind"] == safe.KIND and "basis_revision_ids" not in body and any(set(item) not in (ENVELOPE,safe.ENVELOPE_FIELDS) for item in body["source_body"]["events"]):
        fail("known_event_requires_basis")
    raw = encode(body)
    if revision["payload"] != dict(codec="json", sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw)):
        fail("payload_digest")


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def event_index(body):
    """Read-only metadata the host must bind to the authenticated native member.

    Retained native entries must not be inserted into sync_event_origin. Continuation
    capture must look up this archive by the exact event ID before interpreting
    a local hash as an original source hash. Later known originals stay on the
    ordinary capture path; this builder only accepts a first native archive.
    """
    view = type(body) is dict and body.get("native_history") is True
    body = inner(body); validate_body(body, view=view)
    if body["source_kind"] != safe.KIND:
        return {}
    return {item["event"]["id"]: dict(aggregate_type=item["event"]["aggregate_type"], aggregate_id=item["event"]["aggregate_id"],
        event_version=item["event"]["event_version"], source_owner_id=item["event"]["owner_id"],
        **({key: item[key] for key in ("retained_event_hash", "retained_device_id", "original_metadata_missing")} if set(item) == ENVELOPE else
           {key: item[key] for key in ("source_event_hash", "source_device_id", "portable_event_digest")}))
        for item in body["source_body"]["events"]}


def represented_objects(kind, body):
    view = type(body) is dict and body.get("native_history") is True
    body = inner(body); validate_body(body, view=view)
    if kind != body["source_kind"]:
        fail("kind")
    return _represented(kind, body)


def _represented(kind, body):
    result = {(kind, body["id"])}
    source = body["source_body"]
    if kind != safe.KIND:
        return result | set(_outcome_records(kind, source))
    result.update(("learning_evidence_event", item["event"]["id"]) for item in source["events"])
    for key, value in source["projection"].items():
        if type(value) is list:
            result.update((PROJECTIONS[key][0], row["id"]) for row in value)
        elif type(value) is dict:
            result.add((PROJECTIONS[key][0], value["id"]))
    return result


def dependencies(kind, body):
    view = type(body) is dict and body.get("native_history") is True
    body = inner(body); validate_body(body, view=view)
    if kind != body["source_kind"]:
        fail("kind")
    source = body["source_body"]
    if kind != safe.KIND:
        fields = (("action_id", "learning_action"), ("delegation_id", "learning_delegation")) if kind == "learning_completion" else (
            ("outcome_id", "learning_outcome"), ("delegation_id", "learning_delegation"),
            ("source_artifact_id", "learning_artifact"), ("source_criterion_id", "learning_criterion_version"))
        return sorted((logical, source["state"][field], "organization") for field, logical in fields if source["state"][field])
    erased = {item["claim_id"] for item in body["claim_dispositions"]}
    refs = set()
    for row in body["claim_sources"]:
        refs.update({("learning_artifact", row["artifact_id"], "organization" if row["id"] in erased else "content"),
            ("learning_analysis_run", row["analysis_run_id"], "organization"), ("learning_criterion_version", row["criterion_id"], "organization"),
            ("learning_evidence_claim", row["id"], "organization" if row["id"] in erased else "content")})
    for envelope in source["events"]:
        payload = evidence._json(envelope["event"]["payload_json"])
        for key, logical in (("outcome_id", "learning_outcome"), ("criterion_id", "learning_criterion_version")):
            if payload.get(key):
                refs.add((logical, payload[key], "organization"))
    for item in [*body["private_dispositions"], *body["claim_dispositions"]]:
        root = item["lineage_path"][0]
        if root["kind"] == "verification":
            refs.add(("learning_verification", root["object_id"], "organization"))
    represented = _represented(kind, body)
    return sorted(ref for ref in refs if ref[:2] not in represented)


def _authority(body, known):
    if set(body["baseline_fences"]) - known.keys():
        fail("fence_required")
    if body["source_kind"] != safe.KIND:
        for item in _outcome_dispositions(body, known).values():
            root, source, kind = item["lineage_path"][0], body["source_body"], body["source_kind"]
            if kind == "learning_completion":
                if root != dict(kind=kind, object_id=body["id"]):
                    fail("completion_scope")
            elif root["kind"] == kind:
                if root["object_id"] != body["id"]:
                    fail("delayed_scope")
            elif root["kind"] in {"artifact", "learning_artifact"}:
                if root["object_id"] != source["state"]["source_artifact_id"]:
                    fail("artifact_scope")
            elif root["kind"] == "verification":
                if dict(kind="learning_artifact", object_id=source["state"]["source_artifact_id"]) not in item["lineage_path"][1:-1]:
                    fail("verification_scope")
            else:
                fail("delayed_scope")
        return
    events, claims = _stream_dispositions(body, known)
    sources = {row["id"]: row for row in body["claim_sources"]}
    for item in claims.values():
        root = item["lineage_path"][0]
        if root["kind"] in {"artifact", "learning_artifact"} and sources[item["claim_id"]]["artifact_id"] != root["object_id"]:
            fail("claim_artifact_scope")
    by_event = {item["event"]["id"]: item["event"] for item in body["source_body"]["events"]}
    for item in events.values():
        root = item["lineage_path"][0]
        event = by_event[item["event_id"]]; payload = evidence._json(event["payload_json"])
        matching = {identifier for identifier in _claims(event, payload) if identifier in claims and claims[identifier]["lineage_path"][0] == root}
        if not matching:
            batches = [row for row in body["batch_sources"] if event["event_type"] == "review.recorded"
                and payload["claim_id"] in row["claim_ids"] and payload["request_key"] == row["request_key"] + ":" + payload["claim_id"]]
            matching = {identifier for row in batches for identifier in row["claim_ids"] if identifier in claims and claims[identifier]["lineage_path"][0] == root}
        if not matching:
            fail("event_claim_scope")
    # Any claim whose artifact is erased must have an explicit disposition,
    # even in an otherwise surviving history/state aggregate.
    roots = {(root["kind"], root["object_id"]) for fence in known.values() for root in fence["target_roots"]}
    if any(({("artifact", row["artifact_id"]), ("learning_artifact", row["artifact_id"])} & roots) and row["id"] not in claims for row in sources.values()):
        fail("residual_body_fenced")


def validate_fences(revision, body, purge_fences):
    validate_payload(revision, body)
    body = inner(body)
    known = _fences(list(purge_fences.values()) if type(purge_fences) is dict else purge_fences, revision["workspace_id"])
    _authority(body, known)
    return known


def _columns(c, table, fields):
    if {row[1] for row in c.execute("PRAGMA table_info(" + table + ")")} != set(fields):
        fail("unclassified_columns")


def _source_owner(c, owner, portable):
    evidence._mapping(c, owner, portable)
    row = evidence._row(c, "SELECT device_id FROM local_identity WHERE id=?", (owner,))
    if row is None:
        fail("owner_mismatch")
    return row["device_id"]


def _read_outcome(c, owner, kind, identifier, portable):
    old = evidence._row(c, "SELECT owner_id FROM " + kind + " WHERE id=?", (identifier,))
    if old is None:
        return None
    if old["owner_id"] != owner:
        fail("owner_mismatch")
    fields = evidence._COMPLETION if kind == "learning_completion" else evidence._DELAYED
    source = dict(id=identifier, owner_id=portable, state=evidence._read(c, kind, fields, "owner_id=? AND id=?", (owner, identifier))[0])
    if kind == "learning_delayed_follow_up" and source["state"]["source_fact_event_id"] is None:
        fail("source_fact_missing")
    if kind == "learning_completion":
        if c.execute("SELECT 1 FROM learning_completion_review WHERE completion_id=? AND owner_id<>?", (identifier, owner)).fetchone():
            fail("owner_mismatch")
        source["reviews"] = evidence._read(c, "learning_completion_review", evidence._COMPLETION_REVIEW, "completion_id=? AND owner_id=?", (identifier, owner))
    else:
        for table in ("learning_delayed_attempt", "learning_delayed_view"):
            if c.execute("SELECT 1 FROM " + table + " WHERE follow_up_id=? AND owner_id<>?", (identifier, owner)).fetchone():
                fail("owner_mismatch")
        _columns(c, "learning_delayed_attempt", {evidence._JSON_COLUMNS.get(key, key) for key in evidence._DELAY_SUBMISSION} |
            {"id", "owner_id", "follow_up_id", "phase", "created_at", "purged_at"})
        source["attempts"] = []
        for row in evidence._rows(c, "SELECT * FROM learning_delayed_attempt WHERE follow_up_id=? AND owner_id=? ORDER BY id", (identifier, owner)):
            submission = None
            if row["submitted_at"] is not None:
                submission = {key: evidence._json(row[evidence._JSON_COLUMNS[key]]) if key in evidence._JSON_COLUMNS and row[evidence._JSON_COLUMNS[key]] is not None
                    else row[evidence._JSON_COLUMNS.get(key, key)] for key in evidence._DELAY_SUBMISSION}
            elif any(row[evidence._JSON_COLUMNS.get(key, key)] is not None for key in outcome.SUBMISSION_PRIVATE | {"submit_key", "checked_at"}):
                fail("unrepresented_submission")
            source["attempts"].append({key: row[key] for key in ("id", "follow_up_id", "phase", "created_at", "purged_at")} |
                dict(draft_omitted=submission is None, submission=submission, retained_revision=row["revision"]))
        source["views"] = evidence._read(c, "learning_delayed_view", evidence._VIEW, "follow_up_id=? AND owner_id=?", (identifier, owner))
    return source


def _stream_read(c, owner, identifier, portable, device):
    key = parse(identifier.encode())
    if type(key) is not list or len(key) not in {2, 3}:
        fail("object_identity")
    if key[0] == "state" and len(key) == 3:
        where, args, aggregate = "aggregate_type='state' AND json_extract(payload_json,'$.criterion_id')=? AND json_extract(payload_json,'$.dimension_id')=?", tuple(key[1:]), encode(key[1:]).decode()
    elif key[0] in {"claim", "review", "follow_up"} and len(key) == 2:
        where, args, aggregate = "aggregate_type=? AND aggregate_id=?", tuple(key), key[1]
    else:
        fail("object_identity")
    _columns(c, "learning_evidence_event", set(evidence._EVENT) | {"event_hash"})
    rows = evidence._rows(c, "SELECT * FROM learning_evidence_event WHERE " + where + " ORDER BY rowid", args)
    if not rows:
        if key[0] == "state":
            retained = any(c.execute("SELECT 1 FROM " + table + " WHERE owner_id=? AND criterion_id=? AND dimension_id=?", (owner, *key[1:])).fetchone()
                for table in ("learning_derived_state", "learning_derived_state_history"))
        else:
            tables = {"claim": ("learning_evidence_claim",), "review": ("learning_review_action", "learning_batch_review_action"), "follow_up": ("learning_evidence_follow_up",)}[key[0]]
            retained = any(c.execute("SELECT 1 FROM " + table + " WHERE owner_id=? AND id=?", (owner, key[1])).fetchone() for table in tables)
        if retained:
            fail("events_missing")
        return None
    if any(row["owner_id"] != owner for row in rows):
        fail("owner_mismatch")
    if any(c.execute("SELECT 1 FROM sync_event_origin WHERE event_id=?", (row["id"],)).fetchone() for row in rows):
        fail("archive_required")
    _columns(c, "learning_evidence_private_content", {"event_id", "owner_id", "claim_ids_json", "content_json", "purged_at"})
    source = dict(id=identifier, owner_id=portable, aggregate_type=key[0], aggregate_id=aggregate, events=[], private_content=[],
        projection=evidence._stream_projection(c, owner, key[0], aggregate, key))
    prior, private_rows = {}, {}
    for row in rows:
        source["events"].append(dict(event={field: row[field] for field in evidence._EVENT}, retained_event_hash=row["event_hash"],
            retained_device_id=device, previous_event_id=prior.get(row["aggregate_id"]), original_metadata_missing=True))
        prior[row["aggregate_id"]] = row["id"]
        if row["schema_version"] == 2:
            saved = evidence._row(c, "SELECT * FROM learning_evidence_private_content WHERE event_id=?", (row["id"],))
            if saved is None or saved["owner_id"] != owner:
                fail("private_row_missing")
            private_rows[row["id"]] = saved
            if saved["purged_at"] is None:
                source["private_content"].append(dict(event_id=row["id"], claim_ids=evidence._json(saved["claim_ids_json"]), content=evidence._json(saved["content_json"])))
            elif saved["content_json"] is not None:
                fail("residual_private_body")
            elif 'private_content_hash' in evidence._json(row['payload_json']):
                # This older eraser removed the private row but left the real
                # immutable event intact. Its source hash is still provable;
                # export a safe envelope, not invented missing provenance.
                original=dict(event={field:row[field] for field in evidence._EVENT},source_event_hash=row['event_hash'],
                    source_device_id=device,previous_event_id=source['events'][-1]['previous_event_id'])
                original['portable_event_digest']=evidence.portable_event_digest(original)
                evidence._event(original)
                envelope={key:value for key,value in original.items() if key!='portable_event_digest'}
                envelope['event']=dict(original['event'],payload_json=evidence.canonical(safe.redacted_payload(original['event'])))
                envelope['source_portable_event_digest']=original['portable_event_digest']
                envelope['portable_event_digest']=safe.event_digest(envelope)
                source['events'][-1]=envelope
    return source, private_rows


def _owned(c, table, identifier, owner):
    row = evidence._row(c, "SELECT * FROM " + table + " WHERE id=?", (identifier,))
    if row is None:
        fail("dependency_missing")
    if row["owner_id"] != owner:
        fail("owner_mismatch")
    return row


def _relations(c, owner, body):
    kind, source = body["source_kind"], body["source_body"]
    if kind != safe.KIND:
        state = source["state"]
        delegation = _owned(c, "learning_delegation", state["delegation_id"], owner)
        if kind == "learning_completion":
            if delegation["action_id"] != state["action_id"]:
                fail("relationship")
        else:
            raw = evidence._raw_identity(c, owner, state["source_artifact_id"], state["source_content_version"], state["source_fact_event_id"])
            session = _owned(c, "learning_session", raw["session_id"], owner)
            if session["delegation_id"] != state["delegation_id"] or delegation["outcome_id"] != state["outcome_id"]:
                fail("relationship")
        for item in body["private_dispositions"]:
            root = item["lineage_path"][0]
            if root["kind"] == "verification" and not c.execute("SELECT 1 FROM learning_verification_submission WHERE owner_id=? AND verification_id=? AND artifact_id=?", (owner, root["object_id"], state["source_artifact_id"])).fetchone():
                fail("verification_scope")
        return
    claim_map = {row["id"]: row for row in body["claim_sources"]}
    for row in claim_map.values():
        raw = evidence._raw_identity(c, owner, row["artifact_id"], row["content_version"], row["fact_event_id"])
        if any(item["claim_id"] == row["id"] for item in body["claim_dispositions"]) and (raw["purged_at"] is None or raw["content"] is not None or raw["content_hash"] is not None):
            fail("source_not_erased")
        run = _owned(c, "learning_analysis_run", row["analysis_run_id"], owner)
        if any(run[field] != row[field] for field in ("artifact_id", "content_version", "fact_event_id", "criterion_id")):
            fail("source_fact_relationship")
        existing = evidence._row(c, "SELECT * FROM learning_evidence_claim WHERE id=?", (row["id"],))
        if existing and (existing["owner_id"] != owner or any(existing[key] != row[key] for key in CLAIM_SOURCE)):
            fail("claim_source_relationship")
    for item in body["claim_dispositions"]:
        root, row = item["lineage_path"][0], claim_map[item["claim_id"]]
        if root["kind"] == "verification" and not c.execute("SELECT 1 FROM learning_verification_submission WHERE owner_id=? AND verification_id=? AND artifact_id=?", (owner, root["object_id"], row["artifact_id"])).fetchone():
            fail("verification_scope")
    for row in body["batch_sources"]:
        old = evidence._row(c, "SELECT * FROM learning_batch_review_action WHERE id=?", (row["id"],))
        if old and (old["owner_id"] != owner or old["request_key"] != row["request_key"] or evidence._json(old["claim_ids_json"]) != row["claim_ids"]):
            fail("batch_source_relationship")


def build(runtime, c, owner, kind, identifier):
    if kind not in KINDS:
        fail("kind")
    if owner not in runtime.owner_mapping:
        fail("owner_unmapped")
    portable = runtime.owner_mapping[owner]
    device = _source_owner(c, owner, portable)
    if c.execute("SELECT 1 FROM sync_revision WHERE kind=? AND object_id=?", (kind, identifier)).fetchone():
        fail("archive_required")
    purges = getattr(runtime, "purges", None)
    if not callable(getattr(purges, "all_fences", None)):
        fail("fence_registry_required")
    known = _fences(purges.all_fences(), runtime.workspace)
    value = dict(owner_id=portable, id=identifier, evidence_schema=5, source_kind=kind, source_body=None,
        baseline_fences=[], private_dispositions=[], claim_dispositions=[], claim_sources=[], batch_sources=[])
    if kind != safe.KIND:
        source = _read_outcome(c, owner, kind, identifier, portable)
        if source is None or source["state"]["purged_at"] is None:
            return None
        value["source_body"] = source
        records, candidates = _outcome_records(kind, source), {}
        for purge_id, fence in known.items():
            for key, path in outcome._scope(runtime, fence).items():
                if key in records:
                    candidates.setdefault(key, []).append((purge_id, path))
        for key, (row, _) in records.items():
            if not candidates.get(key):
                fail("scope_required")
            purge_id, path = min(candidates[key], key=lambda item: encode(list(item)))
            value["private_dispositions"].append(dict(source_table=key[0], key={"id": key[1]}, fields=sorted(OUTCOME_MASKS[key[0]]),
                purge_id=purge_id, purged_at=known[purge_id]["created_at"], lineage_path=path, body_missing=True, unavailable_fields=UNAVAILABLE[key[0]]))
    else:
        loaded = _stream_read(c, owner, identifier, portable, device)
        if loaded is None:
            return None
        source, private_rows = loaded; value["source_body"] = source
        event_map = {row["event"]["id"]: row["event"] for row in source["events"]}
        references = set()
        for event in event_map.values():
            references.update(_claims(event, evidence._json(event["payload_json"])))
        for row in private_rows.values():
            references.update(evidence._json(row["claim_ids_json"]))
        for row in source["projection"].get("replacements", []):
            references.update((row["superseded_claim_id"], row["replacement_claim_id"]))
        for row in source["projection"].get("revisit_items", []):
            if row["claim_id"]:
                references.add(row["claim_id"])
        # Shared per-claim reviews have a batch request key and may have had
        # their reason erased because another member was cleared.
        for event in event_map.values():
            payload = evidence._json(event["payload_json"])
            if event["event_type"] == "review.recorded":
                for row in evidence._read(c, "learning_batch_review_action", evidence._BATCH, "owner_id=?", (owner,)):
                    if payload["claim_id"] in row["claim_ids"] and payload["request_key"] == row["request_key"] + ":" + payload["claim_id"]:
                        value["batch_sources"].append({key: row[key] for key in BATCH_SOURCE}); references.update(row["claim_ids"])
        for identifier in sorted(references):
            rows = evidence._read(c, "learning_evidence_claim", evidence._CLAIM, "owner_id=? AND id=?", (owner, identifier))
            if len(rows) != 1:
                fail("claim_source_missing")
            value["claim_sources"].append({key: rows[0][key] for key in CLAIM_SOURCE})
        ec, cc = {}, {}
        for purge_id, fence in known.items():
            scope, paths = safe.scope(runtime, fence)
            for identifier in set(scope["event_ids"]) & event_map.keys():
                ec.setdefault(identifier, []).append((purge_id, paths["event", identifier], identifier in scope["private_event_ids"]))
            for identifier in set(scope["claim_ids"]) & references:
                cc.setdefault(identifier, []).append((purge_id, paths["claim", identifier]))
        for identifier, candidates in sorted(ec.items()):
            purge_id, path, private = min(candidates, key=lambda item: encode(list(item)))
            event = event_map[identifier]; payload = evidence._json(event["payload_json"])
            associated = evidence._json(private_rows[identifier]["claim_ids_json"]) if identifier in private_rows else sorted(_claims(event, payload))
            if private != (event["schema_version"] == 2) or private and private_rows[identifier]["purged_at"] != known[purge_id]["created_at"] and not known[purge_id].get('legacy_origin'):
                fail("private_scope")
            value["private_dispositions"].append(dict(event_id=identifier, claim_ids=associated, fields=sorted(payload.keys() & safe.PLACEHOLDERS.keys()),
                private_content=private, purge_id=purge_id, purged_at=private_rows[identifier]['purged_at'] if private else known[purge_id]["created_at"], lineage_path=path, body_missing=True))
        for identifier, candidates in sorted(cc.items()):
            purge_id, path = min(candidates, key=lambda item: encode(list(item)))
            value["claim_dispositions"].append(dict(claim_id=identifier, purge_id=purge_id, purged_at=known[purge_id]["created_at"], lineage_path=path, body_missing=True))
        if any(_owned(c, "learning_evidence_claim", identifier, owner)["verification_method"] == "redacted" and identifier not in cc for identifier in references):
            fail("scope_required")
        if not ec and not cc:
            if any(row["purged_at"] is not None for row in private_rows.values()):
                fail("scope_required")
            return None
    value["baseline_fences"] = sorted({item["purge_id"] for field in ("private_dispositions", "claim_dispositions") for item in value[field]})
    for purge_id in value["baseline_fences"]:
        if known[purge_id].get("legacy_origin") and known[purge_id]["initiator_device_id"] != device:
            fail("legacy_source_device")
    validate_body(value); _authority(value, known); _relations(c, owner, value)
    return value


def _put(c, table, row, *, key="id", mutable=(), update_mutable=False):
    values = evidence._wire_values(row)
    old = evidence._row(c, "SELECT * FROM " + table + " WHERE " + key + "=?", (values[key],))
    if old is None:
        c.execute("INSERT INTO " + table + " (" + ",".join(values) + ") VALUES (" + ",".join("?" for _ in values) + ")", tuple(values.values()))
    elif any(old[field] != value for field, value in values.items() if field not in mutable):
        fail("retained_fact_collision")
    elif update_mutable:
        changes = {field: value for field, value in values.items() if field in mutable and old[field] != value}
        if changes:
            c.execute("UPDATE " + table + " SET " + ",".join(field + "=?" for field in changes) + " WHERE " + key + "=? AND owner_id=?",
                (*changes.values(), values[key], values["owner_id"]))


def _target_schema(c, kind):
    if kind != safe.KIND:
        fields = evidence._COMPLETION if kind == "learning_completion" else evidence._DELAYED
        evidence._read(c, kind, fields, "1=0", ())
        if kind == "learning_completion":
            evidence._read(c, "learning_completion_review", evidence._COMPLETION_REVIEW, "1=0", ())
        else:
            _columns(c, "learning_delayed_attempt", {evidence._JSON_COLUMNS.get(key, key) for key in evidence._DELAY_SUBMISSION} |
                {"id", "owner_id", "follow_up_id", "phase", "created_at", "purged_at"})
            evidence._read(c, "learning_delayed_view", evidence._VIEW, "1=0", ())
    else:
        _columns(c, "learning_evidence_event", set(evidence._EVENT) | {"event_hash"})
        _columns(c, "learning_evidence_private_content", {"event_id", "owner_id", "claim_ids_json", "content_json", "purged_at"})
        for table, fields in PROJECTIONS.values():
            evidence._read(c, table, fields, "1=0", ())


def _persist_scope(c, body, owner):
    from .sync_purge_scope import empty, load, merge, save
    for purge_id in body["baseline_fences"]:
        value = empty()
        if body["source_kind"] != safe.KIND:
            value["outcome"] = [{key: item[key] for key in outcome.SCOPE_FIELDS} for item in body["private_dispositions"] if item["purge_id"] == purge_id]
        else:
            for field, category, identifier in (("private_dispositions", "event", "event_id"), ("claim_dispositions", "claim", "claim_id")):
                for item in body[field]:
                    if item["purge_id"] != purge_id:
                        continue
                    value["evidence"]["event_ids" if category == "event" else "claim_ids"].append(item[identifier])
                    if category == "event" and item["private_content"]:
                        value["evidence"]["private_event_ids"].append(item[identifier])
                    value["evidence"]["paths"].append(dict(kind=category, object_id=item[identifier], lineage_path=item["lineage_path"]))
        previous = load(c, purge_id, owner)
        if merge(previous, value) != previous:
            save(c, purge_id, owner, value)


def project(c, revision, body, owner, read_blob, *, purge_fences, runtime=None):
    known = validate_fences(revision, body, purge_fences)
    outer_body = body
    native_view = type(body) is dict and body.get("native_history") is True
    body = inner(body)
    if not c.in_transaction:
        fail("transaction_required")
    continuation = "basis_revision_ids" in body and not native_view
    basis = None
    if continuation:
        if runtime is None:
            fail("continuation_runtime_required")
        from .sync_native_evidence_continuation import validate_continuation, basis_body
        validate_continuation(runtime, c, revision, body)
        basis = basis_body(runtime, c, body["basis_revision_ids"][0])
    _source_owner(c, owner, body["owner_id"]); _target_schema(c, body["source_kind"])
    for logical, identifier, role in dependencies(body["source_kind"], outer_body):
        old = _owned(c, logical, identifier, owner)
        if role == "content" and (old.get("purged_at") or logical == "learning_artifact" and old["visibility"] == "purged" or logical == "learning_evidence_claim" and old["status"] == "invalidated"):
            fail("purged_content")
    _relations(c, owner, body)
    kind, source = body["source_kind"], body["source_body"]
    if kind != safe.KIND:
        _put(c, kind, source["state"] | dict(id=body["id"], owner_id=owner))
        if kind == "learning_completion":
            for row in source["reviews"]:
                _put(c, "learning_completion_review", row | dict(owner_id=owner))
        else:
            for row in source["attempts"]:
                values = {key: row[key] for key in ("id", "follow_up_id", "phase", "created_at", "purged_at")} | dict(owner_id=owner)
                values.update(row["submission"] if row["submission"] else dict(revision=row["retained_revision"], answers=None, user_report=None, condition=None,
                    submitted_at=None, submit_key=None, submit_fingerprint=None, check_status="not_checked", result=None, checked_at=None))
                _put(c, "learning_delayed_attempt", values)
            for row in source["views"]:
                _put(c, "learning_delayed_view", row | dict(owner_id=owner))
    else:
        for name, value in source["projection"].items():
            table = PROJECTIONS[name][0]
            for row in value if type(value) is list else [value] if value is not None else []:
                if name == "current":
                    old = evidence._row(c, "SELECT id FROM learning_derived_state WHERE owner_id=? AND criterion_id=? AND dimension_id=?", (owner, row["criterion_id"], row["dimension_id"]))
                    if old and old["id"] != row["id"]:
                        if not continuation:
                            continue  # A historical baseline never replaces a later current calculation.
                        previous = basis["source_body"]["projection"]["current"]
                        if previous is None or old["id"] != previous["id"]:
                            fail("current_projection_changed")
                        c.execute("DELETE FROM learning_derived_state WHERE id=? AND owner_id=?", (old["id"], owner))
                mutable = {"status"} if name == "claim" else {"status", "decided_at"} if name == "follow_up" else {"status", "updated_at", "reason", "due_at", "claim_id", "dimension_id"} if name == "revisit_items" else ()
                _put(c, table, row | dict(owner_id=owner), mutable=mutable, update_mutable=continuation)
        chains = {}
        previous_ids = {item["event"]["id"] for item in basis["source_body"]["events"]} if basis is not None else set()
        for envelope in source["events"]:
            event = envelope["event"]
            local = event | dict(owner_id=owner, previous_hash=chains.get(event["aggregate_id"]))
            local["event_hash"] = _event_hash(local)
            _put(c, "learning_evidence_event", local)
            if set(envelope) == KNOWN_ENVELOPE:
                origin = evidence._row(c, "SELECT * FROM sync_event_origin WHERE event_id=?", (event["id"],))
                expected = dict(event_id=event["id"], revision_id=revision_id(revision), source_event_hash=envelope["source_event_hash"], local_event_hash=local["event_hash"])
                if origin is None and continuation and event["id"] not in previous_ids:
                    c.execute("INSERT INTO sync_event_origin VALUES (?,?,?,?)", tuple(expected.values()))
                elif origin is not None and (origin["source_event_hash"] != expected["source_event_hash"] or origin["local_event_hash"] != expected["local_event_hash"]):
                    fail("event_origin_collision")
            chains[event["aggregate_id"]] = local["event_hash"]
        for row in source["private_content"]:
            _put(c, "learning_evidence_private_content", row | dict(owner_id=owner, purged_at=None), key="event_id")
        for item in body["private_dispositions"]:
            if item["private_content"]:
                _put(c, "learning_evidence_private_content", dict(event_id=item["event_id"], owner_id=owner, claim_ids=item["claim_ids"], content=None, purged_at=item["purged_at"]), key="event_id")
        # Retained native events never acquire an origin. The new ordinary
        # entries above carry their actual, independently verified source hash.
    _persist_scope(c, body, owner)

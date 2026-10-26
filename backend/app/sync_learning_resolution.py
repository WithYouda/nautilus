"""Metadata-only Core branch selection and immutable archive path reading.

The lookup is the host's verified archive lookup, including trusted safe-view
aliases. This module never reads current heads, SQL projections or credentials.
"""
from __future__ import annotations

import hashlib
import re

from .sync_canonical import MAX_SAFE_INTEGER, encode, normalize_revision, revision_id
from .sync_storage import SyncStorageError


KIND = "learning_stream"
PARTITION = "learning"
SCHEMA_VERSION = 6
FIELDS = {"history_schema", "id", "owner_id", "aggregate_type", "aggregate_id",
          "selected_revision_id", "selected_event_id", "through_version"}


def _fail(reason):
    raise SyncStorageError("sync_learning_resolution_" + reason)


def _id(value):
    if type(value) is not str or not value.strip():
        _fail("identity")


def _hash(value):
    if type(value) is not str or re.fullmatch("[0-9a-f]{64}", value) is None:
        _fail("revision_identity")


def _revision(value):
    try:
        return normalize_revision(value)
    except (TypeError, ValueError):
        _fail("revision")


def validate_payload(revision, body):
    """Validate the wire envelope; selection pins require validate_selection."""
    from .sync_learning_stream import stream_id

    revision = _revision(revision)
    if (revision["kind"] != KIND or revision["schema_version"] != SCHEMA_VERSION
            or revision["operation"] != "resolve" or len(revision["parents"]) < 2
            or revision['refs'] or revision['lineage']):
        _fail("schema")
    if type(body) is not dict or set(body) != FIELDS or type(body["history_schema"]) is not int or body["history_schema"] != 6:
        _fail("fields")
    for key in ("id", "owner_id", "aggregate_type", "aggregate_id", "selected_event_id"):
        _id(body[key])
    _hash(body["selected_revision_id"])
    if (body["id"] != revision["object_id"] or body["id"] != stream_id(body["aggregate_type"], body["aggregate_id"])
            or type(body["through_version"]) is not int or not 1 <= body["through_version"] <= MAX_SAFE_INTEGER):
        _fail("object_identity")
    raw = encode(body)
    if revision["payload"] != dict(codec="json", byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest()):
        _fail("payload_digest")


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def _scope(revision, body):
    return revision["workspace_id"], revision["kind"], revision["object_id"], body["owner_id"], body["aggregate_type"], body["aggregate_id"]


class _Archives:
    def __init__(self, lookup, expected=None):
        self.lookup, self.expected, self.cache = lookup, expected, {}

    def load(self, pin):
        _hash(pin)
        if pin in self.cache:
            return self.cache[pin]
        try:
            value = self.lookup(pin)
        except (KeyError, LookupError):
            _fail("history_unavailable")
        if type(value) not in {tuple, list} or not 2 <= len(value) <= 4:
            _fail("history_unavailable")
        revision, body = value[:2]
        alias = value[2] if len(value) >= 3 else None
        original = value[3] if len(value) == 4 else None
        revision = _revision(revision)
        if revision["kind"] != KIND:
            _fail("object_identity")
        if revision["schema_version"] == 6:
            validate_payload(revision, body)
        else:
            from .sync_learning_stream import validate_payload as validate_stream
            validate_stream(revision, body)
        scope = _scope(revision, body)
        if self.expected is None:
            self.expected = scope
        if scope != self.expected:
            _fail("owner_or_object")
        replaced = body["replaces"]["revision_id"] if revision["schema_version"] == 3 else None
        if alias is not None and (replaced is None or alias != replaced):
            _fail("pin")
        if pin not in {revision_id(revision), replaced} and alias is None:
            _fail("pin")
        if replaced is not None:
            # The replacement's wire parent is its own original member, not
            # the preceding event segment. Following it through lookup aliases
            # would return this same safe view forever.
            if original is None:
                _fail("original_metadata_required")
            original = _revision(original)
            if (revision_id(original) != replaced or original["schema_version"] != body["replaces"]["schema_version"]
                    or original["operation"] != "put" or revision["parents"] != [replaced]
                    or any(original[key] != revision[key] for key in ("workspace_id", "kind", "object_id"))):
                _fail("original_metadata")
        elif original is not None:
            _fail("original_metadata")
        result = revision, body, original
        self.cache[pin] = result
        return result


def _event(entry):
    return entry.get("event", entry)


def _tip(segment):
    revision, body = segment
    entry = body["events"][-1]
    event = _event(entry)
    return dict(tip_revision_id=revision_id(revision), selected_event_id=event["event_id"],
                through_version=event["aggregate_version"], source_event_hash=entry.get("source_event_hash", event.get("event_hash")))


def _selection_parents(archives, revision, body):
    if body["selected_revision_id"] not in revision["parents"]:
        _fail("selected_parent")
    # Check every listed parent, without comparing against present-day heads.
    # A receiver may know an additional concurrent head the author never saw.
    for parent in revision["parents"]:
        archives.load(parent)


def _chain(pin, archives):
    reverse, selections, active = [], [], set()
    while True:
        revision, body, original = archives.load(pin)
        actual = revision_id(revision)
        if actual in active:
            _fail("cycle")
        active.add(actual)
        if revision["schema_version"] == 6:
            _selection_parents(archives, revision, body)
            selections.append((body, len(reverse)))
            pin = body["selected_revision_id"]
            continue
        reverse.append((revision, body))
        metadata = original if original is not None else revision
        parents = metadata["parents"]
        if (body["base"] is None and parents) or (body["base"] is not None and len(parents) != 1):
            _fail("parent_relationship")
        if not parents:
            break
        pin = parents[0]
    path = list(reversed(reverse))
    previous, seen = None, set()
    for segment in path:
        revision, body = segment
        base, first = body["base"], _event(body["events"][0])
        if previous is None:
            if base is not None or first["aggregate_version"] != 1:
                _fail("base_relationship")
        elif (base is None or base["event_id"] != previous["selected_event_id"]
                or base.get("source_event_hash", base.get("event_hash")) != previous["source_event_hash"]
                or first["aggregate_version"] != previous["through_version"] + 1):
            _fail("base_relationship")
        for entry in body["events"]:
            identifier = _event(entry)["event_id"]
            if identifier in seen:
                _fail("event_collision")
            seen.add(identifier)
        previous = _tip(segment)
    for selection, suffix_count in selections:
        terminal = _tip(path[len(path) - suffix_count - 1])
        if (selection["selected_event_id"] != terminal["selected_event_id"]
                or selection["through_version"] != terminal["through_version"]):
            _fail("selected_tip")
    return path


def chain(rid, lookup):
    """Return causal event segments [(revision, body)], excluding resolve nodes."""
    return _chain(rid, _Archives(lookup))


def validate_selection(revision, body, lookup):
    """Return the selected parent, real event tip, and causal event-segment path.

    The host separately compares parents with all heads at local confirmation.
    lookup must authorize any safe replacement/alias and provide original
    metadata as its fourth item; this function cannot authorize purge proofs.
    """
    validate_payload(revision, body)
    revision = _revision(revision)
    archives = _Archives(lookup, _scope(revision, body))
    _selection_parents(archives, revision, body)
    path = _chain(body["selected_revision_id"], archives)
    tip = _tip(path[-1])
    if (body["selected_event_id"] != tip["selected_event_id"] or body["through_version"] != tip["through_version"]):
        _fail("selected_tip")
    return dict(selected_revision_id=body["selected_revision_id"], **tip, path=path)

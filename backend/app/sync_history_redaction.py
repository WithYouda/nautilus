"""Fence-authorized, typed surviving LearningCore history.

A replacement is a new view, never the original Change or original event hash.
Only a checked RedactedRange may authorize projection. The host owns manifest
membership, the actual business purge closure, storage of replacement bytes,
head substitution, group atomicity, and deletion of the old encrypted payload.
"""
from __future__ import annotations

import hashlib
from copy import deepcopy

from . import sync_event_ext as ext
from .sync_canonical import encode, normalize_revision, parse, revision_id
from .sync_storage import SyncStorageError


DISPOSITION_FIELDS = {"source_table", "source_event_id", "key", "purge_id", "purged_at", "lineage_path"}
PROOF_FIELDS = {"workspace_id", "position", "group_id", "revision_id", "object", "purge_id", "lineage_path", "group_member_index"}
SCOPE_FIELDS = {"source_table", "key", "lineage_path"}
ROOT_TABLES = {
    "artifact": {"learning_raw_artifact", "learning_graph_private", "learning_commitment_private", "learning_coach_private"},
    "learning_artifact": {"learning_raw_artifact", "learning_graph_private", "learning_commitment_private", "learning_coach_private"},
    "plan_content": {"learning_plan_private", "learning_commitment_private", "learning_coach_private"},
    "module_content": {"learning_plan_private", "learning_commitment_private", "learning_coach_private"},
    "path_content": {"learning_path_private", "learning_commitment_private", "learning_coach_private"},
    "graph_relation": {"learning_graph_private"}, "graph_run": {"learning_graph_private"},
    "commitment_content": {"learning_commitment_private"}, "commitment_run": {"learning_commitment_private"},
    "session_feedback": {"learning_commitment_private", "learning_coach_private"},
    "coach_run": {"learning_coach_private"},
    "verification": {"learning_raw_artifact", "learning_graph_private", "learning_commitment_private", "learning_coach_private"},
    "material_root": {"learning_coach_private"}, "material_version": {"learning_coach_private"},
    "ordinary_answer": {"learning_coach_private"}, "question_discussion": {"learning_coach_private"},
}


def fail(reason):
    raise SyncStorageError("sync_history_redaction_" + reason)


def _exact(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        fail("fields")


def private_key(table, row):
    if type(table) is not str or table not in ext.PRIVATE_SOURCES:
        fail("private_table")
    fields = set(ext.PRIVATE_SOURCES[table]["key"]) - {"owner_id"}
    if type(row) is not dict or not fields <= row.keys():
        fail('fields')
    key = {field: row[field] for field in fields}
    _exact(key, fields)
    for field, value in key.items():
        (ext._i if field in {"revision", "content_version"} else ext._id)(value)
    if table == "learning_plan_private":
        ext._enum("plan", "module")(key["kind"])
    if table == "learning_graph_private":
        ext._enum("relation", "run", "candidate")(key["kind"])
    if table == "learning_commitment_private":
        ext._enum("draft", "run", "feedback")(key["kind"])
    return key


def endpoint(table, key):
    """A stable typed private-row identity, never a path or arbitrary raw row."""
    if type(table) is not str or table not in ext.PRIVATE_SOURCES:
        fail('private_table')
    _exact(key, set(ext.PRIVATE_SOURCES[table]["key"]) - {"owner_id"})
    private_key(table, key)
    return dict(kind="learning_private", object_id=encode([table, key]).decode())


def _identity(table, key):
    return table, encode(private_key(table, key))


def _root(value):
    _exact(value, {"kind", "object_id"})
    ext._id(value["kind"]); ext._id(value["object_id"])
    return value["kind"], value["object_id"]


def _fences(values, workspace):
    from .sync_purge_ledger import _fence
    result = {}
    for value in values:
        checked = _fence(value, workspace)
        if checked["purge_id"] in result and checked != result[checked["purge_id"]]:
            fail("fence_collision")
        result[checked["purge_id"]] = checked
    return result


def known_fences(runtime, *additional):
    purges = getattr(runtime, "purges", None)
    values = purges.all_fences() if purges is not None else list(getattr(runtime, "history_fences", ()))
    return _fences([*values, *additional], runtime.workspace)


def _path(path, table, key, fence):
    if type(path) is not list or not 2 <= len(path) <= 64:
        fail("path")
    values = [_root(value) for value in path]
    if values[0] not in {_root(root) for root in fence["target_roots"]} or path[-1] != endpoint(table, key):
        fail("path")
    if table not in ROOT_TABLES.get(values[0][0], set()):
        fail("unsupported_closure")
    # Intermediate nodes are registered logical domain objects. Their exact
    # identity edges are supplied by the authoritative business closure, just
    # as the existing never-seen RedactedRange relies on a paired peer's proof.
    permitted = set(ROOT_TABLES) | {"learning_artifact", "learning_private", "learning_path_version",
        "learning_commitment_draft", "learning_commitment_run", "learning_session_feedback",
        "learning_coach_run", "learning_graph_run", "learning_graph_candidate", "learning_outcome_relation"}
    if any(kind not in permitted for kind, _ in values):
        fail("unsupported_closure")


def _scope(runtime, fence):
    callback = getattr(runtime, "history_private_scope", None)
    values = [] if callback is None else callback(fence)
    if type(values) is not list:
        fail("scope")
    result = {}
    for item in values:
        _exact(item, SCOPE_FIELDS)
        table, key = item["source_table"], item["key"]
        endpoint(table, key)
        _path(item["lineage_path"], table, key, fence)
        identity = _identity(table, key)
        if identity in result and result[identity] != item["lineage_path"]:
            fail("scope_collision")
        result[identity] = deepcopy(item["lineage_path"])
    return result


def _direct(table, key, root):
    kind, identifier = _root(root)
    if table == "learning_raw_artifact":
        return kind in {"artifact", "learning_artifact"} and key["artifact_id"] == identifier
    if table == "learning_plan_private":
        return kind == key["kind"] + "_content" and key["object_id"] == identifier
    if table == "learning_graph_private":
        return kind == "graph_" + key["kind"] and key["object_id"] == identifier
    if table == "learning_commitment_private":
        expected = {"draft": "commitment_content", "run": "commitment_run", "feedback": "session_feedback"}[key["kind"]]
        return kind == expected and key["object_id"] == identifier
    if table == "learning_coach_private":
        return kind == "coach_run" and key["run_id"] == identifier
    # path_content names a path VERSION, while the private row names its draft.
    # Only the host's actual version->private-object closure may bind them.
    return False


def _matching_path(table, key, fence, scope):
    path = scope.get(_identity(table, key))
    if path is not None:
        return path
    for root in fence["target_roots"]:
        if _direct(table, key, root):
            return [deepcopy(root), endpoint(table, key)]
    return None


def private_roots(body):
    """Direct purge roots whose precise identities exist in this source suffix.

    A path private row names a draft, whereas path_content names a later
    adopted version. The host must also select earlier draft archives by the
    actual typed key closure; an unknown future version ID cannot be invented.
    """
    events = {item['event']['event_id']: item['event'] for item in body['events']}
    roots = set()
    for record in body['private_content']:
        table, row = record['source_table'], record['row']
        if table == 'learning_raw_artifact':
            roots.add(('learning_artifact', row['artifact_id']))
        elif table == 'learning_plan_private':
            roots.add((row['kind'] + '_content', row['object_id']))
        elif table == 'learning_graph_private':
            kind = 'graph_run' if row['kind'] == 'candidate' else 'graph_' + row['kind']
            identifier = events[record['source_event_id']]['aggregate_id'] if row['kind'] == 'candidate' else row['object_id']
            roots.add((kind, identifier))
        elif table == 'learning_commitment_private':
            roots.add(({'draft': 'commitment_content', 'run': 'commitment_run', 'feedback': 'session_feedback'}[row['kind']], row['object_id']))
        elif table == 'learning_coach_private':
            roots.add(('coach_run', row['run_id']))
    return roots


def _from_v1(revision, body):
    from .sync_learning_stream import portable_event_digest
    value = deepcopy(body)
    value["history_schema"] = 2
    if value["base"] is not None:
        value["base"] = dict(event_id=value["base"]["event_id"], source_event_hash=value["base"]["event_hash"])
    previous = None if value["base"] is None else value["base"]["event_id"]
    events = []
    for source in body["events"]:
        envelope = dict(event={key: item for key, item in source.items() if key != "event_hash"},
            source_event_hash=source["event_hash"], source_device_id=revision["origin_device_id"], previous_event_id=previous)
        envelope["portable_event_digest"] = portable_event_digest(envelope)
        previous = source["event_id"]
        events.append(envelope)
    value["events"] = events
    value["private_content"] = [dict(source_table="learning_raw_artifact", source_event_id=row["fact_event_id"], row=deepcopy(row)) for row in body["private_content"]]
    return value


def _assert_inline(body, fences):
    for fence in fences.values():
        if any(root["kind"] not in ROOT_TABLES for root in fence["target_roots"]):
            fail("inline_scope_unsupported")
    from .sync_inline_history import validate_inline
    validate_inline(body, fences)


def _disposition(value, fences):
    _exact(value, DISPOSITION_FIELDS)
    table, key = value["source_table"], value["key"]
    endpoint(table, key)
    ext._id(value["source_event_id"])
    ext._instant(value["purged_at"])
    if value["purge_id"] not in fences:
        fail("fence_required")
    _path(value["lineage_path"], table, key, fences[value["purge_id"]])
    return value


def _record_requirement(value):
    table, key = value["source_table"], value["key"]
    if table == "learning_raw_artifact":
        if key.get("fact_event_id") != value["source_event_id"]:
            fail("private_relationship")
        return value["source_event_id"], table, None, key["artifact_id"], key["content_version"]
    if key.get("event_id") != value["source_event_id"]:
        fail("private_relationship")
    if table == "learning_coach_private":
        return value["source_event_id"], table, None, key["run_id"], key["revision"]
    return value["source_event_id"], table, key.get("kind"), key["object_id"], key["revision"]


def validate_body(body):
    """Structural validation only; it never authorizes projection or a Change."""
    from .sync_learning_stream import _V2_FIELDS, _validate_stream_v2
    _exact(body, _V2_FIELDS | {"replaces", "private_dispositions"} | ({"inline_dispositions"} if "inline_dispositions" in body else set()))
    if body["history_schema"] != 3:
        fail("schema")
    _exact(body["replaces"], {"revision_id", "schema_version", "purge_ids"})
    ext._hash(body["replaces"]["revision_id"])
    if type(body["replaces"]["schema_version"]) is not int or body["replaces"]["schema_version"] not in {1, 2, 3, 5}:
        fail("schema")
    ext._unique_ids(body["replaces"]["purge_ids"])
    if not body["replaces"]["purge_ids"] or body["replaces"]["purge_ids"] != sorted(body["replaces"]["purge_ids"]):
        fail("fence_required")
    if type(body["private_dispositions"]) is not list:
        fail("dispositions")
    seen = set()
    for value in body["private_dispositions"]:
        _exact(value, DISPOSITION_FIELDS)
        endpoint(value["source_table"], value["key"])
        ext._id(value["source_event_id"]); ext._id(value["purge_id"]); ext._instant(value["purged_at"])
        if value["purge_id"] not in body["replaces"]["purge_ids"]:
            fail("fence_required")
        identity = _record_requirement(value)
        if identity in seen:
            fail("disposition_collision")
        seen.add(identity)
    from .sync_inline_history import validate_inline
    validate_inline(body)
    flat = {key: item for key, item in body.items() if key not in {"replaces", "private_dispositions", "inline_dispositions"}}
    flat["history_schema"] = 2
    _validate_stream_v2(flat, private_dispositions=body["private_dispositions"])


def _remaining_safe(runtime, body, fences):
    relevant = set(body.get('replaces', {}).get('purge_ids', []))
    _assert_inline(body, {key: fence for key, fence in fences.items()
        if key in relevant or all(root['kind'] in ROOT_TABLES for root in fence['target_roots'])})
    for fence in fences.values():
        scope = _scope(runtime, fence)
        for record in body["private_content"]:
            if _matching_path(record["source_table"], private_key(record["source_table"], record["row"]), fence, scope):
                fail("residual_body_fenced")


def prepare(runtime, fence, revision, body):
    """Create a distinct safe view while the original encrypted archive exists.

    Call after the actual SQL purge has enumerated its closure. This function
    reads only the supplied original archive, never erased business plaintext.
    It does not publish, write SQL, alter a head, or merge concurrent heads.
    """
    from .sync_learning_stream import validate_payload, logical_dependencies, represented_objects
    revision = normalize_revision(revision)
    validate_payload(revision, body)
    if revision["kind"] != "learning_stream" or revision["workspace_id"] != runtime.workspace:
        fail("object")
    all_fences = known_fences(runtime, fence)
    current = all_fences[fence["purge_id"]]
    relevant = {key: value for key, value in all_fences.items() if key == current["purge_id"] or key in body.get("replaces", {}).get("purge_ids", [])
        or {_root(root) for root in value['target_roots']} & {_root(root) for root in revision['lineage']}}
    value = _from_v1(revision, body) if revision["schema_version"] == 1 else deepcopy(body)
    value["history_schema"] = 3
    for identifier in value.pop("baseline_fences", []):
        if identifier not in all_fences:
            fail("fence_required")
        relevant[identifier] = all_fences[identifier]
    from .sync_inline_history import prepare_inline
    inline_events, inline_dispositions, inline_purges = prepare_inline(value, all_fences)
    value['events'] = inline_events
    if inline_dispositions or 'inline_dispositions' in value:
        value['inline_dispositions'] = inline_dispositions
    relevant.update({key: all_fences[key] for key in inline_purges})
    prior = value.get("private_dispositions", [])
    value["private_dispositions"] = prior
    source_id = body['replaces']['revision_id'] if revision['schema_version'] == 3 else revision_id(revision)
    source_schema = body['replaces']['schema_version'] if revision['schema_version'] == 3 else revision['schema_version']
    scopes = {key:_scope(runtime, item) for key,item in all_fences.items()}
    disposed = []
    def disposition(table, key, event_id, previous=None):
        candidates = []
        if previous is not None:
            _disposition(previous, all_fences)
            candidates.append((previous['purge_id'],previous['lineage_path']))
        for identifier,item in all_fences.items():
            path = _matching_path(table,key,item,scopes[identifier])
            if path is not None:
                candidates.append((identifier,path))
                relevant[identifier] = item
        if not candidates:
            return None
        identifier,path = min(candidates,key=lambda pair:encode(list(pair)))
        return dict(source_table=table,source_event_id=event_id,key=key,purge_id=identifier,
            purged_at=all_fences[identifier]['created_at'],lineage_path=path)
    for item in prior:
        disposed.append(disposition(item['source_table'],item['key'],item['source_event_id'],item))
    retained = []
    for record in value["private_content"]:
        table, key = record["source_table"], private_key(record["source_table"], record["row"])
        item = disposition(table,key,record['source_event_id'])
        if item is None:
            retained.append(record)
        else:
            disposed.append(item)
    value['private_dispositions'] = disposed
    value["replaces"] = dict(revision_id=source_id, schema_version=source_schema, purge_ids=sorted(relevant))
    value["private_content"] = retained
    value["private_dispositions"].sort(key=lambda item: encode(list(_record_requirement(item))))
    validate_body(value)
    _remaining_safe(runtime, value, all_fences)
    roots = {_root(root) for root in revision["lineage"]}
    erased = {_root(root) for item in relevant.values() for root in item["target_roots"]}
    roots -= erased
    references = []
    represented = represented_objects(value)
    from .sync_domain_links import artifact_pins
    local_owner=next(key for key, owner in runtime.owner_mapping.items() if owner==value['owner_id'])
    connection=getattr(runtime,'connection',None)
    pins=artifact_pins('learning_stream',value,connection=connection,owner=local_owner,runtime=runtime)
    for dependency in logical_dependencies(value):
        if (dependency["kind"], dependency["object_id"]) in represented:
            continue
        callback = getattr(runtime, "logical_reference", None)
        if callback is None:
            fail("survivor_reference_unavailable")
        facts=sorted(pins.get(dependency['object_id'],())) if dependency['kind']=='learning_artifact' else []
        for fact in facts or [None]:
            options=dict(fact_event_id=fact) if fact else {}
            ref, inherited = callback(dependency["kind"], dependency["object_id"], dependency["role"],
                next(key for key, owner in runtime.owner_mapping.items() if owner == value["owner_id"]),
                skip=(revision["kind"], revision["object_id"]),**options)
            if ref is not None:
                references.append(ref)
                if dependency["role"] == "content":
                    roots.add((ref["kind"], ref["object_id"]))
                    roots.update(_root(root) for root in inherited)
    roots.update(private_roots(value))
    if roots & erased:
        fail("residual_lineage_fenced")
    raw = encode(value)
    canonical_fence = relevant[min(relevant)]
    safe = normalize_revision(revision | dict(schema_version=3, parents=[source_id],
        payload=dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"), refs=references,
        lineage=[dict(kind=kind, object_id=identifier) for kind, identifier in sorted(roots)],
        origin_device_id=canonical_fence["initiator_device_id"], created_at=canonical_fence["created_at"]))
    return safe, value


def validate_replacement(revision, body, original_proof, fences, *, original_revision=None, original_body=None):
    """Check safe-view bytes and typed fence authority; host checks manifest membership."""
    from .sync_learning_stream import validate_payload
    revision = normalize_revision(revision)
    validate_payload(revision, body)
    if revision["schema_version"] != 3 or revision["kind"] != "learning_stream":
        fail("schema")
    proof = {key: item for key, item in original_proof.items() if key not in {"proof_version", "replacement"}}
    _exact(proof, PROOF_FIELDS)
    from .sync_receive import position
    position(proof["position"]); ext._id(proof["group_id"]); ext._hash(proof["revision_id"])
    ext._i(proof["group_member_index"], 0)
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision["workspace_id"])
    if proof["purge_id"] not in known or proof["purge_id"] not in body["replaces"]["purge_ids"]:
        fail("fence_required")
    if (proof["workspace_id"] != revision["workspace_id"] or proof["revision_id"] != body["replaces"]["revision_id"]
            or proof["object"] != dict(kind=revision["kind"], object_id=revision["object_id"])
            or revision["parents"] != [proof["revision_id"]]):
        fail("proof_relationship")
    if type(proof['lineage_path']) is not list or not 1 <= len(proof['lineage_path']) <= 64:
        fail('path')
    roots = [_root(value) for value in proof["lineage_path"]]
    if (not roots or roots[0] not in {_root(root) for root in known[proof["purge_id"]]["target_roots"]}
            or roots[-1] != (revision["kind"], revision["object_id"])):
        fail("proof_relationship")
    if original_proof.get('proof_version') != 2 or 'replacement' not in original_proof:
        fail('proof_version')
    replacement=original_proof['replacement']
    _exact(replacement, {'source_revision_id','revision','source_revision'} if 'source_revision' in replacement else {'source_revision_id','revision'})
    if replacement['source_revision_id']!=proof['revision_id'] or replacement['revision']!=revision:
        fail("proof_relationship")
    if 'source_revision' in replacement:
        original=normalize_revision(replacement['source_revision'])
        if (revision_id(original)!=proof['revision_id'] or original['workspace_id']!=revision['workspace_id']
                or original['kind']!=revision['kind'] or original['object_id']!=revision['object_id']
                or original['schema_version']!=body['replaces']['schema_version']):fail('source_revision')
    for value in body["private_dispositions"]:
        _disposition(value, known)
    _assert_inline(body, {key: known[key] for key in body["replaces"]["purge_ids"] if key in known})
    if set(body["replaces"]["purge_ids"]) - known.keys():
        fail("fence_required")
    erased = {_root(root) for key in body["replaces"]["purge_ids"] for root in known[key]["target_roots"]}
    if erased & {_root(root) for root in revision["lineage"]}:
        fail("residual_lineage_fenced")
    for record in body["private_content"]:
        key = private_key(record["source_table"], record["row"])
        if any(_matching_path(record["source_table"], key, fence, {}) for fence in known.values()):
            fail("residual_body_fenced")
    if original_revision is not None:
        source_id = original_body.get('replaces',{}).get('revision_id') if original_body is not None and original_revision['schema_version'] == 3 else revision_id(original_revision)
        if source_id != proof["revision_id"]:
            fail("source_revision")
        if original_body is None:
            fail("source_revision")
        validate_payload(original_revision, original_body)
        original = _from_v1(original_revision, original_body) if original_revision["schema_version"] == 1 else original_body
        for field in ("owner_id", "id", "aggregate_type", "aggregate_id", "through_version", "base", "commands"):
            if body[field] != original[field]:
                fail("source_facts_changed")
        from .sync_inline_history import expected_events
        if body['events'] != expected_events(original, body.get('inline_dispositions', [])):
            fail('source_facts_changed')
        if not {item['source_event_id'] for item in original.get('inline_dispositions', [])} <= {item['source_event_id'] for item in body.get('inline_dispositions', [])}:
            fail('nonmonotonic_replacement')
        source_rows = {(item["source_event_id"], *_identity(item["source_table"], item["row"])): item for item in original["private_content"]}
        for item in body["private_content"]:
            if source_rows.get((item["source_event_id"], *_identity(item["source_table"], item["row"]))) != item:
                fail("source_private_changed")
    return revision, body


def _load_view(runtime, c, identifier):
    from .sync_learning_stream import _row, validate_payload
    store = runtime.stores['learning']
    row = _row(c, 'SELECT revision_cipher FROM sync_revision WHERE revision_id=?', (identifier,))
    if row is None:
        fail('archive_unavailable')
    revision = parse(store.cipher.open(row['revision_cipher']))
    if revision_id(revision) != identifier:
        fail('archive_integrity')
    row = _row(c, 'SELECT content_cipher FROM sync_payload WHERE sha256=?', (revision['payload']['sha256'],))
    if row is None:
        fail('archive_unavailable')
    body = parse(store.cipher.open(row['content_cipher']))
    validate_payload(revision, body)
    return revision, body


def _event_fingerprint(envelope):
    return (envelope['source_event_hash'], envelope['portable_event_digest'], envelope['source_device_id'])


def _facts(body):
    return {key: body[key] for key in ('owner_id', 'id', 'aggregate_type', 'aggregate_id',
        'through_version', 'base', 'events', 'commands')}


def index_replacement(runtime, c, revision, body, original_proof, fences):
    """Index an already stored verified view inside the host's purge transaction.

    A later safe view replaces this source member's index only after immutable
    facts and monotonic dispositions match. This writes no journal or heads.
    """
    from .sync_learning_stream import _row
    if not c.in_transaction:
        fail('transaction_required')
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, original_proof, known)
    _remaining_safe(runtime, body, known)
    identifier = revision_id(revision)
    stored_revision, stored_body = _load_view(runtime, c, identifier)
    if stored_revision != revision or stored_body != body:
        fail('archive_integrity')
    source = body['replaces']['revision_id']
    prior = _row(c, 'SELECT * FROM sync_history_replacement WHERE source_revision_id=?', (source,))
    if prior is not None and prior['replacement_revision_id'] != identifier:
        old_revision, previous = _load_view(runtime, c, prior['replacement_revision_id'])
        old_sources = {entry['event']['event_id']: (entry['source_event_hash'], entry['source_device_id']) for entry in previous['events']}
        if old_sources != {entry['event']['event_id']: (entry['source_event_hash'], entry['source_device_id']) for entry in body['events']}:
            fail('event_collision')
        validate_replacement(revision, body, original_proof, known, original_revision=old_revision, original_body=previous)
        if (not set(previous['replaces']['purge_ids']) <= set(body['replaces']['purge_ids'])
                or not {_record_requirement(item) for item in previous['private_dispositions']} <=
                       {_record_requirement(item) for item in body['private_dispositions']}):
            fail('nonmonotonic_replacement')
    for envelope in body['events']:
        event_id = envelope['event']['event_id']
        old = _row(c, 'SELECT * FROM sync_history_event WHERE event_id=?', (event_id,))
        if old is not None:
            if (old['source_event_hash'], old['source_device_id']) != (envelope['source_event_hash'], envelope['source_device_id']):
                fail('event_collision')
            if old['portable_event_digest'] != envelope['portable_event_digest']:
                _, previous = _load_view(runtime, c, old['replacement_revision_id'])
                from .sync_inline_history import assert_event_transition
                assert_event_transition(previous, body, event_id)
            if old['replacement_revision_id'] != identifier:
                _, previous = _load_view(runtime, c, old['replacement_revision_id'])
                if previous['replaces']['revision_id'] != source:
                    # Concurrent descendants may include this common event.
                    # Neither may restore a private row disposed by the other.
                    old_disposed = {_record_requirement(item) for item in previous['private_dispositions'] if item['source_event_id'] == event_id}
                    new_disposed = {_record_requirement(item) for item in body['private_dispositions'] if item['source_event_id'] == event_id}
                    if not old_disposed <= new_disposed:
                        fail('nonmonotonic_replacement')
        c.execute('''INSERT INTO sync_history_event VALUES (?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET
            replacement_revision_id=excluded.replacement_revision_id,portable_event_digest=excluded.portable_event_digest''',
            (event_id, identifier, *_event_fingerprint(envelope)))
    c.execute('''INSERT INTO sync_history_replacement VALUES (?,?,?,1) ON CONFLICT(source_revision_id) DO UPDATE SET
        replacement_revision_id=excluded.replacement_revision_id,purge_ids_json=excluded.purge_ids_json''',
        (source, identifier, encode(body['replaces']['purge_ids']).decode()))


def archived_event(runtime, c, event_id):
    """Return one immutable envelope from its verified replacement index."""
    from .sync_learning_stream import _row
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_history_event'").fetchone():
        return None
    indexed = _row(c, 'SELECT * FROM sync_history_event WHERE event_id=?', (event_id,))
    if indexed is None:
        return None
    revision, body = _load_view(runtime, c, indexed['replacement_revision_id'])
    source = _row(c, 'SELECT * FROM sync_history_replacement WHERE source_revision_id=?', (body['replaces']['revision_id'],))
    # An event common to concurrent heads may be indexed by either verified
    # view. Each source member still has its own current replacement pointer.
    if source is None or source['verified'] != 1 or source['replacement_revision_id'] != indexed['replacement_revision_id']:
        fail('archive_unverified')
    known = known_fences(runtime)
    if set(body['replaces']['purge_ids']) - known.keys():
        fail('fence_required')
    for item in body['private_dispositions']:
        _disposition(item, known)
    _remaining_safe(runtime, body, known)
    envelope = next((item for item in body['events'] if item['event']['event_id'] == event_id), None)
    if envelope is None or _event_fingerprint(envelope) != (
            indexed['source_event_hash'], indexed['portable_event_digest'], indexed['source_device_id']):
        fail('event_collision')
    command = next((item for item in body['commands'] if item['id'] == envelope['event']['command_id']), None)
    if command is None:
        fail('archive_integrity')
    return envelope, command, 3


def _condition(table, key, owner):
    fields = list(ext.PRIVATE_SOURCES[table]['key'])
    values = key | dict(owner_id=owner)
    return ' AND '.join(field + '=?' for field in fields), tuple(values[field] for field in fields)


def _seed_row(c, table, value, *, disposed=False):
    from .sync_learning_stream import _row, _insert
    condition, params = _condition(table, private_key(table, value), value['owner_id'])
    previous = _row(c, 'SELECT * FROM ' + table + ' WHERE ' + condition, params)
    if previous is None:
        _insert(c, table, value)
    elif disposed:
        for field in ('event_id', 'fact_event_id', 'session_id', 'privacy', 'created_at'):
            if field in value and previous[field] != value[field]:
                fail('private_collision')
        content = 'content' if table == 'learning_raw_artifact' else 'content_json'
        if previous['purged_at'] is not None:
            if previous[content] is not None or previous['content_hash'] is not None:
                fail('private_collision')
        else:
            c.execute('UPDATE ' + table + ' SET ' + content + '=NULL,content_hash=NULL,purged_at=? WHERE ' + condition,
                (value['purged_at'], *params))
    elif previous != value:
        fail('private_collision')


def seed_private(c, event, body, owner):
    """Preseed exact retained rows and typed purged placeholders before SQL apply."""
    from .sync_learning_stream import _json, _row
    event_id = event['event_id']
    for record in body['private_content']:
        if record['source_event_id'] != event_id:
            continue
        table, row = record['source_table'], record['row'] | dict(owner_id=owner)
        _seed_row(c, table, row)
        # These index rows are normally derived while storing a private body.
        # Preseeding must retain that existing source tracking contract.
        if table in {'learning_graph_private', 'learning_commitment_private'}:
            value = _json(row['content_json'])
            refs = value.get('source_refs', [])
            if table == 'learning_graph_private' and row['kind'] == 'run':
                refs = [dict(kind='outcome', id=item['id'], version=1) for item in value['inputs']]
            source_table = 'learning_graph_source' if table == 'learning_graph_private' else 'learning_commitment_source'
            for ref in refs:
                if ref['kind'] != 'external':
                    c.execute('INSERT OR IGNORE INTO ' + source_table + ' VALUES (?,?,?,?,?,?,?,?)',
                        (owner, row['kind'], row['object_id'], row['revision'], ref['kind'], ref['id'], ref.get('revision', ref.get('version', 1)), event_id))
    for item in body['private_dispositions']:
        if item['source_event_id'] != event_id:
            continue
        table, key, now = item['source_table'], item['key'], item['purged_at']
        row = key | dict(owner_id=owner, content_hash=None, purged_at=now)
        row['content' if table == 'learning_raw_artifact' else 'content_json'] = None
        row['fact_event_id' if table == 'learning_raw_artifact' else 'event_id'] = event_id
        if table == 'learning_raw_artifact':
            payload = _json(event['payload_json'])
            session = payload.get('session_id')
            if session is None:
                from .core.branches import artifact_session
                session = artifact_session(c,event | dict(owner_id=owner),key['artifact_id'])
            row.update(session_id=session, privacy='private', created_at=event['occurred_at'])
        _seed_row(c, table, row, disposed=True)
        tombstone = {'learning_plan_private': ('learning_plan_private_tombstone', ('kind', 'object_id')),
            'learning_path_private': ('learning_path_private_tombstone', ('object_id',)),
            'learning_commitment_private': ('learning_commitment_private_tombstone', ('kind', 'object_id')),
            'learning_coach_private': ('learning_coach_tombstone', ('run_id',))}.get(table)
        if tombstone:
            name, fields = tombstone
            c.execute('INSERT OR IGNORE INTO ' + name + ' VALUES (' + ','.join('?' for _ in range(len(fields) + 2)) + ')',
                (owner, *[key[field] for field in fields], now))


def finish_dispositions(c, body, owner):
    """Apply existing typed erasure projection after all source facts exist."""
    seen = set()
    for item in body['private_dispositions']:
        table, key, now = item['source_table'], item['key'], item['purged_at']
        identity = _identity(table, key)
        if identity in seen:
            continue
        seen.add(identity)
        if table == 'learning_raw_artifact':
            c.execute("UPDATE learning_artifact SET visibility='purged',evidence_status='invalidated' WHERE owner_id=? AND id=?", (owner, key['artifact_id']))
        elif table == 'learning_graph_private':
            # Do not expand the verified private closure here. Existing graph
            # erasure can cascade into other streams; the host already supplied
            # those dispositions and projects their own safe views atomically.
            root = item['lineage_path'][0]
            direct = (root['kind'], root['object_id']) == ('graph_' + key['kind'], key['object_id'])
            if key['kind'] == 'candidate' and root['kind'] == 'graph_run':
                direct = c.execute('SELECT 1 FROM learning_graph_candidate WHERE owner_id=? AND id=? AND run_id=?',
                    (owner, key['object_id'], root['object_id'])).fetchone() is not None
            # Erasing copied rationale does not revoke an adopted structural
            # relation, nor rewrite the recorded result of its analysis run.
            if direct:
                projection = {'relation': 'learning_outcome_relation', 'run': 'learning_graph_run', 'candidate': 'learning_graph_candidate'}[key['kind']]
                reason = "reason='content_purged'," if key['kind'] == 'run' else ''
                c.execute("UPDATE " + projection + " SET status='purged'," + reason + "purged_at=COALESCE(purged_at,?) WHERE owner_id=? AND id=?", (now, owner, key['object_id']))
        elif table == 'learning_path_private':
            c.execute("UPDATE learning_path_draft SET status='purged',purged_at=COALESCE(purged_at,?) WHERE owner_id=? AND id=?", (now, owner, key['object_id']))
            c.execute('UPDATE learning_path_version SET purged_at=COALESCE(purged_at,?) WHERE owner_id=? AND private_object_id=?', (now, owner, key['object_id']))
        elif table == 'learning_plan_private':
            # Titles are projection copies of the erased private body.
            from .core.plan_organization import CLEARED_TITLE
            name = 'learning_plan' if key['kind'] == 'plan' else 'learning_module'
            c.execute('UPDATE ' + name + ' SET title=?,description=? WHERE owner_id=? AND id=?', (CLEARED_TITLE, '', owner, key['object_id']))
        elif table == 'learning_commitment_private':
            projection = {'draft': 'learning_commitment_draft', 'run': 'learning_commitment_run', 'feedback': 'learning_session_feedback'}[key['kind']]
            assignment = "status='purged'," if key['kind'] != 'feedback' else ''
            c.execute('UPDATE ' + projection + ' SET ' + assignment + 'purged_at=COALESCE(purged_at,?) WHERE owner_id=? AND id=?', (now, owner, key['object_id']))
        elif table == 'learning_coach_private':
            c.execute("UPDATE learning_coach_run SET status='purged',reason='content_purged',purged_at=COALESCE(purged_at,?),provider_snapshot_json='{}' WHERE owner_id=? AND id=?", (now, owner, key['run_id']))
    from .sync_inline_history import finish_inline
    finish_inline(c, body, owner)


def project(runtime, c, revision, body, local_owner, original_proof, fences):
    """Project only a fence-authorized replacement; never run a command/model."""
    from .sync_learning_stream import _project_stream_v2
    known = known_fences(runtime, *(list(fences.values()) if type(fences) is dict else fences))
    revision, body = validate_replacement(revision, body, original_proof, known)
    _remaining_safe(runtime, body, known)
    if not c.in_transaction:
        fail('transaction_required')
    ext._id(local_owner)
    if c.execute('SELECT 1 FROM local_identity WHERE id=?', (local_owner,)).fetchone() is None:
        fail('local_owner_missing')
    owner = c.execute('SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?', (local_owner,)).fetchone()
    if owner is None or owner[0] != body['owner_id']:
        fail('owner_mismatch')
    from .sync_inline_history import erase_inline_plan, finish_inline
    inline_events = {}
    for disposition in body.get('inline_dispositions', []):
        plan_id = disposition['lineage_path'][0]['object_id']
        inline_events.setdefault(plan_id, []).append(disposition)
    for plan_id, dispositions in inline_events.items():
        erase_inline_plan(runtime, c, local_owner, plan_id, dispositions[0]['purged_at'],
            event_ids={item['source_event_id'] for item in dispositions})
    _project_stream_v2(c, revision, body, local_owner, private_dispositions=body['private_dispositions'],purge_fences=known.values())
    finish_inline(c, body, local_owner)


def replay_dispositions(runtime, c, owner, events):
    """Restore purge projections from indexed verified views after Core replay."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='sync_history_event'").fetchone():
        return
    views = set()
    for event in events:
        row = c.execute('SELECT replacement_revision_id FROM sync_history_event WHERE event_id=?', (event['event_id'],)).fetchone()
        if row is None:
            continue
        if runtime is None:
            fail('archive_unavailable')
        # This checks the exact event fingerprint and all current fences before
        # any view is allowed to become reachable during replay.
        archived_event(runtime, c, event['event_id'])
        views.add(row[0])
    for identifier in sorted(views):
        _, body = _load_view(runtime, c, identifier)
        if runtime.owner_mapping.get(owner) != body['owner_id']:
            fail('owner_mismatch')
        finish_dispositions(c, body, owner)

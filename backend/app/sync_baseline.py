"""Read-only inventory for an explicitly approved first Sync V3 baseline.

Counts describe SQL source rows, not successfully captured revisions. Settings
in credential stores have their own preview and are deliberately not opened.
No adapter, store constructor, capture, migration or purge runs in this module.
"""
from __future__ import annotations

import hashlib
import math
from contextlib import ExitStack, contextmanager

from .sync_canonical import encode, parse
from .sync_registry import SyncRegistryError, _setting_paths, load_registry, validate_schema_coverage


# Constructor preflight uses these explicit source scopes before auto-enrolling
# a domain. Several scopes share Core/evidence source tables intentionally.
# Identity rows are separate: every fresh host already has a default profile.
BOOTSTRAP_SCOPES = {"main": ("local_identity",), "learning": ()}
SCOPES = {
    "main": {
        "conversation": ("conversation", "message", "conversation_link", "context_snapshot"),
        "ordinary_answer": ("ai_run",),
        "conversation_title_run": ("conversation_title_run",),
        "legacy_plan": ("learning_goal", "subject", "topic", "task"),
        "legacy_study_session": ("study_session",),
        "dashboard_layout": ("layout_config", "layout_template"),
    },
    "learning": {
        "learning_stream": (
            "learning_event", "learning_command", "learning_action", "learning_outcome",
            "learning_setup", "learning_goal", "learning_plan", "learning_module",
            "learning_action_link", "learning_action_removal", "learning_delegation",
            "learning_contract_version", "learning_session", "learning_artifact", "learning_raw_artifact",
            "learning_plan_organization", "learning_plan_child", "learning_plan_private",
            "learning_plan_private_tombstone", "learning_plan_path_state", "learning_path_draft",
            "learning_path_version", "learning_path_checkpoint", "learning_path_decision",
            "learning_path_private", "learning_path_private_tombstone", "learning_plan_commitment_state",
            "learning_commitment_draft", "learning_commitment_version", "learning_commitment_item",
            "learning_commitment_availability", "learning_commitment_execution", "learning_commitment_run",
            "learning_commitment_private", "learning_commitment_private_tombstone", "learning_commitment_source",
            "learning_session_feedback", "learning_session_feedback_history", "learning_outcome_kind",
            "learning_outcome_relation", "learning_outcome_relation_history", "learning_graph_run",
            "learning_graph_candidate", "learning_graph_source", "learning_graph_private",
            "learning_coach_settings", "learning_coach_signal", "learning_coach_run", "learning_coach_candidate",
            "learning_coach_run_source", "learning_coach_consumed", "learning_coach_decision",
            "learning_coach_private", "learning_coach_tombstone",
        ),
        "standard_package": ("learning_standard_package", "learning_criterion_version"),
        "criterion_availability": ("learning_criterion_availability",),
        "material_version": ("learning_task_material", "learning_material_original"),
        "material_membership": ("learning_material_library", "learning_material_link"),
        "material_ocr": ("learning_material_ocr",),
        "verification": ("learning_verification", "learning_verification_submission", "learning_verification_evaluation"),
        "question_discussion": ("learning_question_discussion", "learning_discussion_turn", "learning_discussion_dependency"),
        "targeted_practice": ("learning_practice", "learning_practice_attempt", "learning_practice_run"),
        "learning_analysis_run": ("learning_analysis_run",),
        "learning_completion": ("learning_completion", "learning_completion_review"),
        "learning_delayed_follow_up": ("learning_delayed_follow_up", "learning_delayed_attempt", "learning_delayed_view"),
        "learning_evidence_stream": (
            "learning_evidence_event", "learning_evidence_claim", "learning_review_action",
            "learning_batch_review_action", "learning_claim_replacement", "learning_evidence_follow_up",
            "learning_derived_state_history", "learning_revisit_item", "learning_evidence_private_content",
        ),
        "reading_state": ("learning_conversation_current_state",),
        "learning_room_link": ("learning_room_conversation",),
        "coach_conversation_role": ("learning_coach_conversation",),
        "coach_reminder": ("learning_coach_reminder",),
        "learning_return_review": ("learning_return_review",),
        "learning_usage_event": ("learning_usage_event",),
        "study_clock_period": ("study_clock_period", "study_clock_interval"),
        "reminder_preferences": ("learning_coach_reminder_settings",),
    },
}


def _fail(reason, location=""):
    raise SyncRegistryError("baseline_" + reason, location)


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _binding(workspace, device, mapping):
    if (type(workspace) is not str or not workspace.strip() or type(device) is not str or not device.strip()
            or type(mapping) is not dict or not mapping
            or any(type(k) is not str or not k.strip() or type(v) is not str or not v.strip() for k, v in mapping.items())
            or len(set(mapping.values())) != len(mapping)):
        _fail("owner_binding")
    return [workspace, device, [[key, value] for key, value in sorted(mapping.items())]]


@contextmanager
def _locked(materials):
    # Use the host's existing locks; acquiring a new WorkspaceGate would create
    # files and could interfere with a live host's lifetime ownership.
    databases = {"main": materials.conversations.database, "learning": materials.db}
    with ExitStack() as stack:
        gate = getattr(materials, "workspace_gate", None)
        runtime = getattr(materials, "sync_capture", None)
        if runtime is not None and hasattr(runtime, "access"):
            stack.enter_context(runtime.access())
        elif gate is not None:
            stack.enter_context(gate.access())
        stack.enter_context(materials.lock)
        for partition in ("main", "learning"):
            stack.enter_context(databases[partition]._lock)
        yield {partition: db.connection for partition, db in databases.items()}


def _schemas(connections, registry):
    for partition, c in connections.items():
        names = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        validate_schema_coverage(c, partition, registry, with_sync_metadata="sync_identity" in names)
        classified = {table for table, entry in registry["partitions"][partition]["tables"].items()
                      if entry["classification"] == "sync"}
        covered = set(BOOTSTRAP_SCOPES[partition]).union(*map(set, SCOPES[partition].values()))
        if covered != classified:
            _fail("source_scope_coverage", partition)


def _owner(c, partition, table, row):
    if table == "layout_template" and row["identity_id"] is None and row["is_system"] == 1:
        return None
    if table == "local_identity":
        return row["id"]
    if "owner_id" in row:
        return row["owner_id"]
    if "identity_id" in row:
        return row["identity_id"]
    # Only these registry-declared ownership paths are supported. No owner or
    # wire kind is inferred from a remotely supplied SQL identifier.
    paths = {
        ("main", "message"): ("SELECT identity_id FROM conversation WHERE id=?", "conversation_id"),
        ("main", "context_snapshot"): ("SELECT identity_id FROM conversation WHERE id=?", "conversation_id"),
        ("main", "conversation_link"): ("SELECT identity_id FROM conversation WHERE id=?", "conversation_id"),
        ("main", "subject"): ("SELECT identity_id FROM learning_goal WHERE id=?", "goal_id"),
        ("main", "topic"): ("SELECT g.identity_id FROM learning_goal g JOIN subject s ON s.goal_id=g.id WHERE s.id=?", "subject_id"),
        ("main", "task"): ("SELECT g.identity_id FROM learning_goal g JOIN subject s ON s.goal_id=g.id JOIN topic t ON t.subject_id=s.id WHERE t.id=?", "topic_id"),
        ("learning", "learning_discussion_turn"): ("SELECT owner_id FROM learning_question_discussion WHERE id=?", "discussion_id"),
        ("learning", "learning_discussion_dependency"): ("SELECT owner_id FROM learning_question_discussion WHERE id=?", "discussion_id"),
        ("learning", "learning_material_original"): ("SELECT owner_id FROM learning_task_material WHERE id=?", "version_id"),
        ("learning", "study_clock_interval"): ("SELECT owner_id FROM study_clock_period WHERE id=?", "period_id"),
    }
    path = paths.get((partition, table))
    if path is None:
        _fail("owner_path", partition + "." + table)
    result = c.execute(path[0], (row[path[1]],)).fetchone()
    if result is None or result[0] is None:
        _fail("owner_missing", partition + "." + table)
    return result[0]


def _cleared(row, table):
    return (row.get("purged_at") is not None or table.endswith("tombstone")
            or row.get("status") == "purged" or row.get("visibility") == "purged"
            or row.get("error_kind") == "content_purged")


def _value(value):
    if value is None:
        return ["null"]
    if type(value) is bytes:
        return ["blob", len(value), hashlib.sha256(value).hexdigest()]
    if type(value) is str:
        return ["text", value]
    if type(value) is int:
        return ["integer", str(value)]
    if type(value) is float and math.isfinite(value):
        return ["real", value.hex()]
    _fail("value_type")


def _field(value, definition, location):
    nested = definition.get("nested_fields")
    if not nested:
        return _value(value)
    # The one currently declared nested SQL field is reminder preferences.
    # Local activation and permissions must not change this source approval.
    try:
        body = parse(value.encode())
    except (ValueError, TypeError, AttributeError):
        _fail("nested_value", location)
    roots = {key: field for key, field in nested.items() if "." not in key and "[" not in key}
    if type(body) is not dict or set(body) - set(roots) or any(path not in nested for path in _setting_paths(body)):
        _fail("unclassified_nested_field", location)
    return ["json", {key: body[key] for key, field in sorted(roots.items())
                     if field["classification"] == "sync" and key in body}]


def _inventory(connections, registry, mapping):
    result = {}
    for partition, c in connections.items():
        result[partition] = {}
        for table, entry in sorted(registry["partitions"][partition]["tables"].items()):
            if entry["classification"] != "sync":
                continue
            order = ",".join(_quote(key) for key in entry["stable_id"]["columns"])
            cursor = c.execute("SELECT * FROM " + _quote(table) + " ORDER BY " + order)
            columns = [field[0] for field in cursor.description]
            rows = []
            for values in cursor:
                row = dict(zip(columns, values))
                owner = _owner(c, partition, table, row)
                if owner is None:
                    if table == "layout_template" and row["identity_id"] is None and row["is_system"] == 1:
                        continue
                    _fail("owner_missing", partition + "." + table)
                if owner not in mapping:
                    _fail("owner_unmapped", partition + "." + table)
                rows.append(row)
            result[partition][table] = rows
    return result


def preview(materials, workspace_id, device_id, owner_mapping):
    """Return a value-free approval digest and explicit source/cleared counts."""
    binding = _binding(workspace_id, device_id, owner_mapping)
    registry = load_registry()
    digest = hashlib.sha256(b"nautilus/baseline-preview/1\0" + encode(binding))
    counts, purged_counts, cleared, profiles = {}, {}, [], []
    with _locked(materials) as connections:
        _schemas(connections, registry)
        data = _inventory(connections, registry, owner_mapping)
        for partition, tables in data.items():
            counts[partition], purged_counts[partition] = {}, {}
            for table, rows in tables.items():
                entry = registry["partitions"][partition]["tables"][table]
                fields = [(name, definition) for name, definition in sorted(entry["columns"].items())
                          if definition["classification"] == "sync"]
                counts[partition][table] = len(rows)
                purged_counts[partition][table] = 0
                digest.update(encode([partition, table, [name for name, _ in fields], len(rows)]))
                for row in rows:
                    digest.update(encode([_field(row[name], definition, partition + "." + table + "." + name)
                                          for name, definition in fields]))
                    if table == "local_identity":
                        profiles.append(dict(partition=partition, owner_id=row["id"]))
                    if _cleared(row, table):
                        purged_counts[partition][table] += 1
                        cleared.append(dict(partition=partition, source_table=table,
                            key={name: row[name] for name in entry["stable_id"]["columns"]}))
        from types import SimpleNamespace
        from .sync_baseline_purges import _prepare
        purge_plan = _prepare(SimpleNamespace(workspace=workspace_id, owner_mapping=dict(owner_mapping),
            databases={partition:SimpleNamespace(connection=c) for partition,c in connections.items()}))
        digest.update(encode(["legacy_sql_purges", purge_plan['digest']]))
    return dict(digest=digest.hexdigest(), counts=counts, purged_counts=purged_counts,
                cleared=cleared, bootstrap_profiles=profiles, settings_included=False,
                legacy_purge_digest=purge_plan['digest'], legacy_purge_count=len(purge_plan['authorities']),
                legacy_purge_blocked=purge_plan['blocked'])


def capture_keys(runtime):
    """Enumerate local capture keys; adapters decide active/closed portability.

    Cleared aggregates with a native retained-history codec are included. The
    approval plan and typed codec must prove their exact erasure scope first.
    """
    _binding(runtime.workspace, runtime.device, runtime.owner_mapping)
    registry = load_registry()
    with _locked(runtime.materials) as connections:
        _schemas(connections, registry)
        data = _inventory(connections, registry, runtime.owner_mapping)
        main, learning = data["main"], data["learning"]
        keys = set()

        def typed(partition, owner, kind, identifier):
            keys.add(("typed", encode([owner, kind, identifier]).decode(), partition))

        def rows(table, kind, identifier="id", partition="learning"):
            from .sync_native_history import KINDS
            for row in data[partition][table]:
                if kind in KINDS or not _cleared(row, table):
                    typed(partition, row.get("owner_id", row.get("identity_id")), kind, row[identifier])

        for row in main["local_identity"]:
            typed("main", row["id"], "display_profile", row["id"])
        for owner in {row["identity_id"] for row in main["layout_config"] + main["layout_template"]}:
            typed("main", owner, "dashboard_layout", owner)
        rows("learning_goal", "legacy_plan", partition="main")
        rows("study_session", "legacy_study_session", partition="main")
        for row in main["conversation"]:
            typed("main", row["identity_id"], "conversation_identity", row["id"])
            keys.add(("conversation", row["id"], "main"))
        for row in main["ai_run"]:
            keys.add(("answer", row["id"], "main"))
        rows("conversation_title_run", "conversation_title_run", partition="main")
        for row in learning["learning_event"]:
            keys.add(("core", encode([row["owner_id"], row["aggregate_type"], row["aggregate_id"]]).decode(), "learning"))
        for row in learning["learning_standard_package"]:
            keys.add(("standard", row["id"], "learning"))
        rows("learning_criterion_availability", "criterion_availability", "criterion_id")
        for row in learning["learning_task_material"]:
            keys.add(("material", row["id"], "learning"))
            typed("learning", row["owner_id"], "material_membership", row["material_id"])
        rows("learning_material_ocr", "material_ocr")
        for row in learning["learning_verification"]:
            typed("learning", row["owner_id"], "verification_identity", row["id"])
            typed("learning", row["owner_id"], "verification", row["id"])
        rows("learning_verification_submission", "verification_submission_source")
        for row in learning["learning_question_discussion"]:
            typed("learning", row["owner_id"], "question_discussion", row["id"])
        for row in learning["learning_practice"]:
            typed("learning", row["owner_id"], "targeted_practice", row["id"])
        rows("learning_analysis_run", "learning_analysis_run")
        rows("learning_completion", "learning_completion")
        for row in learning["learning_delayed_follow_up"]:
            typed("learning", row["owner_id"], "learning_delayed_follow_up", row["id"])
        # One actual event ID represents each stream on the normal capture
        # path. The queue-only path uses the explicit local pseudo-kind.
        streams = set()
        for row in learning["learning_evidence_event"]:
            if row["aggregate_type"] == "state":
                payload = parse(row["payload_json"].encode())
                identifier = ["state", payload["criterion_id"], payload["dimension_id"]]
            else:
                identifier = [row["aggregate_type"], row["aggregate_id"]]
            if identifier[0] not in {"claim", "review", "follow_up", "state"}:
                _fail("evidence_stream_kind")
            stream = (row["owner_id"], encode(identifier))
            if stream not in streams:
                typed("learning", row["owner_id"], "learning_evidence_stream", row["id"])
                streams.add(stream)
        for row in learning["learning_revisit_item"]:
            kind = {"questioned_claim": "claim", "supplemental_verification": "follow_up", "insufficient_state": "state"}.get(row["source_kind"])
            if kind is None:
                _fail("evidence_projection_kind")
            identifier = [kind, row["criterion_id"], row["dimension_id"]] if kind == "state" else [kind, row["source_id"]]
            if (row["owner_id"], encode(identifier)) not in streams:
                typed("learning", row["owner_id"], "evidence_projection", identifier)
        for row in learning["learning_conversation_current_state"]:
            typed("learning", row["owner_id"], "reading_state", [row["kind"], row["scope_id"]])
        rows("learning_room_conversation", "learning_room_link", "conversation_id")
        rows("learning_coach_conversation", "coach_conversation_role", "conversation_id")
        for table in ("learning_coach_reminder", "learning_return_review", "learning_usage_event"):
            rows(table, "coach_reminder" if table == "learning_coach_reminder" else table)
        for row in learning["study_clock_period"]:
            keys.add(("clock", row["id"], "learning"))
        for row in learning["learning_coach_reminder_settings"]:
            keys.add(("reminders", row["owner_id"], "learning"))
        return sorted(keys)

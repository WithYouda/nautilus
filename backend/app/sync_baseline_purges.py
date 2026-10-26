"""Import provable pre-Sync SQL erasures during approved first enrollment.

``prepare`` is read-only and returns provenance, never a network fence. The
caller approves its digest together with the ordinary baseline inventory.
``install_scope`` runs inside that baseline SourceUnit before history capture.
The host may overlay the corresponding fences for capture while retaining the
closed writer barrier. After SQL commit/recovery, ``activate`` accepts the
host-built legacy-origin fences before the host permits exports. The external
ledger is deliberately not part of the rollback-only SQL preparation phase.

No filesystem receipt, original text, hypothetical pre-erasure Revision, or
network/backup erasure receipt is reconstructed here.
"""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
import hashlib

from . import sync_baseline, sync_purge_scope
from .sync_canonical import encode, parse
from .sync_event_ext import PRIVATE_SOURCES, _id, _instant
from .sync_history_redaction import endpoint, private_key
from .sync_storage import SyncStorageError


def fail(reason):
    raise SyncStorageError("sync_baseline_purges_" + reason)


def _hash(value):
    return hashlib.sha256(encode(value)).hexdigest()


def _tables(c):
    return {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _rows(c, table, fields, where="", args=()):
    # All identifiers are module-owned constants or actual schema column names.
    return [dict(row) for row in c.execute("SELECT " + ",".join('"' + name + '"' for name in fields) +
        ' FROM "' + table + '"' + (" WHERE " + where if where else ""), args)]


def _native_domains(c, names, authorities, root_for, block):
    """Retained tombstones and explicit FK edges, never erased ancestry.

    Private SQL columns are inspected only through fixed eraser-sentinel
    predicates. The returned approval descriptor contains metadata and IDs.
    """
    resolved, checked = set(), set()

    def rows(table, fields, scrubbed="1"):
        if table not in names:
            return []
        return [dict(row) for row in c.execute("SELECT " + ",".join(fields) + ",(" + scrubbed + ") AS scrubbed FROM " + table)]

    def proof(table, row):
        return dict(source_table=table, key={key: value for key, value in row.items() if key not in {"owner_id", "scrubbed", "purged_at"}},
            purged_at=row.get("purged_at"))

    def reject(table, row, reason):
        identifier = row.get("id", row.get("event_id"))
        checked.add((table, identifier))
        block(table, {"event_id" if "event_id" in row and "id" not in row else "id": identifier}, reason)

    def attach(authority, table, row, domain, path=None):
        if authority is None:
            return
        value = authorities[authority]
        identifier = row["id"]
        value["scopes"]["learning"][domain].append(dict(source_table=table, key={"id": identifier},
            lineage_path=path or [value["target_roots"][0], dict(kind=table, object_id=identifier)]))
        value["evidence"].append(proof(table, row))
        resolved.add((table, identifier))

    def own(table, row, kind, children, domain):
        checked.add((table, row["id"]))
        if not row["scrubbed"] or any(not child["scrubbed"] or child.get("owner_id", row["owner_id"]) != row["owner_id"]
                or "purged_at" in child and child["purged_at"] != row["purged_at"] for _, child in children):
            reject(table, row, "incomplete_domain_erasure")
            return None
        authority = root_for(row["owner_id"], kind, row["id"], row["purged_at"], proof(table, row))
        attach(authority, table, row, domain)
        for child_table, child in children:
            attach(authority, child_table, child, domain)
        return authority

    verifications = rows("learning_verification", ("id", "owner_id", "action_id", "delegation_id", "session_id", "purged_at", "latest_submission_id"),
        "json(answer_key_json)='{}' AND json(challenge_json)='{}' AND submission_json IS NULL AND result_json IS NULL "
        "AND json_type(contract_snapshot_json)='object' AND json_extract(contract_snapshot_json,'$.version')=0 "
        "AND json_extract(contract_snapshot_json,'$.stop_conditions')='' AND (SELECT count(*) FROM json_each(contract_snapshot_json))=2")
    submissions = rows("learning_verification_submission", ("id", "owner_id", "verification_id", "artifact_id", "purged_at"), "json(content_json)='{}'")
    evaluations = rows("learning_verification_evaluation", ("id", "owner_id", "submission_id", "reason"),
        "result_json IS NULL AND reason='content_purged'")
    by_submission = {row["id"]: row for row in submissions}
    by_verification = {row["id"]: row for row in verifications}

    def verification_source(row):
        delegation = c.execute("SELECT action_id FROM learning_delegation WHERE id=? AND owner_id=?", (row["delegation_id"], row["owner_id"])).fetchone()
        session = c.execute("SELECT delegation_id FROM learning_session WHERE id=? AND owner_id=?", (row["session_id"], row["owner_id"])).fetchone() if row["session_id"] else None
        return (delegation is not None and delegation[0] == row["action_id"] and
            (row["session_id"] is None or session is not None and session[0] == row["delegation_id"]))

    def assessment_source(table, row):
        saved = by_submission.get(row["submission_id"])
        parent = by_verification.get(row["verification_id"])
        evaluation = next((item for item in evaluations if item["id"] == row["evaluation_id"]), None) if row["evaluation_id"] else None
        valid = (saved is not None and parent is not None and saved["owner_id"] == row["owner_id"] == parent["owner_id"]
            and saved["verification_id"] == parent["id"] and verification_source(parent)
            and (row["evaluation_id"] is None or evaluation is not None and evaluation["owner_id"] == row["owner_id"] and evaluation["submission_id"] == saved["id"]))
        if not valid:
            reject(table, row, "assessment_source_unavailable")
        return valid

    for row in verifications:
        if row["purged_at"] is None:
            continue
        if not verification_source(row) or row["latest_submission_id"] is not None and (row["latest_submission_id"] not in by_submission or by_submission[row["latest_submission_id"]]["verification_id"] != row["id"]):
            reject("learning_verification", row, "verification_source_unavailable")
            continue
        children = [("learning_verification_submission", child) for child in submissions if child["verification_id"] == row["id"]]
        ids = {child["id"] for _, child in children}
        children += [("learning_verification_evaluation", child) for child in evaluations if child["submission_id"] in ids]
        own("learning_verification", row, "verification", children, "assessment")
    for row in submissions:
        if row["purged_at"] is None or ("learning_verification_submission", row["id"]) in resolved:
            continue
        authority = authorities.get((row["owner_id"], "learning_artifact", row["artifact_id"]))
        key = (row["owner_id"], "learning_artifact", row["artifact_id"]) if authority else None
        children = [child for child in evaluations if child["submission_id"] == row["id"]]
        parent = by_verification.get(row["verification_id"])
        if (key is None or parent is None or parent["owner_id"] != row["owner_id"] or not verification_source(parent)
                or authority["created_at"] != row["purged_at"] or not row["scrubbed"] or
                any(not child["scrubbed"] or child["owner_id"] != row["owner_id"] for child in children)):
            reject("learning_verification_submission", row, "submission_root_unavailable")
            continue
        attach(key, "learning_verification_submission", row, "assessment")
        for child in children:
            attach(key, "learning_verification_evaluation", child, "assessment")
    for row in evaluations:
        if row["reason"] == "content_purged" and ("learning_verification_evaluation", row["id"]) not in resolved:
            reject("learning_verification_evaluation", row, "submission_root_unavailable")

    discussions = rows("learning_question_discussion", ("id", "owner_id", "verification_id", "submission_id", "evaluation_id", "purged_at"), "title IS NULL AND title_source='source'")
    turns = rows("learning_discussion_turn", ("id", "discussion_id", "status", "finished_at"),
        "status='purged' AND reason='content_purged' AND user_content IS NULL AND assistant_content IS NULL "
        "AND reasoning_content IS NULL AND json(sources_json)='[]' AND json(provider_snapshot_json)='{}'")
    for row in discussions:
        if row["purged_at"] is not None and assessment_source("learning_question_discussion", row):
            own("learning_question_discussion", row, "question_discussion",
                [("learning_discussion_turn", child) for child in turns if child["discussion_id"] == row["id"]], "assessment")
    for row in turns:
        if row["status"] == "purged" and ("learning_discussion_turn", row["id"]) not in resolved:
            reject("learning_discussion_turn", row, "partial_discussion_source_unavailable")

    practices = rows("learning_practice", ("id", "owner_id", "verification_id", "submission_id", "evaluation_id", "purged_at", "status"),
        "status='purged' AND reason='content_purged' AND request_json IS NULL AND request_fingerprint IS NULL "
        "AND contract_snapshot_json IS NULL AND content_json IS NULL AND provider_name IS NULL AND model IS NULL")
    attempts = rows("learning_practice_attempt", ("id", "owner_id", "practice_id", "purged_at"),
        "answer IS NULL AND condition_json IS NULL AND request_fingerprint IS NULL")
    runs = rows("learning_practice_run", ("id", "owner_id", "practice_id", "purged_at", "status"),
        "status='failed' AND reason='content_purged' AND result_json IS NULL AND provider_name IS NULL AND model IS NULL AND displayed_at IS NULL")
    for row in practices:
        if row["purged_at"] is not None and assessment_source("learning_practice", row):
            own("learning_practice", row, "targeted_practice",
                [(table, child) for table, collection in (("learning_practice_attempt", attempts), ("learning_practice_run", runs))
                    for child in collection if child["practice_id"] == row["id"]], "assessment")
    for table, collection in (("learning_practice_attempt", attempts), ("learning_practice_run", runs)):
        for row in collection:
            if row["purged_at"] is not None and (table, row["id"]) not in resolved:
                reject(table, row, "practice_root_unavailable")

    completions = rows("learning_completion", ("id", "owner_id", "action_id", "delegation_id", "purged_at"),
        "content_json IS NULL AND contract_snapshot_json IS NULL AND request_fingerprint IS NULL")
    reviews = rows("learning_completion_review", ("id", "owner_id", "completion_id", "status", "reason", "finished_at"),
        "status='failed' AND reason='completion_content_deleted' AND result_json IS NULL AND user_response IS NULL "
        "AND provider_name IS NULL AND model IS NULL")
    for row in completions:
        if row["purged_at"] is not None:
            delegation = c.execute("SELECT action_id FROM learning_delegation WHERE id=? AND owner_id=?", (row["delegation_id"], row["owner_id"])).fetchone()
            if delegation is None or delegation[0] != row["action_id"]:
                reject("learning_completion", row, "completion_source_unavailable")
                continue
            own("learning_completion", row, "learning_completion",
                [("learning_completion_review", child) for child in reviews if child["completion_id"] == row["id"]], "outcome")
    for row in reviews:
        if row["reason"] == "completion_content_deleted" and ("learning_completion_review", row["id"]) not in resolved:
            reject("learning_completion_review", row, "completion_root_unavailable")

    delayed = rows("learning_delayed_follow_up", ("id", "owner_id", "source_artifact_id", "source_content_version", "source_fact_event_id", "delegation_id", "outcome_id", "purged_at"),
        "status='purged' AND standard_snapshot_json IS NULL AND request_fingerprint IS NULL AND history_json IS NULL "
        "AND due_at IS NULL AND timezone IS NULL AND arranged_at IS NULL AND started_at IS NULL")
    delay_attempts = rows("learning_delayed_attempt", ("id", "owner_id", "follow_up_id", "purged_at"),
        "answers_json IS NULL AND user_report IS NULL AND condition_json IS NULL AND submit_fingerprint IS NULL AND result_json IS NULL AND check_status='not_checked'")
    views = rows("learning_delayed_view", ("id", "owner_id", "follow_up_id", "attempt_id", "purged_at"),
        "provided_at IS NULL AND displayed_at IS NULL AND after_arranging IS NULL")
    for row in delayed:
        if row["purged_at"] is None:
            continue
        raw = c.execute("SELECT r.session_id FROM learning_raw_artifact r JOIN learning_session s ON s.id=r.session_id AND s.owner_id=r.owner_id "
            "JOIN learning_delegation d ON d.id=s.delegation_id AND d.owner_id=s.owner_id "
            "WHERE r.owner_id=? AND r.artifact_id=? AND r.content_version=? AND r.fact_event_id=? AND d.id=? AND d.outcome_id=?",
            (row["owner_id"], row["source_artifact_id"], row["source_content_version"], row["source_fact_event_id"], row["delegation_id"], row["outcome_id"])).fetchone()
        if raw is None:
            reject("learning_delayed_follow_up", row, "delayed_source_fact_unavailable")
            continue
        children = [(table, child) for table, collection in (("learning_delayed_attempt", delay_attempts), ("learning_delayed_view", views))
            for child in collection if child["follow_up_id"] == row["id"]]
        ids = {child["id"] for table, child in children if table == "learning_delayed_attempt"}
        if any(child["attempt_id"] not in ids for table, child in children if table == "learning_delayed_view"):
            reject("learning_delayed_follow_up", row, "delayed_attempt_unavailable")
            continue
        own("learning_delayed_follow_up", row, "learning_delayed_follow_up", children, "outcome")
    for table, collection in (("learning_delayed_attempt", delay_attempts), ("learning_delayed_view", views)):
        for row in collection:
            if row["purged_at"] is not None and (table, row["id"]) not in resolved:
                reject(table, row, "delayed_root_unavailable")

    # Evidence erasure leaves no claim timestamp. The exact retained raw fact
    # and analysis run bind that claim to an already proved artifact tombstone.
    claims = rows("learning_evidence_claim", ("id", "owner_id", "artifact_id", "content_version", "fact_event_id", "analysis_run_id", "criterion_id", "status", "verification_method"),
        "status='invalidated' AND verification_method='redacted' AND statement='内容已彻底删除' AND scope='artifact'")
    by_claim = {row["id"]: row for row in claims}

    def claim_fact(row, *, erased=False):
        return c.execute("SELECT 1 FROM learning_raw_artifact r JOIN learning_analysis_run a ON a.owner_id=r.owner_id "
            "AND a.artifact_id=r.artifact_id AND a.content_version=r.content_version AND a.fact_event_id=r.fact_event_id "
            "WHERE r.owner_id=? AND r.artifact_id=? AND r.content_version=? AND r.fact_event_id=? AND a.id=? AND a.criterion_id=? " +
            ("AND r.purged_at IS NOT NULL AND r.content IS NULL AND r.content_hash IS NULL" if erased else ""),
            (row["owner_id"], row["artifact_id"], row["content_version"], row["fact_event_id"], row["analysis_run_id"], row["criterion_id"])).fetchone() is not None

    def identifiers(raw, table, row):
        try:
            values = parse(raw.encode())
            if type(values) is not list or not values or len(values) != len(set(values)):
                raise ValueError("identities")
            for identifier in values:
                _id(identifier)
            return values
        except (ValueError, TypeError, AttributeError, SyncStorageError):
            reject(table, row, "evidence_claim_binding_invalid")
            return []

    claim_roots = {}
    for row in claims:
        if row["status"] != "invalidated" or row["verification_method"] != "redacted":
            continue
        root = (row["owner_id"], "learning_artifact", row["artifact_id"])
        if not row["scrubbed"] or root not in authorities or not claim_fact(row, erased=True):
            reject("learning_evidence_claim", row, "evidence_source_fact_unavailable")
            continue
        value = authorities[root]
        value["scopes"]["learning"]["evidence"]["claim_ids"].append(row["id"])
        value["scopes"]["learning"]["evidence"]["paths"].append(dict(kind="claim", object_id=row["id"],
            lineage_path=[value["target_roots"][0], dict(kind="learning_evidence_claim", object_id=row["id"])]))
        value["evidence"].append(proof("learning_evidence_claim", row))
        claim_roots[row["id"]] = root
        resolved.add(("learning_evidence_claim", row["id"]))

    batches = rows("learning_batch_review_action", ("id", "owner_id", "request_key", "claim_ids_json"))
    for row in batches:
        row["claim_ids"] = identifiers(row.pop("claim_ids_json"), "learning_batch_review_action", row)
        if set(row["claim_ids"]) & claim_roots.keys() and any(identifier not in by_claim or by_claim[identifier]["owner_id"] != row["owner_id"] or not claim_fact(by_claim[identifier]) for identifier in row["claim_ids"]):
            reject("learning_batch_review_action", row, "evidence_batch_source_unavailable")
            row["claim_ids"] = []
    private_rows = rows("learning_evidence_private_content", ("event_id", "owner_id", "claim_ids_json", "purged_at"), "content_json IS NULL")
    private = {row["event_id"]: row for row in private_rows}
    for row in private_rows:
        row["claim_ids"] = identifiers(row.pop("claim_ids_json"), "learning_evidence_private_content", row)
    if "learning_evidence_event" in names:
        selections = ("id", "owner_id", "aggregate_type", "aggregate_id", "event_type", "event_version", "schema_version")
        structural = ("claim_id", "superseded_claim_id", "replacement_claim_id", "request_key", "claim_ids")
        query = "SELECT " + ",".join(selections) + "," + ",".join("json_extract(payload_json,'$." + key + "') AS " + key for key in structural)
        query += ",((json_type(payload_json,'$.statement') IS NULL OR json_extract(payload_json,'$.statement')='内容已彻底删除') "
        query += "AND (json_type(payload_json,'$.scope') IS NULL OR json_extract(payload_json,'$.scope')='artifact') "
        query += "AND (json_type(payload_json,'$.verification_method') IS NULL OR json_extract(payload_json,'$.verification_method')='redacted') "
        query += "AND json_extract(payload_json,'$.note') IS NULL "
        query += "AND ((schema_version=2 AND json_extract(payload_json,'$.reason')='内容已彻底删除') OR "
        query += "CASE WHEN event_type='claim.replaced' THEN json_extract(payload_json,'$.reason')='内容已彻底删除' ELSE json_extract(payload_json,'$.reason') IS NULL END)) AS scrubbed FROM learning_evidence_event"
        for stored in c.execute(query):
            row = dict(stored)
            refs = set(identifiers(row["claim_ids"], "learning_evidence_event", row)) if row["claim_ids"] is not None else set()
            refs.update(row[key] for key in ("claim_id", "superseded_claim_id", "replacement_claim_id") if row[key] is not None)
            if row["aggregate_type"] == "claim":
                refs.add(row["aggregate_id"])
            batch = [item for item in batches if item["owner_id"] == row["owner_id"] and row["event_type"] == "review.recorded"
                and row["claim_id"] in item["claim_ids"] and row["request_key"] == item["request_key"] + ":" + row["claim_id"]]
            candidates = {claim_roots[identifier] for identifier in refs if identifier in claim_roots}
            candidates.update(claim_roots[identifier] for item in batch for identifier in item["claim_ids"] if identifier in claim_roots)
            saved = private.get(row["id"])
            if not candidates:
                if saved and saved["purged_at"] is not None:
                    reject("learning_evidence_private_content", saved, "evidence_root_unavailable")
                continue
            valid = row["scrubbed"] and row["event_type"] in {"claim.created", "claim.replaced", "review.recorded", "batch.reviewed", "follow_up.created"}
            if row["schema_version"] == 2:
                valid = valid and saved is not None and saved["scrubbed"] and saved["owner_id"] == row["owner_id"] and saved["purged_at"] is not None
                if valid:
                    valid = set(saved["claim_ids"]) == refs or any(set(saved["claim_ids"]) == set(item["claim_ids"]) for item in batch)
                    # Older Core erasers used SQLite's own clock for evidence
                    # private rows. Keep that retained date; root/FK identity,
                    # not equality with the artifact timestamp, proves scope.
            elif row["schema_version"] != 1 or saved is not None:
                valid = False
            candidates = {key for key in candidates if key[0] == row["owner_id"]}
            if not valid or not candidates:
                reject("learning_evidence_event", row, "evidence_erasure_unproven")
                continue
            root = min(candidates); value = authorities[root]
            scope = value["scopes"]["learning"]["evidence"]
            scope["event_ids"].append(row["id"])
            if saved:
                scope["private_event_ids"].append(row["id"])
                resolved.add(("learning_evidence_private_content", row["id"]))
                value["evidence"].append(proof("learning_evidence_private_content", saved))
            scope["paths"].append(dict(kind="event", object_id=row["id"], lineage_path=[value["target_roots"][0], dict(kind="learning_evidence_event", object_id=row["id"])]))
            value["evidence"].append(dict(source_table="learning_evidence_event", key={key: row[key] for key in selections}, purged_at=None))
            for item in batch:
                value["evidence"].append(proof("learning_batch_review_action", item))
            resolved.add(("learning_evidence_event", row["id"]))
    for row in private_rows:
        if row["purged_at"] is not None and ("learning_evidence_private_content", row["event_id"]) not in resolved and ("learning_evidence_private_content", row["event_id"]) not in checked:
            reject("learning_evidence_private_content", row, "evidence_event_unavailable")
    return resolved, checked


def _material_conversation_domains(main, c, authorities, root_for, block):
    """Use retained root/FK/eraser metadata, never receipt intent or same-chat guesses."""
    from . import sync_baseline_conversation as chat
    present = {"main": _tables(main), "learning": _tables(c)}
    resolved = set()

    def rows(partition, table, fields, predicate="1"):
        if table not in present[partition]:
            return []
        db = main if partition == "main" else c
        return [dict(row) for row in db.execute("SELECT " + ",".join(fields) + ",(" + predicate + ") AS scrubbed FROM " + table)]

    def proof(table, row, at):
        return dict(source_table=table, key={key: value for key, value in row.items() if key not in {"scrubbed", "marker", "owner_id", "identity_id"}}, purged_at=at)

    def attach(key, partition, table, row, at, domain=None):
        if key is None:
            return
        value = authorities[key]
        identifier = row.get("id", row.get("version_id", row.get("conversation_id")))
        if domain:
            value["scopes"][partition][domain].append(dict(source_table=table, key={"id": identifier},
                lineage_path=[value["target_roots"][0], dict(kind=table, object_id=identifier)]))
        value["evidence"].append(proof(table, row, at))
        resolved.add((partition, table, identifier))

    versions = rows("learning", "learning_task_material", ("id", "owner_id", "material_id", "scope_kind", "scope_id", "version", "purged_at"),
        "title IS NULL AND content IS NULL AND url IS NULL AND json(provenance_json)='{}'")
    originals = rows("learning", "learning_material_original", ("version_id", "purged_at"), "filename IS NULL AND media_type IS NULL AND content IS NULL AND sha256 IS NULL")
    ocrs = rows("learning", "learning_material_ocr", ("id", "owner_id", "scope_kind", "scope_id", "source_version_id", "result_version_id", "status", "created_at", "updated_at", "purged_at"),
        "status='purged' AND json(pages_json)='[]' AND model_json IS NULL AND error_code IS NULL AND updated_at=purged_at")
    version_by_id = {row["id"]: row for row in versions}
    for owner, identifier in sorted({(row["owner_id"], row["material_id"]) for row in versions if row["purged_at"] is not None}):
        group = [row for row in versions if row["owner_id"] == owner and row["material_id"] == identifier]
        ids = {row["id"] for row in group}
        children = [row for row in originals if row["version_id"] in ids]
        jobs = [row for row in ocrs if row["source_version_id"] in ids]
        valid = (all(row["purged_at"] is not None and row["scrubbed"] for row in [*group, *children, *jobs])
            and all(row["owner_id"] == owner and (row["scope_kind"], row["scope_id"]) ==
                (version_by_id[row["source_version_id"]]["scope_kind"], version_by_id[row["source_version_id"]]["scope_id"]) for row in jobs)
            and all(row["result_version_id"] is None or row["result_version_id"] in ids for row in jobs)
            and all(row["material_id"] != identifier or row["owner_id"] == owner for row in versions))
        if not valid:
            for row in group:
                if row["purged_at"]:
                    block("learning_task_material", {"id": row["id"]}, "incomplete_material_erasure")
            continue
        at = min(row["purged_at"] for row in group)
        key = root_for(owner, "material_root", identifier, at, proof("learning_task_material", min(group, key=lambda row: (row["purged_at"], row["id"])), at))
        for table, collection in (("learning_task_material", group), ("learning_material_original", children), ("learning_material_ocr", jobs)):
            for row in collection:
                attach(key, "learning", table, row, row["purged_at"])

    conversations = {row["id"]: row for row in rows("main", "conversation", ("id", "identity_id", "title", "title_source", "title_generated_at", "title_revision", "deleted_at", "updated_at"),
        "title_source='placeholder' AND title_generated_at IS NULL AND title_generation_status='idle' AND title IN ('新的学习对话','学习教练')")}
    coaches = rows("learning", "learning_coach_conversation", ("owner_id", "conversation_id", "purged_at", "updated_at"))
    for row in coaches:
        if row["purged_at"] is None:
            continue
        conversation = conversations.get(row["conversation_id"])
        complete = (conversation and conversation["identity_id"] == row["owner_id"] and conversation["scrubbed"] and
            conversation["deleted_at"] == row["purged_at"] and conversation["updated_at"] == row["purged_at"] and
            not main.execute("SELECT 1 FROM message WHERE conversation_id=? AND (content<>'' OR reasoning_content<>'' OR status<>'canceled')", (row["conversation_id"],)).fetchone() and
            not main.execute("SELECT 1 FROM ai_run WHERE conversation_id=? AND (identity_id<>? OR error_kind IS NOT 'content_purged' OR status<>'canceled')", (row["conversation_id"], row["owner_id"])).fetchone())
        if not complete:
            block("learning_coach_conversation", {"owner_id": row["owner_id"], "conversation_id": row["conversation_id"]}, "coach_scope_incomplete")
            continue
        key = root_for(row["owner_id"], "coach_conversation", row["conversation_id"], row["purged_at"], proof("learning_coach_conversation", row, row["purged_at"]))
        attach(key, "learning", "learning_coach_conversation", row, row["purged_at"])
        attach(key, "main", "conversation", conversation, row["purged_at"], "conversation")

    runs = rows("main", "ai_run", ("id", "identity_id", "conversation_id", "request_message_id", "response_message_id", "context_snapshot_id", "updated_at", "finished_at", "error_kind", "status", "config_snapshot_json AS marker"),
        "status='canceled' AND error_kind='content_purged' AND error_message IS NULL AND finished_at=updated_at")
    messages = {row["id"]: row for row in rows("main", "message", ("id", "conversation_id", "ai_run_id", "status", "updated_at"), "status='canceled' AND content='' AND reasoning_content=''")}
    contexts = {row["id"]: row for row in rows("main", "context_snapshot", ("id", "conversation_id"), "summary='' AND json(payload)='{}'")}
    run_roots = {}
    for row in runs:
        if row["error_kind"] != "content_purged":
            continue
        try:
            marker = chat._export_marker(parse(row["marker"].encode()))
        except (ValueError, TypeError, SyncStorageError):
            marker = None
        conversation = conversations.get(row["conversation_id"])
        if not row["scrubbed"] or marker is None or conversation is None or conversation["identity_id"] != row["identity_id"]:
            block("ai_run", {"id": row["id"]}, "incomplete_conversation_erasure", partition="main")
            continue
        related = {mid for mid in (row["request_message_id"], row["response_message_id"], (marker.get("reply") or {}).get("question_id")) if mid}
        children = [messages.get(mid) for mid in related]
        context = contexts.get(row["context_snapshot_id"]) if row["context_snapshot_id"] else None
        response = messages.get(row["response_message_id"])
        if (response is None or not response["scrubbed"] or response["ai_run_id"] != row["id"] or
                any(child is None or child["conversation_id"] != row["conversation_id"] for child in children) or
                row["context_snapshot_id"] and (context is None or context["conversation_id"] != row["conversation_id"] or not context["scrubbed"])):
            block("ai_run", {"id": row["id"]}, "incomplete_conversation_erasure", partition="main")
            continue
        key = root_for(row["identity_id"], "ordinary_answer", row["id"], row["updated_at"], proof("ai_run", row, row["updated_at"]))
        attach(key, "main", "ai_run", row, row["updated_at"], "conversation")
        run_roots[row["id"]] = key
        for child in children:
            if child["scrubbed"]:
                attach(key, "main", "message", child, child["updated_at"], "conversation")
        if context:
            attach(key, "main", "context_snapshot", context, row["updated_at"], "conversation")
        # Material membership in the retained eraser marker is an explicit
        # SQL provenance edge. Its same-chat neighbours are never included.
        for material_id in marker.get("source_scope", {}).get("material_ids", []):
            parent = row["identity_id"], "material_root", material_id
            if parent not in authorities:
                continue
            attach(parent, "main", "ai_run", row, row["updated_at"], "conversation")
            for child in children:
                if child["scrubbed"]:
                    attach(parent, "main", "message", child, child["updated_at"], "conversation")
            if context:
                attach(parent, "main", "context_snapshot", context, row["updated_at"], "conversation")
            if conversation["scrubbed"] and conversation["updated_at"] == row["updated_at"]:
                attach(parent, "main", "conversation", conversation, row["updated_at"], "conversation")

    titles = rows("main", "conversation_title_run", ("id", "identity_id", "conversation_id", "trigger_ai_run_id", "status", "finished_at", "updated_at", "error_kind"),
        "status='superseded' AND error_kind='content_purged' AND error_message IS NULL AND generated_title IS NULL AND json(input_message_ids_json)='[]' AND json(config_snapshot_json)='{}' AND finished_at=updated_at")
    for row in titles:
        if row["error_kind"] != "content_purged":
            continue
        conversation = conversations.get(row["conversation_id"])
        if not row["scrubbed"] or conversation is None or conversation["identity_id"] != row["identity_id"]:
            block("conversation_title_run", {"id": row["id"]}, "incomplete_title_erasure", partition="main")
            continue
        key = root_for(row["identity_id"], "conversation_title_run", row["id"], row["updated_at"], proof("conversation_title_run", row, row["updated_at"]))
        attach(key, "main", "conversation_title_run", row, row["updated_at"], "conversation")

    # Material-cleared turns retain the exact material IDs but lose the
    # original source snapshot. Preserve only the typed provenance metadata.
    turns = rows("learning", "learning_discussion_turn", ("id", "discussion_id", "finished_at", "provider_snapshot_json AS marker"),
        "status='purged' AND reason='content_purged' AND user_content IS NULL AND assistant_content IS NULL AND reasoning_content IS NULL AND json(sources_json)='[]'")
    for row in turns:
        if not row["scrubbed"]:
            continue
        try:
            marker = chat._turn_marker(parse(row["marker"].encode()))
        except (ValueError, TypeError, SyncStorageError):
            continue
        parent = c.execute("SELECT owner_id,title,title_source FROM learning_question_discussion WHERE id=?", (row["discussion_id"],)).fetchone()
        if parent is None:
            continue
        for material_id in marker.get("source_scope", {}).get("material_ids", []):
            key = parent[0], "material_root", material_id
            if key in authorities:
                attach(key, "learning", "learning_discussion_turn", row, row["finished_at"], "assessment")
                if parent[1] is None and parent[2] == "source":
                    attach(key, "learning", "learning_question_discussion", {"id": row["discussion_id"]}, row["finished_at"], "assessment")
    return resolved


def _prepare(runtime):
    connections = {name: db.connection for name, db in runtime.databases.items()}
    if set(connections) != {"main", "learning"}:
        fail("partitions")
    mapping = runtime.owner_mapping
    if (type(mapping) is not dict or not mapping or len(set(mapping.values())) != len(mapping)):
        fail("owners")
    _id(runtime.workspace)
    for owner, portable in mapping.items():
        _id(owner); _id(portable)
    main, c = connections["main"], connections["learning"]
    names = _tables(c)
    authorities, blocked, groups, handled = {}, [], {}, set()

    def block(table, key, reason, *, partition="learning", root=None):
        blocked.append(dict(partition=partition, source_table=table, key=key, reason=reason, root=root))

    # Read only identity and typed private metadata. Even hashes of erased text
    # are not copied into the authority descriptor or its approval digest.
    devices = {row["id"]: row["device_id"] for row in _rows(main, "local_identity", ("id", "device_id"))}
    for table, spec in PRIVATE_SOURCES.items():
        if table not in names:
            continue
        fields = [name for name in spec["fields"] if name not in {"content", "content_json", "content_hash"}]
        content = "content" if table == "learning_raw_artifact" else "content_json"
        query = 'SELECT ' + ','.join('"' + name + '"' for name in fields) + ',(' + content + ' IS NULL) AS empty_body,(content_hash IS NULL) AS empty_hash FROM ' + table
        for raw in c.execute(query):
            row = dict(raw)
            identifier = row.get("artifact_id", row.get("object_id", row.get("run_id")))
            group = (table, row["owner_id"], row.get("kind"), identifier)
            groups.setdefault(group, []).append(row)

    def evidence(table, key, at):
        _instant(at)
        return dict(source_table=table, key=key, purged_at=at)

    def root_for(owner, kind, identifier, at, proof):
        root = dict(kind=kind, object_id=identifier)
        _id(identifier); _instant(at)
        if owner not in mapping:
            block(proof["source_table"], proof["key"], "owner_unmapped", root=root)
            return None
        device = devices.get(owner)
        if not device:
            block(proof["source_table"], proof["key"], "source_device_missing", root=root)
            return None
        _id(device)
        key = owner, kind, identifier
        value = authorities.setdefault(key, dict(owner_id=owner, portable_owner_id=mapping[owner],
            source_device_id=device, created_at=at, target_roots=[root],
            scopes={"main": sync_purge_scope.empty(), "learning": sync_purge_scope.empty()}, evidence=[]))
        value["created_at"] = min(value["created_at"], at)
        if proof not in value["evidence"]:
            value["evidence"].append(proof)
        return key

    def cleared(group):
        rows = groups.get(group, [])
        if any(row["purged_at"] is None or not row["empty_body"] or not row["empty_hash"] for row in rows):
            for row in rows:
                if row["purged_at"] is not None:
                    block(group[0], private_key(group[0], row), "incomplete_object_erasure")
            return False
        return True

    def attach(group, authority):
        if authority is None or not cleared(group):
            return
        table = group[0]
        value = authorities[authority]
        for row in groups.get(group, []):
            key = private_key(table, row)
            item = dict(source_table=table, key=key, lineage_path=[value["target_roots"][0], endpoint(table, key)])
            value["scopes"]["learning"]["private"].append(item)
            value["evidence"].append(evidence(table, key, row["purged_at"]))
            handled.add((group[1], table, encode(key)))

    # These tombstones are written by the actual all-revision erasers. Each
    # child commitment/coach erasure has its own retained direct tombstone.
    tombstones = {
        "learning_plan_private_tombstone": ("learning_plan_private", ("owner_id", "kind", "object_id", "purged_at"), {"plan": "plan_content", "module": "module_content"}),
        "learning_commitment_private_tombstone": ("learning_commitment_private", ("owner_id", "kind", "object_id", "purged_at"), {"draft": "commitment_content", "run": "commitment_run", "feedback": "session_feedback"}),
        "learning_coach_tombstone": ("learning_coach_private", ("owner_id", "run_id", "purged_at"), {None: "coach_run"}),
    }
    for table, (private, fields, kinds) in tombstones.items():
        if table not in names:
            continue
        for row in _rows(c, table, fields):
            owner, kind = row["owner_id"], row.get("kind")
            identifier = row.get("object_id", row.get("run_id"))
            key = {name: row[name] for name in fields if name != "purged_at"}
            group = (private, owner, kind, identifier)
            if not cleared(group):
                block(table, key, "tombstone_has_live_private")
                continue
            authority = root_for(owner, kinds[kind], identifier, row["purged_at"], evidence(table, key, row["purged_at"]))
            attach(group, authority)

    if "learning_artifact" in names:
        for row in _rows(c, "learning_artifact", ("id", "owner_id", "visibility"), "visibility='purged'"):
            group = ("learning_raw_artifact", row["owner_id"], None, row["id"])
            rows = groups.get(group, [])
            if not rows:
                block("learning_artifact", {"id": row["id"]}, "private_original_missing", root=dict(kind="learning_artifact", object_id=row["id"]))
                continue
            if cleared(group):
                at = min(item["purged_at"] for item in rows)
                proof = dict(source_table="learning_artifact", key=dict(id=row["id"], visibility="purged"), purged_at=None)
                authority = root_for(row["owner_id"], "learning_artifact", row["id"], at, proof)
                attach(group, authority)

    # A path root names an adopted version, whereas a path tombstone names a
    # private draft. Only the persisted version binding and explicit derivation
    # edges can bridge those distinct identities.
    path_roots, path_tombs, path_drafts, assigned = {}, {}, {}, {}
    if "learning_path_private_tombstone" in names:
        path_tombs = {(r["owner_id"], r["object_id"]): r for r in _rows(c, "learning_path_private_tombstone", ("owner_id", "object_id", "purged_at"))}
        path_drafts = {(r["owner_id"], r["id"]): r for r in _rows(c, "learning_path_draft", ("owner_id", "id", "source_version_id", "restore_version_id", "purged_at"))}
        version_fields = ("owner_id", "id", "private_object_id", "private_revision", "purged_at")
        if "private_event_id" in {row[1] for row in c.execute("PRAGMA table_info(learning_path_version)")}:
            version_fields += ("private_event_id",)
        versions = _rows(c, "learning_path_version", version_fields)
        for row in versions:
            tomb = path_tombs.get((row["owner_id"], row["private_object_id"]))
            group = ("learning_path_private", row["owner_id"], None, row["private_object_id"])
            if row["purged_at"] is None or tomb is None or not cleared(group):
                continue
            proof = evidence("learning_path_version", {key: value for key, value in row.items() if key not in {"owner_id", "purged_at"}}, row["purged_at"])
            authority = root_for(row["owner_id"], "path_content", row["id"], tomb["purged_at"], proof)
            if authority:
                path_roots[row["owner_id"], row["id"]] = authority
                attach(group, authority)
        for row in versions:
            authority = path_roots.get((row["owner_id"], row["id"]))
            if authority:
                assigned[row["owner_id"], row["private_object_id"]] = authority
        while True:
            added = False
            for identity, tomb in sorted(path_tombs.items()):
                if identity in assigned:
                    continue
                draft = path_drafts.get(identity)
                if not draft or draft["purged_at"] is None:
                    continue
                parents = [path_roots.get((identity[0], draft[field])) for field in ("source_version_id", "restore_version_id")]
                parents = sorted(key for key in parents if key is not None)
                group = ("learning_path_private", identity[0], None, identity[1])
                if parents and cleared(group):
                    authority = parents[0]
                    attach(group, authority)
                    authorities[authority]["evidence"].append(evidence("learning_path_draft", dict(id=identity[1],
                        source_version_id=draft["source_version_id"], restore_version_id=draft["restore_version_id"]), draft["purged_at"]))
                    assigned[identity] = authority
                    for version in versions:
                        if (version["owner_id"], version["private_object_id"]) == identity and version["purged_at"] is not None:
                            path_roots[identity[0], version["id"]] = authority
                    added = True
            if not added:
                break
        for identity, row in path_tombs.items():
            if identity not in assigned:
                block("learning_path_private_tombstone", dict(owner_id=identity[0], object_id=identity[1]), "path_version_authority_unavailable")

    # Formal graph roots and erased derived wording are distinct. The retained
    # candidate/relation and graph_source indexes establish only the same
    # private closure followed by the business erasers, not a formal decision.
    graph_roots, relations, runs = {}, {}, {}
    for kind, table in (("relation", "learning_outcome_relation"), ("run", "learning_graph_run")):
        if table not in names:
            continue
        fields = ("owner_id", "id", "status", "purged_at") + (("candidate_id",) if kind == "relation" else ())
        values = _rows(c, table, fields)
        (relations if kind == "relation" else runs).update({(r["owner_id"], r["id"]): r for r in values})
        for row in values:
            group = ("learning_graph_private", row["owner_id"], kind, row["id"])
            if row["status"] != "purged" or row["purged_at"] is None or not cleared(group):
                continue
            authority = root_for(row["owner_id"], "graph_" + kind, row["id"], row["purged_at"], evidence(table, {"id": row["id"]}, row["purged_at"]))
            if authority:
                graph_roots[row["owner_id"], kind, row["id"]] = authority
                attach(group, authority)
    candidates = _rows(c, "learning_graph_candidate", ("owner_id", "id", "run_id", "purged_at")) if "learning_graph_candidate" in names else []
    for row in candidates:
        group = ("learning_graph_private", row["owner_id"], "candidate", row["id"])
        parents = [graph_roots.get((row["owner_id"], "run", row["run_id"]))]
        parents += [graph_roots.get((owner, "relation", identifier)) for (owner, identifier), relation in relations.items()
            if owner == row["owner_id"] and relation["candidate_id"] == row["id"]]
        parents = sorted(key for key in parents if key is not None)
        if parents and cleared(group):
            attach(group, parents[0])
            # Candidate.purged_at need not be set by relation erasure; the
            # private row's actual purge date remains the erasure fact.
            authorities[parents[0]]["evidence"].append(dict(source_table="learning_graph_candidate",
                key=dict(id=row["id"], run_id=row["run_id"]), purged_at=row["purged_at"]))

    by_candidate = {(row["owner_id"], row["id"]): row for row in candidates}
    source_fields = ("owner_id", "kind", "object_id", "revision", "source_kind", "source_id", "source_version")
    if "learning_graph_source" in names and "private_event_id" in {row[1] for row in c.execute("PRAGMA table_info(learning_graph_source)")}:
        source_fields += ("private_event_id",)
    graph_sources = _rows(c, "learning_graph_source", source_fields) if "learning_graph_source" in names else []
    for group, rows in groups.items():
        table, owner, kind, identifier = group
        if table != "learning_graph_private" or not any(row["purged_at"] is not None for row in rows):
            continue
        if all((owner, table, encode(private_key(table, row))) in handled for row in rows):
            continue
        if not cleared(group):
            continue
        parents = []
        if kind == "relation":
            relation = relations.get((owner, identifier))
            candidate = by_candidate.get((owner, relation["candidate_id"])) if relation else None
            parent = graph_roots.get((owner, "run", candidate["run_id"])) if candidate else None
            if parent:
                proof = dict(source_table="learning_outcome_relation", key=dict(id=identifier,
                    candidate_id=candidate["id"], run_id=candidate["run_id"]), purged_at=relation["purged_at"])
                parents.append((parent, proof))
        for source in graph_sources:
            if (source["owner_id"], source["kind"], source["object_id"], source["source_kind"]) != (owner, kind, identifier, "artifact"):
                continue
            parent = (owner, "learning_artifact", source["source_id"])
            # The source version must still be one of the retained actual
            # artifact originals, rather than a guessed textual relationship.
            raw_group = groups.get(("learning_raw_artifact", owner, None, source["source_id"]), [])
            if parent in authorities and any(row["content_version"] == source["source_version"] for row in raw_group):
                proof = dict(source_table="learning_graph_source", key={key: value for key, value in source.items() if key != "owner_id"}, purged_at=None)
                parents.append((parent, proof))
        if parents:
            parent, proof = min(parents, key=lambda item: encode([list(item[0]), item[1]]))
            attach(group, parent)
            authorities[parent]["evidence"].append(proof)

    for group, rows in groups.items():
        for row in rows:
            table, key = group[0], private_key(group[0], row)
            if row["purged_at"] is not None and (group[1], table, encode(key)) not in handled:
                block(table, key, "purge_authority_unavailable")

    domain_resolved, domain_checked = _native_domains(c, names, authorities, root_for, block)
    extra_resolved = _material_conversation_domains(main, c, authorities, root_for, block)
    blocked[:] = [item for item in blocked if not (item["reason"] == "partial_discussion_source_unavailable" and
        (item["partition"], item["source_table"], item["key"].get("id")) in extra_resolved)]

    # Do not silently skip a different legacy erased domain. Inspect only
    # declared stable IDs and explicit erasure markers, never its private body.
    from .sync_registry import load_registry
    registry = load_registry()
    covered = set(PRIVATE_SOURCES) | set(tombstones) | {"learning_path_private_tombstone"}
    core_public = {"learning_artifact", "learning_path_draft", "learning_path_version", "learning_commitment_draft",
        "learning_commitment_version", "learning_commitment_run", "learning_session_feedback", "learning_graph_run",
        "learning_graph_candidate", "learning_outcome_relation", "learning_coach_run", "learning_coach_candidate"}
    root_bindings = {
        "learning_artifact": ("learning_artifact", "id"), "learning_commitment_draft": ("commitment_content", "id"),
        "learning_commitment_version": ("commitment_content", "draft_id"), "learning_commitment_run": ("commitment_run", "id"),
        "learning_session_feedback": ("session_feedback", "id"), "learning_graph_run": ("graph_run", "id"),
        "learning_outcome_relation": ("graph_relation", "id"), "learning_coach_run": ("coach_run", "id"),
        "learning_coach_candidate": ("coach_run", "run_id"),
    }
    for partition, scopes in sync_baseline.SCOPES.items():
        db = connections[partition]
        present = _tables(db)
        for table in sorted(set().union(*map(set, scopes.values())) & present):
            if table in covered:
                continue
            columns = {row[1] for row in db.execute('PRAGMA table_info("' + table + '")')}
            markers = columns & {"purged_at", "status", "visibility", "error_kind"}
            if not markers:
                continue
            primary = registry["partitions"][partition]["tables"][table]["stable_id"]["columns"]
            fields = set(primary) | markers | (columns & {"owner_id", "identity_id", "draft_id", "run_id"})
            for row in _rows(db, table, sorted(fields)):
                if not sync_baseline._cleared(row, table):
                    continue
                domain_key = table, row.get("id", row.get("event_id"))
                extra_key = partition, table, row.get("id", row.get("version_id", row.get("conversation_id")))
                if extra_key in extra_resolved:
                    continue
                if partition == "learning" and domain_key in domain_checked:
                    continue
                found = partition == "learning" and domain_key in domain_resolved
                if partition == "learning" and table in core_public:
                    owner = row.get("owner_id")
                    if table in {"learning_path_draft", "learning_path_version"}:
                        found = (owner, row["id"]) in (assigned if table == "learning_path_draft" else path_roots)
                    elif table == "learning_graph_candidate":
                        found = any((owner, "learning_graph_private", encode(private_key("learning_graph_private", r))) in handled
                            for group, values in groups.items() if group[0:3] == ("learning_graph_private", owner, "candidate") and group[3] == row["id"] for r in values)
                    elif table in {"learning_outcome_relation", "learning_graph_run"}:
                        kind = "relation" if table == "learning_outcome_relation" else "run"
                        found = (owner, "graph_" + kind, row["id"]) in authorities or any(
                            (owner, "learning_graph_private", encode(private_key("learning_graph_private", r))) in handled
                            for r in groups.get(("learning_graph_private", owner, kind, row["id"]), []))
                    else:
                        kind, field = root_bindings[table]
                        found = (owner, kind, row[field]) in authorities
                if not found:
                    block(table, {name: row[name] for name in primary}, "domain_scope_unsupported", partition=partition)

    result = []
    for value in authorities.values():
        for partition in ("main", "learning"):
            value["scopes"][partition] = sync_purge_scope.merge(sync_purge_scope.empty(), value["scopes"][partition])
        value["evidence"] = sorted({encode(item): item for item in value["evidence"]}.values(), key=encode)
        value["confirmed_scope_digest"] = _hash(dict(portable_owner_id=value["portable_owner_id"],
            target_roots=value["target_roots"], scopes=value["scopes"], evidence=value["evidence"]))
        identity = dict(workspace_id=runtime.workspace, portable_owner_id=value["portable_owner_id"],
            source_device_id=value["source_device_id"], created_at=value["created_at"],
            target_roots=value["target_roots"], confirmed_scope_digest=value["confirmed_scope_digest"])
        value["purge_id"] = "legacy-sql-" + _hash(["nautilus/legacy-sql-purge/1", identity])
        result.append(value)
    result.sort(key=lambda item: item["purge_id"])
    blocked = sorted({encode(item): item for item in blocked}.values(), key=encode)
    plan = dict(version=1, workspace_id=runtime.workspace, authorities=result, blocked=blocked)
    return plan | {"digest": _hash(plan)}


def prepare(runtime):
    """Return deterministic SQL-only authority descriptors and exact blockers.

    No writes, receipt files or ledger/network membership are consulted. Only
    fixed eraser-sentinel predicates inspect private SQL columns; their values
    are never fetched. This value is not authorization; explicit baseline
    approval and retained writer barrier must cover its digest.
    """
    with ExitStack() as stack:
        stack.enter_context(runtime.gate.lock)
        if runtime.gate.closed:
            fail("workspace_closed")
        stack.enter_context(runtime.internal() if hasattr(runtime, "internal") else nullcontext())
        for partition in ("main", "learning"):
            stack.enter_context(runtime.databases[partition]._lock)
        return _prepare(runtime)


def _current(runtime, plan):
    if type(plan) is not dict or encode(prepare(runtime)) != encode(plan):
        fail("stale_plan")
    if plan["blocked"]:
        fail("blocked")


def install_scope(runtime, plan):
    """Persist scopes in the caller's approved baseline SourceUnit only.

    This function never activates a fence. A thrown exception rolls back with
    the caller; a committed SourceUnit is recovered by the existing coordinator
    before calling activate(). The public gate must stay closed until then.
    """
    units = getattr(runtime, "source_units", None)
    if (units is None or not units.active or not units.recording or not getattr(runtime.local, "baseline", False)
            or getattr(runtime, "internal_active", False) or not runtime.gate.lock._is_owned()
            or any(not db.connection.in_transaction for db in runtime.databases.values())):
        fail("source_unit_required")
    _current(runtime, plan)
    for value in plan["authorities"]:
        for partition, scope in value["scopes"].items():
            c = runtime.databases[partition].connection
            old = c.execute("SELECT scope_json FROM sync_purge_scope WHERE purge_id=? AND owner_id=?", (value["purge_id"], value["owner_id"])).fetchone()
            if old is not None and parse(old[0].encode()) != scope:
                fail("scope_collision")
            sync_purge_scope.save(c, value["purge_id"], value["owner_id"], scope)
    return [value["purge_id"] for value in plan["authorities"]]


def activate(runtime, plan, caller_fences):
    """Activate host-built validated legacy fences after committed SQL scope.

    Idempotent after a crash, including a crash between ledger writes. All
    inputs are checked before any ledger write. This adds no erased/restricted
    receipt and never opens the gate or claims backups were erased.
    """
    from .sync_purge_ledger import _fence
    with runtime.gate.lock:
        if (runtime.gate.ready or runtime.gate.closed or runtime.source_units.active or
                any(db.connection.in_transaction for db in runtime.databases.values())):
            fail("closed_gate_required")
        _current(runtime, plan)
        ledger = runtime.purges.ledger
        known = set(ledger.members()["devices"])
        if type(caller_fences) is not list:
            fail("fences")
        fences = [_fence(value, runtime.workspace) for value in caller_fences]
        expected = {value["purge_id"]: value for value in plan["authorities"]}
        if len(fences) != len(expected) or {value["purge_id"] for value in fences} != expected.keys():
            fail("fences")
        with runtime.internal():
            if runtime.databases["main"].fetchone("SELECT 1 FROM sync_local_group WHERE state='planned' LIMIT 1"):
                fail("recovery_required")
            for fence in fences:
                value = expected[fence["purge_id"]]
                if (fence.get("legacy_origin") is not True or fence["initiator_device_id"] != value["source_device_id"] or
                        fence["target_roots"] != value["target_roots"] or fence["created_at"] != value["created_at"] or
                        fence["confirmed_scope_digest"] != value["confirmed_scope_digest"] or set(fence["target_devices"]) != known):
                    fail("fence_binding")
                for partition, scope in value["scopes"].items():
                    row = runtime.databases[partition].connection.execute("SELECT scope_json FROM sync_purge_scope WHERE purge_id=? AND owner_id=?",
                        (value["purge_id"], value["owner_id"])).fetchone()
                    if row is None or parse(row[0].encode()) != scope:
                        fail("scope_not_committed")
                previous = ledger.get_fence(fence["purge_id"])
                if previous is not None and {k: v for k, v in previous.items() if k != "target_devices"} != {k: v for k, v in fence.items() if k != "target_devices"}:
                    fail("fence_collision")
        for fence in fences:
            ledger.accept_fence(fence)
        return sorted(expected)

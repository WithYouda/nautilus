"""Erase exact legacy SQL copies under an already authorized durable scope.

The coordinator owns fence authentication, scope persistence and transactions.
No dependency graph is reconstructed and no business/history event is emitted.
"""
from __future__ import annotations

from .sync_canonical import encode, parse
from .sync_event_ext import _id, _instant
from .sync_storage import SyncStorageError


ROOTS = {"ordinary_answer", "conversation_title_run", "question_discussion"}
TABLES = {"ai_run", "message", "context_snapshot", "conversation_title_run",
          "learning_question_discussion", "learning_discussion_turn"}


def fail(reason):
    raise SyncStorageError("sync_legacy_scope_erase_" + reason)


def _row(c, table, identifier):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return None
    row = c.execute("SELECT * FROM " + table + " WHERE id=?", (identifier,)).fetchone()
    return dict(row) if row else None


def _update(c, table, row, values):
    changes = {key: value for key, value in values.items() if key in row and row[key] != value}
    if changes:
        c.execute("UPDATE " + table + " SET " + ",".join(key + "=?" for key in changes) + " WHERE id=?", (*changes.values(), row["id"]))


def _owner(c, table, row, owner):
    if table in {"ai_run", "conversation_title_run"}:
        valid = row["identity_id"] == owner
        parent = _row(c, "conversation", row["conversation_id"])
        valid = valid and parent is not None and parent["identity_id"] == owner
    elif table in {"message", "context_snapshot"}:
        parent = _row(c, "conversation", row["conversation_id"])
        valid = parent is not None and parent["identity_id"] == owner
    elif table == "learning_question_discussion":
        valid = row["owner_id"] == owner
    else:
        parent = _row(c, "learning_question_discussion", row["discussion_id"])
        valid = parent is not None and parent["owner_id"] == owner
    if not valid:
        fail("owner_mismatch")


def _marker(value):
    from .material_purge import _marker as material_marker
    from .sync_baseline_conversation import _export_marker
    try:
        old = parse(value.encode())
        try:
            _export_marker(old)
            return value  # An actual old material/coach marker stays unchanged.
        except SyncStorageError:
            pass
        marker = parse(material_marker(value, []).encode())
        if type(old) is dict and old.get("coach_source_purged") is True:
            marker["coach_source_purged"] = True
        return encode(_export_marker(marker)).decode()
    except (ValueError, TypeError, AttributeError):
        fail("snapshot")


def _turn_marker(value):
    if parse(value.encode()) == {}:
        return True
    from .sync_baseline_conversation import _turn_marker as validate
    try:
        validate(parse(value.encode()))
        return True
    except (ValueError, TypeError, SyncStorageError):
        return False


def erase(coordinator, c, fence, owner, root):
    """Return False for other adapters; handled legacy roots are idempotent."""
    if fence.get("legacy_origin") is not True or root.get("kind") not in ROOTS:
        return False
    if root not in fence["target_roots"] or set(root) != {"kind", "object_id"}:
        fail("root")
    _id(owner); _id(root["object_id"]); _instant(fence["created_at"])
    if not c.in_transaction:
        fail("transaction_required")
    scope = coordinator._scope(fence, c)
    selected = {table: set() for table in TABLES}
    for category in ("conversation", "assessment"):
        for item in scope[category]:
            path = item["lineage_path"]
            if not path or path[0] != root:
                continue
            if (set(item) != {"source_table", "key", "lineage_path"} or set(item["key"]) != {"id"}
                    or item["source_table"] not in TABLES or not 2 <= len(path) <= 64
                    or path[-1] != dict(kind=item["source_table"], object_id=item["key"]["id"])):
                fail("scope")
            _id(item["key"]["id"])
            selected[item["source_table"]].add(item["key"]["id"])
    kind, identifier = root["kind"], root["object_id"]
    anchor = None
    direct_response, direct_context = None, None
    if kind == "ordinary_answer":
        selected["ai_run"].add(identifier)
        anchor = _row(c, "ai_run", identifier)
        if anchor:
            _owner(c, "ai_run", anchor, owner)
            if anchor.get("response_message_id"):
                direct_response = anchor["response_message_id"]
                selected["message"].add(direct_response)
            if anchor.get("context_snapshot_id"):
                direct_context = anchor["context_snapshot_id"]
                selected["context_snapshot"].add(direct_context)
    elif kind == "conversation_title_run":
        if any(values for table, values in selected.items() if table != "conversation_title_run") or selected["conversation_title_run"] - {identifier}:
            fail("title_scope")
        selected["conversation_title_run"].add(identifier)
    else:
        selected["learning_question_discussion"].add(identifier)
        anchor = _row(c, "learning_question_discussion", identifier)
        if anchor:
            _owner(c, "learning_question_discussion", anchor, owner)
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='learning_discussion_turn'").fetchone():
                selected["learning_discussion_turn"].update(row[0] for row in c.execute("SELECT id FROM learning_discussion_turn WHERE discussion_id=?", (identifier,)))
    # Validate every present row before mutating any of them. Explicit saved
    # descendants may outlive a missing parent in an older backup partition.
    records = []
    for table in sorted(selected):
        for selected_id in sorted(selected[table]):
            row = _row(c, table, selected_id)
            if row is None:
                continue
            _owner(c, table, row, owner)
            if kind == "ordinary_answer" and anchor and ((table == "message" and row["id"] == direct_response) or (table == "context_snapshot" and row["id"] == direct_context)):
                if row["conversation_id"] != anchor["conversation_id"]:
                    fail("run_relationship")
                if table == "message" and row["id"] == anchor.get("response_message_id") and row.get("ai_run_id") != identifier:
                    fail("response_relationship")
            records.append((table, row))
    at = fence["created_at"]
    for table, row in records:
        if table == "ai_run":
            marker = _marker(row["config_snapshot_json"])
            cleared = row.get("error_kind") == "content_purged"
            _update(c, table, row, dict(config_snapshot_json=marker, error_message=None, error_kind="content_purged",
                status=row["status"] if cleared else "canceled", finished_at=row.get("finished_at") if cleared else at,
                updated_at=row.get("updated_at") if cleared else at))
        elif table == "message":
            if row.get("content") == "" and row.get("reasoning_content", "") == "" and row["status"] == "canceled":
                continue
            _update(c, table, row, dict(content="", reasoning_content="", status="canceled", updated_at=at))
        elif table == "context_snapshot":
            _update(c, table, row, dict(summary="", payload="{}"))
        elif table == "conversation_title_run":
            cleared = row.get("error_kind") == "content_purged"
            _update(c, table, row, dict(generated_title=None, input_message_ids_json="[]", config_snapshot_json="{}", error_message=None,
                error_kind="content_purged", status=row["status"] if cleared else "superseded",
                finished_at=row.get("finished_at") if cleared else at, updated_at=row.get("updated_at") if cleared else at))
        elif table == "learning_question_discussion":
            _update(c, table, row, dict(title=None, title_source="source", purged_at=row.get("purged_at") or at))
        else:
            cleared = row["status"] == "purged" and row.get("reason") == "content_purged"
            if (cleared and all(row.get(key) is None for key in ("user_content", "assistant_content", "reasoning_content"))
                    and parse(row["sources_json"].encode()) == [] and _turn_marker(row["provider_snapshot_json"])):
                continue
            _update(c, table, row, dict(user_content=None, assistant_content=None, reasoning_content=None, sources_json="[]", provider_snapshot_json="{}",
                status="purged", reason="content_purged", finished_at=row.get("finished_at") if cleared else at))
    return True
